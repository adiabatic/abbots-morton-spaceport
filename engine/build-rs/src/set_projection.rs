//! The check that the spec of the one table shipped for every combination of the stylistic sets says what the rune files say. `ams-build check-sets` runs it over two dumps, and [`check`] is the function a build calls.
//!
//! That table is built over a derived spec, in which each letter a settlement set changes (·Tea, ·It and ·Owe) has a copy for each state of its own sets: `qsTea` with none of them on, `qsTea@ss05` with `ss05` on, `qsTea@ss03_ss05` with both. The derived spec is settled with every set on, so what a copy's sets leave off must be absent from the copy, and a record of another letter that a set turns on must name, in its `right:`, only the copies with that set on.
//!
//! **What is proved.** For every subset of the settlement sets, keep of each letter in the derived spec only the copy that subset picks, and spell it bare. The result must be the original spec as that subset sees it: every record and unlock the subset leaves off dropped, and everything else as the rune files give it, field by field and in the rune files' order.
//!
//! No single subset shows a breach of the rules below, because the kernel also settles texts that mix two states of one letter, which nobody can type, because the specificity order counts the letters a record names and the axes it constrains, and because the engine reads some conditions where the letter is out of sight.
//!
//! - Every condition, group and class names all of a letter's copies or none. The left slot holds a settled cell, whose name carries no set, and in a right slot fewer copies than the rune file means make a record more specific than it is, or one that is counted as met where the slot is unknown.
//! - The exception is the `right:` of a record that the rune file turns on with a set ([`Spelling::gates_of`]). Of each letter the set changes, its own `family:` may name exactly the copies with that set on. For a set that does not change the record's own letter it has to, which is how the derived spec says when the record applies. A prefer, extend or contract of a letter the set changes is held by the copies with the set on alone, and may name either all copies or those, whichever ranks it as the rune files do. Its `right:` may also have an `except:` that names exactly the copies with the set off, which says the same where the `right:` asks by class ([`Spelling::spares_copies_off`]). Its refuses and resolves name every copy: they are not ranked, and a resolve that leaves some out leaves a conflict open in the texts that mix two states.
//! - A refuse, extend, contract or resolve that a set turns on which does not change its letter has no `feature:` in the derived spec, since its `right:` says the same. Every other record, a prefer included, has the `feature:` the rune file gives it, or none where that gives none, because the specificity order counts the axis.
//! - Two records that can apply together rank as they do in the rune files ([`Ranks`]). Which names a `right:` holds decides that too, so a record narrowed to the copies with its set on and one that names all of them can nest in one spec and not in the other.
//! - Every `against:` of a `resolve:` that names a letter is there once for each of its copies, the letter's own `resolve:` against itself included.
//! - A record that a set turns on, of a letter that set does not change, has a `right:` that lists letters in its `family:`, each of which the set changes, and a prefer among them is about how its letter exits and nothing else ([`prefer_beyond_the_exit`]). No other is taken to say when it applies. The left slot does not show a set. A prefer is also read where the letter in `right:` is out of sight and the condition counts as met, so one about more than the exit would apply with the set off; an unlock that asks for a second set is read the same way. A resolve is read only when the letter to the right has a record in the conflict, so its right slot is always known. This rule reads the original spec alone, and when it fails nothing else is checked.
//!
//! **What it does not see.** How the kernel reads the derived spec: that it takes a left cell back to the bare letter, asks the original spec which ligatures form, and asks the original letter whether an entry an unlock adds makes it lockable after a ZWNJ. Nor whether the table built over it answers every text, which [`crate::set_table`] checks.
//!
//! The renamed letters, their sets and the subsets come from the original spec ([`crate::markers::marker_features`], which also decides the marker copies the font substitutes). The check shares no code with the derivation. Both specs are compared as the documents the kernel's emitter writes, so a field the model gains is compared without being named here. A message says what is wrong, in which record and under which sets; what to write instead is the kernel's to say, whose own refusals come first in a build.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;

use ams_kernel::emit::emit_spec;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_document::rune_label;
use ams_kernel::model::{PolicyRecord, Sym};
use ams_kernel::specificity::{
    AxisKey, ConditionAxis, MatchSet, Ordering, Values, WhenSide, compare_match_sets, match_set,
};
use serde_json::{Map, Value, json};

use crate::markers::marker_features;
use crate::view::View;

/// The policy lists, in the dump's names.
const KINDS: [&str; 5] = ["refuse", "prefer", "extend", "contract", "resolve"];

/// The policy lists whose records the engine ranks against each other.
const RANKED_KINDS: [&str; 3] = ["prefer", "extend", "contract"];

/// Some of the settlement sets: the ones a subset turns on, or the ones a copy stands for.
pub type Sets = BTreeSet<String>;

/// What a derived spec that passes was checked over.
#[derive(Debug)]
pub struct Passed {
    /// The settlement sets, sorted.
    pub sets: Vec<String>,
    /// The letters a settlement set changes, in the spec's order.
    pub renamed: Vec<String>,
}

impl fmt::Display for Passed {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.sets.is_empty() {
            return write!(
                out,
                "no set changes a letter, and the derived spec is the original one"
            );
        }
        let renamed: Vec<String> = self.renamed.iter().map(|name| rune_label(name)).collect();
        write!(
            out,
            "all {} combinations of {} give back the original spec; the sets change {}",
            1u64 << self.sets.len(),
            listed(&self.sets),
            listed(&renamed)
        )
    }
}

/// One thing wrong, with the subsets of the sets it is wrong under, or none for a fault no subset decides.
#[derive(Debug)]
struct Fault {
    /// The letter as a reader writes it (`·Tea`), or the script registry.
    letter: String,
    subsets: Vec<Sets>,
    /// The record, by its pointer and file, or the field.
    place: String,
    problem: String,
}

/// Every fault found.
#[derive(Debug)]
pub struct Faults {
    sets: Vec<String>,
    /// Whether the faults are records of the rune files that no derived spec can express, and not mistakes of the derivation.
    unconfined: bool,
    faults: Vec<Fault>,
    seen: HashMap<(String, String, String), usize>,
}

impl fmt::Display for Faults {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        let count = self.faults.len();
        let faults = if count == 1 { "fault" } else { "faults" };
        if self.unconfined {
            write!(
                out,
                "the rune files hold set-gated records that the table for every combination of the sets cannot express ({count} {faults}):"
            )?;
        } else {
            write!(
                out,
                "the spec derived for every combination of the sets does not say what the rune files say ({count} {faults}). The mistake is in the derivation, and each line names what it gets wrong:"
            )?;
        }
        for fault in &self.faults {
            write!(out, "\n  {}", fault.letter)?;
            if !fault.subsets.is_empty() {
                write!(out, " {}", subset_words(&fault.subsets, &self.sets))?;
            }
            write!(out, ": {} {}", fault.place, fault.problem)?;
        }
        Ok(())
    }
}

impl Faults {
    fn new(sets: &[String]) -> Self {
        Self {
            sets: sets.to_vec(),
            unconfined: false,
            faults: Vec::new(),
            seen: HashMap::new(),
        }
    }

    /// Adds a fault, or `on` to the subsets of the same fault found before.
    fn add(&mut self, letter: &str, on: Option<&Sets>, place: String, problem: String) {
        let key = (letter.to_owned(), place.clone(), problem.clone());
        let at = *self.seen.entry(key).or_insert_with(|| {
            self.faults.push(Fault {
                letter: letter.to_owned(),
                subsets: Vec::new(),
                place,
                problem,
            });
            self.faults.len() - 1
        });
        if let Some(on) = on
            && !self.faults[at].subsets.contains(on)
        {
            self.faults[at].subsets.push(on.clone());
        }
    }

    fn is_empty(&self) -> bool {
        self.faults.is_empty()
    }
}

/// Checks `derived` against `original`, as the module documentation says.
pub fn check(original_index: &SpecIndex, derived_index: &SpecIndex) -> Result<Passed, Faults> {
    let features = marker_features(View::new(original_index));
    let sets: Vec<String> = features
        .values()
        .flatten()
        .cloned()
        .collect::<Sets>()
        .into_iter()
        .collect();
    let original = document(original_index);
    let mut derived = document(derived_index);
    let mut faults = Faults::new(&sets);
    unconfined_records(&original, &features, &mut faults);
    if !faults.is_empty() {
        faults.unconfined = true;
        return Err(faults);
    }
    let spelling = Spelling::new(&original, &derived, features);
    spelling.drop_spared_copies(&mut derived);
    spelling.check_copies(&original, &derived, &mut faults);
    spelling.check_names(&original, &derived, &mut faults);
    spelling.check_against(&derived, &mut faults);
    check_registry(&original, &derived, &spelling, &mut faults);
    for on in subsets(&sets) {
        check_subset(&original, &derived, &spelling, &on, &mut faults);
    }
    if faults.is_empty() {
        let ranks = Ranks {
            specs: [(original_index, &original), (derived_index, &derived)],
            spelling: &spelling,
        };
        for on in subsets(&sets) {
            ranks.check(&on, &mut faults);
        }
    }
    if !faults.is_empty() {
        return Err(faults);
    }
    Ok(Passed {
        renamed: object(&original["runes"])
            .keys()
            .filter(|name| !spelling.sets_of(name).is_empty())
            .cloned()
            .collect(),
        sets,
    })
}

/// The spec as the document the kernel's emitter writes.
fn document(index: &SpecIndex) -> Value {
    serde_json::from_str(&emit_spec(index.spec())).expect("the kernel's emitter writes JSON")
}

fn object(value: &Value) -> &Map<String, Value> {
    value
        .as_object()
        .expect("the emitter writes an object for a mapping")
}

fn array(value: &Value) -> &[Value] {
    value
        .as_array()
        .expect("the emitter writes an array for a list")
}

fn strings(value: &Value) -> Vec<&str> {
    array(value)
        .iter()
        .map(|item| {
            item.as_str()
                .expect("the emitter writes a string for a name")
        })
        .collect()
}

/// Every subset of `sets`, in mask order.
pub fn subsets(sets: &[String]) -> Vec<Sets> {
    (0u64..1 << sets.len())
        .map(|mask| {
            sets.iter()
                .enumerate()
                .filter(|(bit, _)| mask & (1 << bit) != 0)
                .map(|(_, set)| set.clone())
                .collect()
        })
        .collect()
}

/// `a`, `a and b`, `a, b and c`.
pub fn listed<T: AsRef<str>>(items: &[T]) -> String {
    joined(items, "and")
}

/// `a`, `a or b`, `a, b or c`, with `word` before the last.
fn joined<T: AsRef<str>>(items: &[T], word: &str) -> String {
    let items: Vec<&str> = items.iter().map(AsRef::as_ref).collect();
    match items.split_last() {
        None => "nothing".to_owned(),
        Some((last, [])) => (*last).to_owned(),
        Some((last, rest)) => format!("{} {word} {last}", rest.join(", ")),
    }
}

/// `with ss05 on and ss03 off`, for the sets in `on` and those in `off`; empty for neither.
fn state_words(on: &[&str], off: &[&str]) -> String {
    let mut parts = Vec::new();
    if !on.is_empty() {
        parts.push(format!("{} on", listed(on)));
    }
    if !off.is_empty() {
        parts.push(format!("{} off", listed(off)));
    }
    if parts.is_empty() {
        return String::new();
    }
    format!("with {}", parts.join(" and "))
}

/// The subsets a fault shows under, in words: the sets that are on in all of them and off in all of them when those alone decide it, and otherwise the first few combinations.
fn subset_words(subsets: &[Sets], sets: &[String]) -> String {
    let every = |wanted: bool| -> Vec<&str> {
        sets.iter()
            .filter(|set| subsets.iter().all(|on| on.contains(*set) == wanted))
            .map(String::as_str)
            .collect()
    };
    let (on, off) = (every(true), every(false));
    if subsets.len() == 1 << (sets.len() - on.len() - off.len()) {
        if on.is_empty() && off.is_empty() {
            return "whatever sets are on".to_owned();
        }
        return state_words(&on, &off);
    }
    // All of them up to five, and otherwise the first four and how many more there are.
    let shown = if subsets.len() > 5 { 4 } else { subsets.len() };
    let mut named: Vec<String> = subsets
        .iter()
        .take(shown)
        .map(|on| {
            if on.is_empty() {
                "no set".to_owned()
            } else {
                on.iter().cloned().collect::<Vec<_>>().join("+")
            }
        })
        .collect();
    if subsets.len() > shown {
        named.push(format!("{} other combinations", subsets.len() - shown));
    }
    format!("with {} on", listed(&named))
}

/// A record or unlock as a message names it: the pointer and rune file it was written at, or `fallback` when the dump gives none, and its id.
fn record_place(record: &Value, fallback: &str) -> String {
    let mut place = match record["provenance"].as_array().map(Vec::as_slice) {
        Some([file, path]) => format!(
            "`{}` in {}",
            path.as_str().unwrap_or_default(),
            file.as_str().unwrap_or_default()
        ),
        _ => format!("`{fallback}`"),
    };
    if let Some(id) = record.get("id").and_then(Value::as_str) {
        place.push_str(&format!(" (id `{id}`)"));
    }
    place
}

/// Reports each record of the original spec that a set turns on, on a letter that set does not change, unless its right slot confines it.
fn unconfined_records(
    original: &Value,
    features: &ams_kernel::hash::HashMap<String, Vec<String>>,
    faults: &mut Faults,
) {
    let changes = |letter: &str, set: &str| {
        features
            .get(letter)
            .is_some_and(|own| own.iter().any(|held| held == set))
    };
    for (letter, rune) in object(&original["runes"]) {
        let label = rune_label(letter);
        for (path, unlock) in unlocks(rune) {
            if let Some(set) = unlock["when"].get("feature").and_then(Value::as_str)
                && !changes(letter, set)
            {
                faults.add(
                    &label,
                    None,
                    record_place(unlock, &path),
                    format!("asks for {set} beside its own set, and {set} does not change {label}, so no copy of {label} shows whether {set} is on"),
                );
            }
        }
        for kind in KINDS {
            for (at, record) in array(&rune["policy"][kind]).iter().enumerate() {
                let when = &record["when"];
                let Some(set) = when["feature"].as_str() else {
                    continue;
                };
                if changes(letter, set) {
                    continue;
                }
                let named = |side: &str| when[side].get("family").map(strings).unwrap_or_default();
                let (left, right) = (named("left"), named("right"));
                let strangers: Vec<String> = right
                    .iter()
                    .filter(|name| !changes(name, set))
                    .map(|name| rune_label(name))
                    .collect();
                let confined = !right.is_empty() && strangers.is_empty();
                let beyond = if confined && kind == "prefer" {
                    prefer_beyond_the_exit(rune, record)
                } else {
                    None
                };
                if confined && beyond.is_none() {
                    continue;
                }
                let problem = if let Some(beyond) = beyond {
                    format!(
                        "a prefer is also read where the letter in `right:` is out of sight and counts as a match, so {set} can turn it on only when it is about how {label} exits and nothing else, and {beyond}"
                    )
                } else if !right.is_empty() {
                    format!(
                        "its `right:` names {}, which {set} does not change either, so there it would apply with {set} off",
                        listed(&strangers)
                    )
                } else if !left.is_empty() && left.iter().all(|name| changes(name, set)) {
                    let neighbors: Vec<String> = left.iter().map(|name| rune_label(name)).collect();
                    format!(
                        "only its `left:` names {}. A settled letter on the left does not show which sets it had, so the record would not follow {set}",
                        listed(&neighbors)
                    )
                } else {
                    let classes = when["right"].get("klass").map(strings).unwrap_or_default();
                    let has = if classes.is_empty() {
                        "lists no letters".to_owned()
                    } else {
                        let classes: Vec<String> =
                            classes.iter().map(|class| format!("`{class}`")).collect();
                        format!(
                            "lists no letters in a `family:`, only `class:` {}",
                            listed(&classes)
                        )
                    };
                    format!("its `right:` {has}, so it would apply with {set} off")
                };
                faults.add(
                    &label,
                    None,
                    record_place(record, &format!("policy.{kind}[{at}]")),
                    format!("is turned on by {set}, which does not change {label}, and {problem}"),
                );
            }
        }
    }
}

/// What keeps a prefer of the letter `rune` from being about its exit alone, or `None` when nothing does.
///
/// Settlement reads a prefer with its right slot unknown in one place: when the letter before `rune` is the last one a look-ahead settles, each of that letter's candidates is favored when some cell of `rune` after it is. A slot that is unknown is no letter to join, so every one of those cells ends unjoined. A prefer that asks for the exit alone then favors all of them or none, and one that favors every candidate, or none, decides nothing. That it favors all needs what is asked here:
///
/// - The `cell:` names an exit and no entry, and the `when:` asks nothing that differs from one candidate to the next: not `self_entry:`, and no `stance:`, `joined_at:` or `stroke:` of the letter on the left, or in an `except:` there. A candidate for which it asks more is dropped.
/// - Each candidate has some cell of `rune` after it. One that joins has, or it would be no candidate. One that does not join needs a stance that stands unjoined on both sides.
///
/// The rule is stricter than that in four places, where the record is refused though it would decide nothing: a prefer for a height, which no unjoined cell has, whatever else it asks; a `self_exit:`, which is the same for every unjoined cell; a `stance:` beside the `cell:`, and a letter that cannot stand unjoined where there is an `over:`, since a candidate without a cell is kept under either; and an entry in the `over:`, which is read only for a cell the `cell:` does not match.
fn prefer_beyond_the_exit(rune: &Value, record: &Value) -> Option<String> {
    let names_more = |pattern: &Value| {
        pattern
            .as_object()
            .is_some_and(|fields| fields.keys().any(|field| field != "exit"))
    };
    let when = &record["when"];
    if record["cell"].get("exit").is_none() {
        return Some("it has no `cell:` that names an exit".to_owned());
    }
    if names_more(&record["cell"]) {
        return Some("its `cell:` names more than an exit".to_owned());
    }
    if names_more(&record["over"]) {
        return Some("its `over:` names more than an exit".to_owned());
    }
    if !record["stance"].is_null() {
        return Some("it names a `stance:`".to_owned());
    }
    for field in ["self_entry", "self_exit"] {
        if !when[field].is_null() {
            return Some(format!("its `when:` names `{field}:`"));
        }
    }
    if let Some(field) = settled_field(&when["left"]) {
        return Some(format!("its `left:` names `{field}:`"));
    }
    if !stands_unjoined(rune) {
        return Some("no stance of the letter can stand unjoined whatever is beside it".to_owned());
    }
    None
}

/// The first field in a left condition, or in an `except:` of it, that asks how the letter there settled and not which letter it is.
fn settled_field(condition: &Value) -> Option<&'static str> {
    if condition.is_null() {
        return None;
    }
    if !array(&condition["stance"]).is_empty() {
        return Some("stance");
    }
    ["joined_at", "stroke"]
        .into_iter()
        .find(|field| !condition[field].is_null())
        .or_else(|| array(&condition["except_"]).iter().find_map(settled_field))
}

/// Whether some stance of a rune has a cell with neither side joined whatever its neighbors are: it requires neither side, its pairings admit the pair, and no refuse is about the stance as a whole.
fn stands_unjoined(rune: &Value) -> bool {
    let unjoined = |pair: &Value| pair["entry"] == "none" && pair["exit"] == "none";
    object(&rune["stances"]).iter().any(|(stance, body)| {
        let surface = &body["surface"];
        let pairings = &surface["pairings"];
        array(&surface["require"]).is_empty()
            && !array(&pairings["never"]).iter().any(unjoined)
            && (pairings["only"].is_null() || array(&pairings["only"]).iter().any(unjoined))
            && !array(&rune["policy"]["refuse"]).iter().any(|refuse| {
                refuse["stance"].as_str() == Some(stance)
                    && refuse["entry"].is_null()
                    && refuse["exit"].is_null()
            })
    })
}

/// Every unlock of a rune with its path in the rune.
fn unlocks(rune: &Value) -> Vec<(String, &Value)> {
    let mut found = Vec::new();
    for (stance, body) in object(&rune["stances"]) {
        for (at, unlock) in array(&body["surface"]["unlocks"]).iter().enumerate() {
            found.push((format!("stances.{stance}.surface.unlocks[{at}]"), unlock));
        }
    }
    found
}

/// Whether a condition asks for anything.
fn constrains(condition: &Value) -> bool {
    object(condition)
        .values()
        .any(|asked| !asked.is_null() && !asked.as_array().is_some_and(Vec::is_empty))
}

/// The copies: which name stands for which letter in which state.
struct Spelling {
    /// Each changed letter's own sets, sorted.
    features: ams_kernel::hash::HashMap<String, Vec<String>>,
    /// Each letter of the original spec, with each copy of it the derived spec holds and that copy's state.
    held: BTreeMap<String, Vec<(String, Sets)>>,
    /// The letter and state of every copy the sets call for, whether or not the derived spec holds it.
    copies: HashMap<String, (String, Sets)>,
}

/// The name of a letter's copy for one state of its sets.
pub fn copy_name(letter: &str, state: &Sets) -> String {
    if state.is_empty() {
        return letter.to_owned();
    }
    let state: Vec<&str> = state.iter().map(String::as_str).collect();
    format!("{letter}@{}", state.join("_"))
}

impl Spelling {
    fn new(
        original: &Value,
        derived: &Value,
        features: ams_kernel::hash::HashMap<String, Vec<String>>,
    ) -> Self {
        let present = object(&derived["runes"]);
        let mut held = BTreeMap::new();
        let mut copies = HashMap::new();
        for letter in object(&original["runes"]).keys() {
            let own = features.get(letter).map_or(&[][..], Vec::as_slice);
            let mut found = Vec::new();
            for state in subsets(own) {
                let name = copy_name(letter, &state);
                copies.insert(name.clone(), (letter.clone(), state.clone()));
                if present.contains_key(&name) {
                    found.push((name, state));
                }
            }
            held.insert(letter.clone(), found);
        }
        Self {
            features,
            held,
            copies,
        }
    }

    fn sets_of(&self, letter: &str) -> &[String] {
        self.features.get(letter).map_or(&[], Vec::as_slice)
    }

    /// The state of `letter` when the sets in `on` are on.
    fn state(&self, letter: &str, on: &Sets) -> Sets {
        self.sets_of(letter)
            .iter()
            .filter(|set| on.contains(*set))
            .cloned()
            .collect()
    }

    /// A state of a letter in words, `with ss05 on and ss03 off`.
    fn state_words(&self, letter: &str, state: &Sets) -> String {
        let (on, off): (Vec<&str>, Vec<&str>) = self
            .sets_of(letter)
            .iter()
            .map(String::as_str)
            .partition(|set| state.contains(*set));
        state_words(&on, &off)
    }

    /// Checks that the derived spec holds exactly the copies the sets call for, each under its own name and with a code point no other letter has, and that the registry lists each copy as a family like its letter.
    fn check_copies(&self, original: &Value, derived: &Value, faults: &mut Faults) {
        let runes = object(&derived["runes"]);
        for letter in object(&original["runes"]).keys() {
            for state in subsets(self.sets_of(letter)) {
                if !runes.contains_key(&copy_name(letter, &state)) {
                    faults.add(
                        &rune_label(letter),
                        None,
                        format!("the copy {}", self.state_words(letter, &state))
                            .trim_end()
                            .to_owned(),
                        "is missing, so no text with those sets can be spelled".to_owned(),
                    );
                }
            }
        }
        let families = object(&derived["registry"]["families"]);
        let mut owners: HashMap<i64, BTreeSet<&str>> = HashMap::new();
        let coded = runes
            .iter()
            .chain(families)
            .chain(object(&derived["registry"]["boundary_tokens"]));
        for (name, body) in coded {
            if let Some(codepoint) = body["codepoint"].as_i64() {
                owners.entry(codepoint).or_default().insert(name);
            }
        }
        for (name, rune) in runes {
            let Some((letter, state)) = self.copies.get(name) else {
                let (letter, state) = name.split_once('@').unwrap_or((name, ""));
                let sets: Vec<&str> = state.split('_').filter(|set| !set.is_empty()).collect();
                let known = self.held.contains_key(letter);
                let own = self.sets_of(letter);
                let problem = if !known {
                    "is a letter the rune files do not have".to_owned()
                } else if sets.iter().all(|set| own.iter().any(|held| held == set)) {
                    "is a second copy for that state, or is not named by its sets in order"
                        .to_owned()
                } else if own.is_empty() {
                    format!("is extra: no set changes {}", rune_label(letter))
                } else {
                    format!(
                        "is extra: {} changes by {} alone",
                        rune_label(letter),
                        listed(own)
                    )
                };
                let place = if known {
                    format!("the copy {}", state_words(&sets, &[]))
                        .trim_end()
                        .to_owned()
                } else {
                    "it".to_owned()
                };
                faults.add(&rune_label(letter), None, place, problem);
                continue;
            };
            let words = self.state_words(letter, state);
            let label = rune_label(letter);
            let place = |field: &str| {
                if words.is_empty() {
                    format!("its {field}")
                } else {
                    format!("the {field} of the copy {words}")
                }
            };
            let source = &original["runes"][letter];
            if rune["name"].as_str() != Some(name) {
                faults.add(
                    &label,
                    None,
                    place("name"),
                    "is not the name the derived spec lists it under".to_owned(),
                );
            }
            let (given, wanted) = (&rune["codepoint"], &source["codepoint"]);
            if state.is_empty() || wanted.is_null() {
                if given != wanted {
                    faults.add(&label, None, place("code point"), differs(given, wanted));
                }
            } else {
                match given.as_i64() {
                    None => faults.add(
                        &label,
                        None,
                        place("code point"),
                        "is missing, so no text can hold the copy".to_owned(),
                    ),
                    Some(codepoint) if owners[&codepoint].len() > 1 => faults.add(
                        &label,
                        None,
                        place("code point"),
                        format!("is U+{codepoint:04X}, which another letter has too"),
                    ),
                    Some(_) => {}
                }
            }
            if state.is_empty() {
                continue;
            }
            if let Some(family) = original["registry"]["families"].get(letter) {
                let mut wanted = family.clone();
                wanted["codepoint"] = given.clone();
                match families.get(name) {
                    None => faults.add(
                        &label,
                        None,
                        place("registry entry"),
                        "is missing from the families".to_owned(),
                    ),
                    Some(found) => {
                        for (path, problem) in differences(&wanted, found, "families") {
                            faults.add(
                                &label,
                                None,
                                format!("{}, `{path}`,", place("registry entry")),
                                problem,
                            );
                        }
                    }
                }
            }
        }
    }

    /// The letters a list of names stands for, sorted: a letter for any of its copies.
    fn letters(&self, names: &Value) -> BTreeSet<String> {
        strings(names)
            .into_iter()
            .map(|name| match self.copies.get(name) {
                Some((letter, _)) => letter.clone(),
                None => name.to_owned(),
            })
            .collect()
    }

    /// The condition with its letters spelled bare.
    fn condition(&self, condition: &Value) -> Value {
        if condition.is_null() {
            return Value::Null;
        }
        let mut seen = condition.clone();
        seen["family"] = json!(self.letters(&condition["family"]));
        seen["except_"] = array(&condition["except_"])
            .iter()
            .map(|excepted| self.condition(excepted))
            .collect();
        seen["then"] = self.condition(&condition["then"]);
        seen
    }

    /// The record with every letter in it spelled bare and no `feature:`, by which a derived record is known for the rune file's.
    fn bare_record(&self, record: &Value) -> Value {
        let mut seen = record.clone();
        let when = &mut seen["when"];
        when["feature"] = Value::Null;
        for side in ["left", "right"] {
            when[side] = self.condition(&record["when"][side]);
        }
        if let Some((letter, _)) = record["against"]
            .get(0)
            .and_then(Value::as_str)
            .and_then(|target| self.copies.get(target))
        {
            seen["against"][0] = json!(letter);
        }
        seen
    }

    /// Takes out of a derived document each `except:` that only keeps a copy's own record from the copies its set is off on.
    fn drop_spared_copies(&self, derived: &mut Value) {
        for (name, state) in self.held.values().flatten() {
            for kind in RANKED_KINDS {
                let records = derived["runes"][name]["policy"][kind].as_array_mut();
                for record in records.into_iter().flatten() {
                    let Some(set) = record["when"]["feature"].as_str().map(str::to_owned) else {
                        continue;
                    };
                    let Some(excepted) = record["when"]["right"]["except_"].as_array() else {
                        continue;
                    };
                    let kept: Vec<Value> = excepted
                        .iter()
                        .filter(|one| !(state.contains(&set) && self.spares_copies_off(one, &set)))
                        .cloned()
                        .collect();
                    let mut right = record["when"]["right"].clone();
                    right["except_"] = json!(kept);
                    if constrains(&right) {
                        record["when"]["right"] = right;
                    }
                }
            }
        }
    }

    /// Whether an `except:` names, of each letter it names, exactly the copies with `set` off, and asks for nothing else.
    ///
    /// On a copy with the set on, no text someone can type has one of those to the right, so the `except:` takes nothing from a record there. Nor does it where the slot is out of sight, as long as the `right:` asks for something else that leaves it open there too.
    fn spares_copies_off(&self, excepted: &Value, set: &str) -> bool {
        let mut rest = excepted.clone();
        rest["family"] = json!([]);
        let names: BTreeSet<&str> = strings(&excepted["family"]).into_iter().collect();
        let letters = self.letters(&excepted["family"]);
        !names.is_empty()
            && !constrains(&rest)
            && letters.iter().all(|letter| {
                self.sets_of(letter).iter().any(|own| own == set)
                    && self.held[letter]
                        .iter()
                        .all(|(name, state)| names.contains(name.as_str()) != state.contains(set))
            })
    }

    /// The sets that turn this derived record on in the rune file of `source`, its letter in the original spec, and that its `right:` may be narrowed by. A set that changes the letter itself is one only for a record that is ranked, on the copies with the set on: the record has no place on the others, and a `right:` it cannot be met by would hide it there. A record that differs from every one of the rune file is taken for the one written at the same place, so that its fault is the difference alone.
    fn gates_of<'v>(
        &self,
        source: &'v Value,
        (letter, state): (&str, &Sets),
        kind: &str,
        record: &Value,
    ) -> BTreeSet<&'v str> {
        let bare = self.bare_record(record);
        let written = array(&source["policy"][kind]);
        let mut same: Vec<&Value> = written
            .iter()
            .filter(|written| self.bare_record(written) == bare)
            .collect();
        if same.is_empty() {
            same = written
                .iter()
                .filter(|written| identity(written) == identity(record))
                .collect();
        }
        same.into_iter()
            .filter_map(|written| written["when"]["feature"].as_str())
            .filter(|set| {
                let owned = self.sets_of(letter).iter().any(|own| own == set);
                !owned || (RANKED_KINDS.contains(&kind) && state.contains(*set))
            })
            .collect()
    }

    /// Checks that every condition, group and class of the derived spec names all of a letter's copies or none, but for the `right:` of a record a set turns on.
    fn check_names(&self, original: &Value, derived: &Value, faults: &mut Faults) {
        let none = BTreeSet::new();
        for (name, rune) in object(&derived["runes"]) {
            let Some((letter, state)) = self.copies.get(name) else {
                continue;
            };
            let source = &original["runes"][letter];
            let label = rune_label(letter);
            for kind in KINDS {
                for (at, record) in array(&rune["policy"][kind]).iter().enumerate() {
                    let place = record_place(record, &format!("policy.{kind}[{at}]"));
                    let mut report = |problem| faults.add(&label, None, place.clone(), problem);
                    let when = &record["when"];
                    self.check_condition(&when["left"], "when.left", &none, &mut report);
                    let gates = self.gates_of(source, (letter, state), kind, record);
                    self.check_condition(&when["right"], "when.right", &gates, &mut report);
                }
            }
            for (path, unlock) in unlocks(rune) {
                let place = record_place(unlock, &path);
                let mut report = |problem| faults.add(&label, None, place.clone(), problem);
                for side in ["left", "right"] {
                    let condition = unlock["when"].get(side).unwrap_or(&Value::Null);
                    self.check_condition(condition, &format!("when.{side}"), &none, &mut report);
                }
            }
            for (stance, body) in object(&rune["stances"]) {
                for side in ["entries", "exits"] {
                    for (height, row) in object(&body["surface"][side]) {
                        let place = format!("`stances.{stance}.surface.{side}.{height}`");
                        let mut report = |problem| faults.add(&label, None, place.clone(), problem);
                        for (at, condition) in array(&row["scope"]).iter().enumerate() {
                            let path = format!("scope[{at}]");
                            self.check_condition(condition, &path, &none, &mut report);
                        }
                    }
                }
            }
            for (group, members) in object(&rune["policy"]["groups"]) {
                let place = format!("`policy.groups.{group}`");
                self.check_list(members, "", &none, &mut |problem| {
                    faults.add(&label, None, place.clone(), problem);
                });
            }
        }
        for (class, members) in object(&derived["registry"]["predicate_classes"]) {
            let place = format!("`predicate_classes.{class}`");
            self.check_list(members, "", &none, &mut |problem| {
                faults.add("the script registry", None, place.clone(), problem);
            });
        }
    }

    /// Checks a condition at `path` and the conditions in it. `gates` are the sets its own `family:` may be narrowed by; its `except:` and `then:` conditions never are.
    fn check_condition(
        &self,
        condition: &Value,
        path: &str,
        gates: &BTreeSet<&str>,
        report: &mut dyn FnMut(String),
    ) {
        if condition.is_null() {
            return;
        }
        let field = format!(" in `{path}.family`");
        self.check_list(&condition["family"], &field, gates, report);
        let none = BTreeSet::new();
        for (at, excepted) in array(&condition["except_"]).iter().enumerate() {
            self.check_condition(excepted, &format!("{path}.except[{at}]"), &none, report);
        }
        self.check_condition(&condition["then"], &format!("{path}.then"), &none, report);
    }

    fn check_list(
        &self,
        names: &Value,
        field: &str,
        gates: &BTreeSet<&str>,
        report: &mut dyn FnMut(String),
    ) {
        let mut named: BTreeMap<&str, BTreeSet<&str>> = BTreeMap::new();
        for name in strings(names) {
            if let Some((letter, _)) = self.copies.get(name) {
                named.entry(letter).or_default().insert(name);
            }
        }
        for (letter, copies) in named {
            let held = &self.held[letter];
            let named_when = |wanted: &dyn Fn(&Sets) -> bool| {
                held.iter()
                    .all(|(name, state)| copies.contains(name.as_str()) == wanted(state))
            };
            if named_when(&|_| true)
                || gates
                    .iter()
                    .any(|set| named_when(&|state| state.contains(*set)))
            {
                continue;
            }
            let states: Vec<String> = held
                .iter()
                .filter(|(name, _)| copies.contains(name.as_str()))
                .map(|(_, state)| self.state_words(letter, state))
                .collect();
            let neighbor = rune_label(letter);
            let wanted = if gates.is_empty() {
                format!("every copy of {neighbor} or none")
            } else {
                let gates: Vec<&str> = gates.iter().copied().collect();
                format!(
                    "exactly the copies of {neighbor} with {} on",
                    joined(&gates, "or")
                )
            };
            report(format!(
                "names {neighbor}{field} only {}, and must name {wanted}",
                states.join(", or ")
            ));
        }
    }

    /// Checks that each `resolve:` whose `against:` names a letter is there once for every copy of that letter.
    fn check_against(&self, derived: &Value, faults: &mut Faults) {
        for (name, rune) in object(&derived["runes"]) {
            let Some((owner, _)) = self.copies.get(name) else {
                continue;
            };
            let mut groups: BTreeMap<String, (String, &str, BTreeSet<&str>)> = BTreeMap::new();
            for (at, record) in array(&rune["policy"]["resolve"]).iter().enumerate() {
                let Some(target) = record["against"].get(0).and_then(Value::as_str) else {
                    continue;
                };
                let Some((letter, _)) = self.copies.get(target) else {
                    continue;
                };
                let mut alike = record.clone();
                alike["against"][0] = json!(letter);
                groups
                    .entry(alike.to_string())
                    .or_insert_with(|| {
                        let place = record_place(record, &format!("policy.resolve[{at}]"));
                        (place, letter, BTreeSet::new())
                    })
                    .2
                    .insert(target);
            }
            for (place, letter, targets) in groups.into_values() {
                let held = &self.held[letter];
                let named = held
                    .iter()
                    .filter(|(name, _)| targets.contains(name.as_str()))
                    .count();
                if named < held.len() {
                    let target = rune_label(letter);
                    faults.add(
                        &rune_label(owner),
                        None,
                        place,
                        format!("has an `against:` that names {named} of the {} copies of {target}. It must name every copy, because the kernel also settles texts in which two letters stand side by side in different states.", held.len()),
                    );
                }
            }
        }
    }
}

/// Checks the registry, which no subset changes: a class has a letter for any of its copies, and the copies' own families are [`Spelling::check_copies`]'s.
fn check_registry(original: &Value, derived: &Value, spelling: &Spelling, faults: &mut Faults) {
    let whole = |spec: &Value| {
        let mut registry = object(&spec["registry"]).clone();
        for (_, members) in registry["predicate_classes"]
            .as_object_mut()
            .expect("the emitter writes an object for a mapping")
        {
            *members = json!(spelling.letters(members));
        }
        registry
    };
    let wanted = Value::Object(whole(original));
    let mut found = whole(derived);
    let families = object(&derived["registry"]["families"])
        .iter()
        .filter(|(name, _)| {
            spelling
                .copies
                .get(*name)
                .is_none_or(|(_, state)| state.is_empty())
        })
        .map(|(name, body)| (name.clone(), body.clone()))
        .collect();
    found.insert("families".to_owned(), Value::Object(families));
    for (path, problem) in differences(&wanted, &Value::Object(found), "") {
        faults.add("the script registry", None, format!("`{path}`"), problem);
    }
}

/// One of the two specs as one subset of the sets sees it.
struct Seen<'a> {
    spelling: &'a Spelling,
    on: &'a Sets,
    derived: bool,
}

/// A rune as a subset sees it: its records and unlocks list by list, and the rest of it.
struct SeenRune {
    lists: Vec<(String, Vec<Value>)>,
    rest: Value,
}

impl Seen<'_> {
    /// The `when:` of a record or unlock of `letter`, or `None` when it does not hold under the subset. In the original spec that is when its set is off. A set that does not change the letter leaves the `when:` it turns on, since the derived spec says it in `right:`, except in a prefer (`keeps_gate`), which is ranked by what its conditions name. In the derived spec, whose sets are all on, it is when its right slot names no letter's copy the subset picks. Everywhere else a letter counts for any of its copies, which [`Spelling::check_names`] holds to be all of them.
    fn when(&self, when: &Value, letter: &str, keeps_gate: bool) -> Option<Value> {
        let mut seen = when.clone();
        for side in ["left", "right"] {
            seen[side] = self.spelling.condition(&when[side]);
        }
        if self.derived {
            if let Some(family) = when["right"].get("family") {
                let picked: BTreeSet<&str> = strings(family)
                    .into_iter()
                    .filter_map(|name| match self.spelling.copies.get(name) {
                        Some((letter, state)) => (*state == self.spelling.state(letter, self.on))
                            .then_some(letter.as_str()),
                        None => Some(name),
                    })
                    .collect();
                if picked.is_empty() && !array(family).is_empty() {
                    return None;
                }
                seen["right"]["family"] = json!(picked);
            }
        } else if let Some(set) = when["feature"].as_str() {
            if !self.on.contains(set) {
                return None;
            }
            if !keeps_gate && !self.spelling.sets_of(letter).iter().any(|own| own == set) {
                seen["feature"] = Value::Null;
            }
        }
        Some(seen)
    }

    fn record(&self, record: &Value, letter: &str) -> Option<Value> {
        let mut seen = record.clone();
        seen["when"] = self.when(&record["when"], letter, record["kind"] == "prefer")?;
        if self.derived
            && let Some(target) = record["against"].get(0).and_then(Value::as_str)
            && let Some((against, state)) = self.spelling.copies.get(target)
        {
            if *state != self.spelling.state(against, self.on) {
                return None;
            }
            seen["against"][0] = json!(against);
        }
        Some(seen)
    }

    fn unlock(&self, unlock: &Value, letter: &str) -> Option<Value> {
        let set = unlock["feature"].as_str().unwrap_or_default();
        if !self.derived && !self.on.contains(set) {
            return None;
        }
        let mut seen = unlock.clone();
        if !unlock["when"].is_null() {
            seen["when"] = self.when(&unlock["when"], letter, false)?;
        }
        Some(seen)
    }

    /// The rune of `letter`, without its name and code point, which [`Spelling::check_copies`] checks.
    fn rune(&self, rune: &Value, letter: &str) -> SeenRune {
        let mut rest = rune.clone();
        rest["name"] = Value::Null;
        rest["codepoint"] = Value::Null;
        let mut lists = Vec::new();
        for kind in KINDS {
            let records = array(&rune["policy"][kind])
                .iter()
                .filter_map(|record| self.record(record, letter))
                .collect();
            lists.push((format!("policy.{kind}"), records));
            rest["policy"][kind] = Value::Null;
        }
        for (_, members) in rest["policy"]["groups"]
            .as_object_mut()
            .expect("the emitter writes an object for a mapping")
        {
            *members = json!(self.spelling.letters(members));
        }
        for (stance, body) in object(&rune["stances"]) {
            let surface = &body["surface"];
            let granted = array(&surface["unlocks"])
                .iter()
                .filter_map(|unlock| self.unlock(unlock, letter))
                .collect();
            lists.push((format!("stances.{stance}.surface.unlocks"), granted));
            let seen = &mut rest["stances"][stance]["surface"];
            seen["unlocks"] = Value::Null;
            for side in ["entries", "exits"] {
                for (height, row) in object(&surface[side]) {
                    seen[side][height]["scope"] = array(&row["scope"])
                        .iter()
                        .map(|condition| self.spelling.condition(condition))
                        .collect();
                }
            }
        }
        SeenRune { lists, rest }
    }
}

/// Compares the two specs as the subset `on` sees them. A subset one of whose copies is missing is left out, since the missing copy is a fault already and every condition that names its letter would follow it.
fn check_subset(
    original: &Value,
    derived: &Value,
    spelling: &Spelling,
    on: &Sets,
    faults: &mut Faults,
) {
    let picked = |letter: &str| copy_name(letter, &spelling.state(letter, on));
    let runes = object(&derived["runes"]);
    let letters: Vec<&String> = object(&original["runes"]).keys().collect();
    if !letters
        .iter()
        .all(|letter| runes.contains_key(&picked(letter)))
    {
        return;
    }
    let wanted = Seen {
        spelling,
        on,
        derived: false,
    };
    let found = Seen {
        spelling,
        on,
        derived: true,
    };
    let order: Vec<&String> = runes
        .keys()
        .filter_map(|name| spelling.copies.get(name).map(|(letter, _)| (name, letter)))
        .filter(|(name, letter)| **name == picked(letter))
        .map(|(_, letter)| letter)
        .collect();
    if order != letters {
        faults.add(
            "the alphabet",
            Some(on),
            "the order of the letters".to_owned(),
            "is not the rune files', and it decides whose `groups:` a class name reads".to_owned(),
        );
    }
    for letter in letters {
        let source = &original["runes"][letter];
        let label = rune_label(letter);
        let want = wanted.rune(source, letter);
        let got = found.rune(&runes[&picked(letter)], letter);
        let mut lists: BTreeMap<&str, &[Value]> = got
            .lists
            .iter()
            .map(|(path, records)| (path.as_str(), records.as_slice()))
            .collect();
        for (path, records) in &want.lists {
            // A stance only one side has shows in the rest of the rune.
            if let Some(given) = lists.remove(path.as_str()) {
                compare_lists(source, path, records, given, |place, problem| {
                    faults.add(&label, Some(on), place, problem);
                });
            }
        }
        for (path, problem) in differences(&want.rest, &got.rest, "") {
            faults.add(&label, Some(on), format!("`{path}`"), problem);
        }
    }
}

/// Which of two records outranks the other. The engine takes two records that say the same and two that do not nest alike, as a conflict unless they ask for the same thing, so they are one answer here.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Rank {
    First,
    Second,
    Neither,
}

/// A record that applies under a subset, with its letter and its place among that letter's records.
struct Applying<'a> {
    record: &'a PolicyRecord,
    written: &'a Value,
    letter: &'a str,
    /// What the specificity order takes the record's `when:` for, or `None` for one it cannot expand, which no text settles with.
    matched: Option<MatchSet>,
}

/// The check that any two records of the derived spec that can apply together rank as the two of the rune files do.
///
/// The comparison of the records field by field does not show it, because the order counts names. A record whose `right:` names the copies of ·It with ss04 on is narrower than one that asks for the same ·It by every copy, and where the first outranks nothing in the rune files, or is outranked, it applies first in the derived spec.
///
/// The engine ranks an extend against an extend and a contract against a contract of one letter, for one side at one height ([`ams_kernel::specificity::pick_most_specific`]), and a prefer against a prefer of its mode, its own letter's or the letter's beside it. Two records rank the same in both specs in every such pair, so the engine gathers, orders and applies them the same. A refuse and a resolve are never ranked.
struct Ranks<'a> {
    /// The original spec and the derived one, each also as the document of it.
    specs: [(&'a SpecIndex, &'a Value); 2],
    spelling: &'a Spelling,
}

impl<'a> Ranks<'a> {
    fn check(&self, on: &Sets, faults: &mut Faults) {
        let letters: Vec<&str> = object(&self.specs[0].1["runes"])
            .keys()
            .map(String::as_str)
            .collect();
        for kind in ["extend", "contract"] {
            for letter in &letters {
                let pairs = self.applying(letter, kind, on);
                for (at, first) in pairs.iter().enumerate() {
                    for second in &pairs[at + 1..] {
                        if one_side(first[0].record, second[0].record) {
                            compare_ranks(first, second, on, faults);
                        }
                    }
                }
            }
        }
        let prefers: Vec<Vec<[Applying<'a>; 2]>> = letters
            .iter()
            .map(|letter| self.applying(letter, "prefer", on))
            .collect();
        for (at, ours) in prefers.iter().enumerate() {
            for (place, first) in ours.iter().enumerate() {
                for second in &ours[place + 1..] {
                    if one_mode(first, second) {
                        compare_ranks(first, second, on, faults);
                    }
                }
                for second in prefers[at + 1..].iter().flatten() {
                    if one_mode(first, second) && self.stand_together(&first[0], &second[0]) {
                        compare_ranks(first, second, on, faults);
                    }
                }
            }
        }
    }

    /// The records of a letter and kind that apply under the subset, each as the original spec has it and as the derived one does. The comparison field by field has found the two lists alike.
    fn applying(&self, letter: &'a str, kind: &str, on: &Sets) -> Vec<[Applying<'a>; 2]> {
        let [original, derived] = [false, true].map(|is_derived| {
            let (index, document) = self.specs[usize::from(is_derived)];
            let name = if is_derived {
                copy_name(letter, &self.spelling.state(letter, on))
            } else {
                letter.to_owned()
            };
            let seen = Seen {
                spelling: self.spelling,
                on,
                derived: is_derived,
            };
            let owner = index.sym_of(&name).expect("the spec holds the letter");
            let policy = &index.rune(owner).expect("the spec holds the letter").policy;
            let records = match kind {
                "extend" => &policy.extend,
                "contract" => &policy.contract,
                _ => &policy.prefer,
            };
            array(&document["runes"][&name]["policy"][kind])
                .iter()
                .zip(records)
                .filter(|(written, _)| seen.record(written, letter).is_some())
                .map(|(written, record)| Applying {
                    record,
                    written,
                    letter,
                    matched: match_set(index, &record.when, Some(owner)).ok(),
                })
                .collect::<Vec<_>>()
        });
        original
            .into_iter()
            .zip(derived)
            .map(|(original, derived)| [original, derived])
            .collect()
    }

    /// Whether two letters' records can apply at one place: the letters stand side by side, one way or the other, and each record admits the other's letter there.
    fn stand_together(&self, first: &Applying<'a>, second: &Applying<'a>) -> bool {
        let index = self.specs[0].0;
        let admits = |ours: &Applying<'a>, side: WhenSide, theirs: &Applying<'a>| {
            let letter = index.sym_of(theirs.letter);
            ours.matched
                .as_ref()
                .zip(letter)
                .is_some_and(|(matched, letter)| admits_letter(matched, side, letter))
        };
        (admits(first, WhenSide::Right, second) && admits(second, WhenSide::Left, first))
            || (admits(second, WhenSide::Right, first) && admits(first, WhenSide::Left, second))
    }
}

/// Whether a match set holds some window with `letter` next to the record's own on `side`.
fn admits_letter(matched: &MatchSet, side: WhenSide, letter: Sym) -> bool {
    let key = AxisKey::Side {
        side,
        depth: 0,
        axis: ConditionAxis::Family,
    };
    match matched {
        MatchSet::Axes(axes) => axes.get(&key).is_none_or(|names| names.contains(&letter)),
        MatchSet::Boxes(boxes) => boxes.iter().any(|one| match one.get(&key) {
            None => true,
            Some(Values::Only(names)) => names.contains(&letter),
            Some(Values::AllBut(names)) => !names.contains(&letter),
        }),
    }
}

/// Whether two extend or two contract records can adjust one side of one cell.
fn one_side(first: &PolicyRecord, second: &PolicyRecord) -> bool {
    first.entry == second.entry
        && first.exit == second.exit
        && (first.stance.is_none() || second.stance.is_none() || first.stance == second.stance)
}

/// Whether two prefers are read in one stage: the absolute ones, or the others.
fn one_mode(first: &[Applying<'_>; 2], second: &[Applying<'_>; 2]) -> bool {
    let absolute = |prefer: &[Applying<'_>; 2]| prefer[0].written["mode"] == "absolute";
    absolute(first) == absolute(second)
}

/// Reports two records that rank otherwise in the derived spec than in the original.
fn compare_ranks(
    first: &[Applying<'_>; 2],
    second: &[Applying<'_>; 2],
    on: &Sets,
    faults: &mut Faults,
) {
    let rank = |spec: usize| -> Option<Rank> {
        let (first, second) = (
            first[spec].matched.as_ref()?,
            second[spec].matched.as_ref()?,
        );
        Some(match compare_match_sets(first, second) {
            Ordering::AOutranks => Rank::First,
            Ordering::BOutranks => Rank::Second,
            Ordering::Equal | Ordering::Incomparable => Rank::Neither,
        })
    };
    let (Some(wanted), Some(found)) = (rank(0), rank(1)) else {
        return;
    };
    if wanted == found {
        return;
    }
    let [ours, theirs] = [first, second].map(|pair| &pair[0]);
    let mut other = record_place(theirs.written, "a record without a place");
    if ours.letter != theirs.letter {
        other = format!("{other} of {}", rune_label(theirs.letter));
    }
    let found = match found {
        Rank::First => "outranks",
        Rank::Second => "is outranked by",
        Rank::Neither => "neither outranks nor is outranked by",
    };
    let wanted = match wanted {
        Rank::First => "it outranks that one",
        Rank::Second => "that one outranks it",
        Rank::Neither => "neither outranks the other",
    };
    faults.add(
        &rune_label(ours.letter),
        Some(on),
        record_place(ours.written, "a record without a place"),
        format!("{found} {other}, and by the rune files {wanted}"),
    );
}

/// What two records written at one place in one rune file share.
fn identity(record: &Value) -> (&Value, Option<&Value>) {
    (&record["provenance"], record.get("id"))
}

/// Reports how the derived list `found` departs from `wanted`. The longest run of equal records in one order is set aside first, so one record too many or too few is reported as itself and not as a change to every record after it.
fn compare_lists(
    source: &Value,
    path: &str,
    wanted: &[Value],
    found: &[Value],
    mut report: impl FnMut(String, String),
) {
    if wanted == found {
        return;
    }
    let (rows, columns) = (wanted.len(), found.len());
    let mut common = vec![vec![0usize; columns + 1]; rows + 1];
    for row in (0..rows).rev() {
        for column in (0..columns).rev() {
            common[row][column] = if wanted[row] == found[column] {
                common[row + 1][column + 1] + 1
            } else {
                common[row + 1][column].max(common[row][column + 1])
            };
        }
    }
    let (mut absent, mut extra) = (Vec::new(), Vec::new());
    let (mut row, mut column) = (0, 0);
    while row < rows || column < columns {
        if row < rows && column < columns && wanted[row] == found[column] {
            row += 1;
            column += 1;
        } else if column == columns
            || (row < rows && common[row + 1][column] >= common[row][column + 1])
        {
            absent.push(row);
            row += 1;
        } else {
            extra.push(column);
            column += 1;
        }
    }
    for row in absent {
        let record = &wanted[row];
        let place = record_place(record, &format!("{path}[{row}]"));
        let partner = extra
            .iter()
            .position(|&column| found[column] == *record)
            .or_else(|| {
                extra
                    .iter()
                    .position(|&column| identity(&found[column]) == identity(record))
            });
        let Some(partner) = partner else {
            report(
                place,
                "does not apply, and by the rune file it does".to_owned(),
            );
            continue;
        };
        let given = &found[extra.remove(partner)];
        if given == record {
            report(
                place,
                "comes in another place in its list, whose order can decide which record applies"
                    .to_owned(),
            );
            continue;
        }
        for (field, problem) in differences(record, given, "") {
            report(place.clone(), format!("has `{field}` wrong: it {problem}"));
        }
    }
    for column in extra {
        let record = &found[column];
        let place = record_place(record, &format!("{path}[{column}]"));
        let written = listed_records(source, path)
            .iter()
            .filter(|written| identity(written) == identity(record));
        let gates: BTreeSet<&str> = written
            .clone()
            .filter_map(|written| {
                written["feature"]
                    .as_str()
                    .or_else(|| written["when"].get("feature").and_then(Value::as_str))
            })
            .collect();
        let problem = if !gates.is_empty() {
            let gates: Vec<&str> = gates.into_iter().collect();
            format!(
                "applies, and the rune file turns it on only with {}",
                joined(&gates, "or")
            )
        } else if written.count() > 0 {
            "applies once more than the rune file has it".to_owned()
        } else {
            "applies, and the rune file has no such record".to_owned()
        };
        report(place, problem);
    }
}

/// The original rune's records or unlocks at a list's path.
fn listed_records<'v>(rune: &'v Value, path: &str) -> &'v [Value] {
    let list = path
        .split('.')
        .try_fold(rune, |at, key| at.get(key))
        .and_then(Value::as_array);
    list.map_or(&[], Vec::as_slice)
}

/// What is wrong with a value: the letters it leaves out or adds for two lists of letters, and otherwise `is X, and should be Y`.
fn differs(found: &Value, wanted: &Value) -> String {
    let letters = |value: &Value| -> Option<Vec<String>> {
        let items = value.as_array()?;
        items
            .iter()
            .all(is_letter)
            .then(|| items.iter().map(value_words).collect())
    };
    if let (Some(have), Some(want)) = (letters(found), letters(wanted)) {
        let beyond = |some: &[String], others: &[String]| -> Vec<String> {
            some.iter()
                .filter(|letter| !others.contains(letter))
                .cloned()
                .collect()
        };
        let (left_out, added) = (beyond(&want, &have), beyond(&have, &want));
        let mut parts = Vec::new();
        if !left_out.is_empty() {
            parts.push(format!("leaves out {}", listed(&left_out)));
        }
        if !added.is_empty() {
            parts.push(format!("adds {}", listed(&added)));
        }
        if !parts.is_empty() {
            return parts.join(" and ");
        }
    }
    format!(
        "is {}, and should be {}",
        value_words(found),
        value_words(wanted)
    )
}

/// Each field in which `found` departs from `wanted`, by its path as the rune files spell it, with what is wrong there.
fn differences(wanted: &Value, found: &Value, path: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    gather_differences(wanted, found, path, &mut out);
    out
}

fn gather_differences(wanted: &Value, found: &Value, path: &str, out: &mut Vec<(String, String)>) {
    // Two objects can be equal and list their keys in another order, which the model keeps.
    if wanted == found && !wanted.is_object() {
        return;
    }
    match (wanted, found) {
        (Value::Object(want), Value::Object(have)) => {
            let at = |key: &str| {
                let key = match key {
                    "klass" => "class",
                    "except_" => "except",
                    other => other,
                };
                if path.is_empty() {
                    key.to_owned()
                } else {
                    format!("{path}.{key}")
                }
            };
            for (key, value) in want {
                match have.get(key) {
                    Some(given) => gather_differences(value, given, &at(key), out),
                    None => out.push((at(key), "is missing".to_owned())),
                }
            }
            for key in have.keys().filter(|key| !want.contains_key(*key)) {
                out.push((at(key), "is not in the rune files".to_owned()));
            }
            if want.len() == have.len()
                && have.keys().all(|key| want.contains_key(key))
                && !want.keys().eq(have.keys())
            {
                let named = |map: &Map<String, Value>| {
                    listed(&map.keys().map(|key| format!("`{key}`")).collect::<Vec<_>>())
                };
                out.push((
                    path.to_owned(),
                    format!("lists {}, and should list {}", named(have), named(want)),
                ));
            }
        }
        (Value::Array(want), Value::Array(have))
            if want.len() == have.len() && want.iter().chain(have).any(|item| item.is_object()) =>
        {
            for (at, (value, given)) in want.iter().zip(have).enumerate() {
                gather_differences(value, given, &format!("{path}[{at}]"), out);
            }
        }
        _ => out.push((path.to_owned(), differs(found, wanted))),
    }
}

fn is_letter(value: &Value) -> bool {
    value.as_str().is_some_and(|name| name.starts_with("qs"))
}

/// A value as a message writes it: letters by their names, nothing for an empty or absent one, and anything else as the dump has it.
fn value_words(value: &Value) -> String {
    let letter = |name: &str| match name.split_once('@') {
        Some((letter, state)) => format!(
            "{} with {} on",
            rune_label(letter),
            listed(&state.split('_').collect::<Vec<_>>())
        ),
        None => rune_label(name),
    };
    match value {
        Value::Null => "nothing".to_owned(),
        Value::String(text) if is_letter(value) => letter(text),
        Value::String(text) => format!("`{text}`"),
        Value::Array(items) if items.is_empty() => "nothing".to_owned(),
        Value::Array(items) if items.iter().all(is_letter) => listed(
            &items
                .iter()
                .filter_map(Value::as_str)
                .map(letter)
                .collect::<Vec<_>>(),
        ),
        other => format!("`{other}`"),
    }
}

#[cfg(test)]
mod tests;
