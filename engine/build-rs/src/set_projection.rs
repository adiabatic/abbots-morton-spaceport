//! The check that the spec of the one table shipped for every combination of the stylistic sets says what the rune files say. `ams-build check-sets` runs it over two dumps, and [`check`] is the function a build calls.
//!
//! That table is built over a derived spec, in which each letter a settlement set changes (·Tea, ·It and ·Owe) has a copy for each state of its own sets: `qsTea` with none of them on, `qsTea@ss05` with `ss05` on, `qsTea@ss03_ss05` with both. The derived spec is settled with every set on, so what a copy's sets leave off must be absent from the copy, and a record of another letter that a set turns on must name, in its `right:`, only the copies with that set on.
//!
//! **What is proved.** For every subset of the settlement sets, keep of each letter in the derived spec only the copy that subset picks, and spell it bare. The result must be the original spec as that subset sees it: every record and unlock the subset leaves off dropped, and everything else as the rune files give it, field by field and in the rune files' order.
//!
//! No single subset shows a breach of the rules below, because the table also settles texts that mix two states of one letter, which nobody can type, because the specificity order counts the letters a record names and the axes it constrains, and because the engine reads some conditions where the letter is out of sight.
//!
//! - Every condition, group and class names all of a letter's copies or none. The left slot holds a settled cell, whose name carries no set, and in a right slot fewer copies than the rune file means make a record more specific than it is, or one that is counted as met where the slot is unknown.
//! - The exception is the `right:` of a refuse, extend, contract or resolve that the rune file turns on with a set that does not change the record's own letter ([`Spelling::gates_of`]). Of each letter the set changes, it names exactly the copies with that set on, which is how the derived spec says when the record applies.
//! - Such a record has no `feature:` in the derived spec, since its `right:` says the same. Every other record has the `feature:` the rune file gives it, or none where that gives none, because the specificity order counts the axis.
//! - Every `against:` of a `resolve:` that names a letter is there once for each of its copies, the letter's own `resolve:` against itself included.
//! - A record that a set turns on, of a letter that set does not change, is a refuse, extend, contract or resolve whose `right:` lists letters in its `family:`, each of which the set changes. No derived spec can express any other. The left slot does not show a set. A prefer is also read several letters ahead, where the letter in `right:` is past the window and the condition counts as met, so the prefer would apply with the set off; an unlock that asks for a second set is read the same way. A resolve is read only when the letter to the right has a record in the conflict, so its right slot is always known. This rule reads the original spec alone, and when it fails nothing else is checked.
//!
//! **What it does not see.** How the kernel reads the derived spec: that it takes a left cell back to the bare letter, asks the original spec which ligatures form, and asks the original letter whether an entry an unlock adds makes it lockable after a ZWNJ. Nor whether every text that mixes two states of one letter settles without an error.
//!
//! The renamed letters, their sets and the subsets come from the original spec ([`crate::markers::marker_features`], which also decides the marker copies the font substitutes). The check shares no code with the derivation. Both specs are compared as the documents the kernel's emitter writes, so a field the model gains is compared without being named here. A message says what is wrong, in which record and under which sets; what to write instead is the kernel's to say, whose own refusals come first in a build.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;

use ams_kernel::emit::emit_spec;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_document::rune_label;
use serde_json::{Map, Value, json};

use crate::markers::marker_features;
use crate::view::View;

/// The policy lists, in the dump's names.
const KINDS: [&str; 5] = ["refuse", "prefer", "extend", "contract", "resolve"];

/// Some of the settlement sets: the ones a subset turns on, or the ones a copy stands for.
type Sets = BTreeSet<String>;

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
pub fn check(original: &SpecIndex, derived: &SpecIndex) -> Result<Passed, Faults> {
    let features = marker_features(View::new(original));
    let sets: Vec<String> = features
        .values()
        .flatten()
        .cloned()
        .collect::<Sets>()
        .into_iter()
        .collect();
    let original = document(original);
    let derived = document(derived);
    let mut faults = Faults::new(&sets);
    unconfined_records(&original, &features, &mut faults);
    if !faults.is_empty() {
        faults.unconfined = true;
        return Err(faults);
    }
    let spelling = Spelling::new(&original, &derived, features);
    spelling.check_copies(&original, &derived, &mut faults);
    spelling.check_names(&original, &derived, &mut faults);
    spelling.check_against(&derived, &mut faults);
    check_registry(&original, &derived, &spelling, &mut faults);
    for on in subsets(&sets) {
        check_subset(&original, &derived, &spelling, &on, &mut faults);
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
fn subsets(sets: &[String]) -> Vec<Sets> {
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
fn listed<T: AsRef<str>>(items: &[T]) -> String {
    let items: Vec<&str> = items.iter().map(AsRef::as_ref).collect();
    match items.split_last() {
        None => "nothing".to_owned(),
        Some((last, [])) => (*last).to_owned(),
        Some((last, rest)) => format!("{} and {last}", rest.join(", ")),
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
                if confined && kind != "prefer" {
                    continue;
                }
                let problem = if confined {
                    format!(
                        "a prefer is also read several letters ahead, where the letter in `right:` is out of sight and counts as a match, so it could apply with {set} off"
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
fn copy_name(letter: &str, state: &Sets) -> String {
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

    /// The sets that turn this derived record on in the rune file of `source`, its letter in the original spec, and do not change that letter. [`unconfined_records`] leaves no prefer with one. A record that differs from every one of the rune file is taken for the one written at the same place, so that its fault is the difference alone.
    fn gates_of<'v>(
        &self,
        source: &'v Value,
        letter: &str,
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
            .filter(|set| !self.sets_of(letter).iter().any(|own| own == set))
            .collect()
    }

    /// Checks that every condition, group and class of the derived spec names all of a letter's copies or none, but for the `right:` of a record another letter's set turns on.
    fn check_names(&self, original: &Value, derived: &Value, faults: &mut Faults) {
        let none = BTreeSet::new();
        for (name, rune) in object(&derived["runes"]) {
            let Some((letter, _)) = self.copies.get(name) else {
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
                    let gates = self.gates_of(source, letter, kind, record);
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
                    listed(&gates)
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
                        format!("has an `against:` that names {named} of the {} copies of {target}. It must name every copy, because the table also settles texts in which two letters stand side by side in different states.", held.len()),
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
    /// The `when:` of a record or unlock of `letter`, or `None` when it does not hold under the subset. In the original spec that is when its set is off. A set that does not change the letter leaves the `when:` it turns on, since the derived spec says it in `right:`. In the derived spec, whose sets are all on, it is when its right slot names no letter's copy the subset picks. Everywhere else a letter counts for any of its copies, which [`Spelling::check_names`] holds to be all of them.
    fn when(&self, when: &Value, letter: &str) -> Option<Value> {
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
            if !self.spelling.sets_of(letter).iter().any(|own| own == set) {
                seen["feature"] = Value::Null;
            }
        }
        Some(seen)
    }

    fn record(&self, record: &Value, letter: &str) -> Option<Value> {
        let mut seen = record.clone();
        seen["when"] = self.when(&record["when"], letter)?;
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
            seen["when"] = self.when(&unlock["when"], letter)?;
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
                listed(&gates)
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
mod tests {
    use super::*;
    use crate::literals::Codepoint;
    use crate::settle::{Modes, Outcome, Request, Settler};
    use ams_kernel::index::fixtures::{condition, index_of, names, record, when};

    /// The rune files' dump narrowed to ·It, ·May, ·No, ·Owe, ·Oy, ·Tea and ·Tea+Oy, and the derived spec of it. The derived one was written by the prototype of the design and not by the kernel, so it is a second author's reading of the same definition. Neither tracks the rune files: the check compares the two with each other.
    const ORIGINAL: &str = include_str!("../tests/fixtures/check-sets/original.json");
    const DERIVED: &str = include_str!("../tests/fixtures/check-sets/derived.json");

    const TEAS: [&str; 4] = ["qsTea", "qsTea@ss03", "qsTea@ss05", "qsTea@ss03_ss05"];

    fn specs() -> (Value, Value) {
        let read = |text| serde_json::from_str(text).expect("the fixture is JSON");
        (read(ORIGINAL), read(DERIVED))
    }

    fn outcome(original: &Value, derived: &Value) -> Result<String, String> {
        check(
            &index_of(&original.to_string()),
            &index_of(&derived.to_string()),
        )
        .map(|passed| passed.to_string())
        .map_err(|faults| faults.to_string())
    }

    /// The fault lines the check gives for the fixture's derived spec after `mutate`, each checked to name no copy by its name in the derived spec.
    fn faults(mutate: impl FnOnce(&mut Value)) -> Vec<String> {
        let (original, mut derived) = specs();
        mutate(&mut derived);
        fault_lines(&original, &derived)
    }

    fn fault_lines(original: &Value, derived: &Value) -> Vec<String> {
        let message = outcome(original, derived).expect_err("the mutation is a fault");
        assert!(!message.contains('@'), "{message}");
        message
            .lines()
            .skip(1)
            .map(|line| line.trim_start().to_owned())
            .collect()
    }

    fn policy<'v>(spec: &'v mut Value, rune: &str, kind: &str) -> &'v mut Vec<Value> {
        spec["runes"][rune]["policy"][kind]
            .as_array_mut()
            .expect("a policy list")
    }

    /// A record in the dump's form, written at `made-up.yaml`'s `path`.
    fn made(kind: &str, path: &str, fields: &[(&str, &str)]) -> Value {
        let kind = format!("\"{kind}\"");
        let provenance = names(&["made-up.yaml", path]);
        let mut all = vec![("kind", kind.as_str()), ("provenance", provenance.as_str())];
        all.extend_from_slice(fields);
        serde_json::from_str(&record(&all)).expect("a record is JSON")
    }

    fn family(letters: &[&str]) -> String {
        condition(&[("family", &names(letters))])
    }

    #[test]
    fn the_prototypes_derived_spec_gives_back_the_original() {
        let (original, derived) = specs();
        assert_eq!(
            outcome(&original, &derived).expect("the fixture passes"),
            "all 16 combinations of ss03, ss04, ss05 and ss07 give back the original spec; the sets change ·It, ·Owe and ·Tea"
        );
    }

    /// A spec whose sets change no letter is its own derived spec.
    #[test]
    fn a_spec_without_sets_is_checked_against_itself() {
        let (mut original, _) = specs();
        for rune in ["qsIt", "qsOwe", "qsTea"] {
            for (_, stance) in original["runes"][rune]["stances"]
                .as_object_mut()
                .expect("stances")
            {
                stance["surface"]["unlocks"] = json!([]);
            }
        }
        for (rune, kind) in [("qsMay", "extend"), ("qsMay", "refuse")] {
            policy(&mut original, rune, kind).retain(|record| record["when"]["feature"].is_null());
        }
        let same = original.clone();
        assert_eq!(
            outcome(&original, &same).expect("nothing changes"),
            "no set changes a letter, and the derived spec is the original one"
        );
    }

    #[test]
    fn a_dropped_unlock_is_named_with_the_sets_that_miss_it() {
        let lines = faults(|derived| {
            derived["runes"]["qsOwe@ss07"]["stances"]["sole"]["surface"]["unlocks"] = json!([]);
        });
        assert_eq!(
            lines,
            [
                "·Owe with ss07 on: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml does not apply, and by the rune file it does"
            ]
        );
    }

    /// The derived spec is settled with every set on, so an unlock left on a copy without its set applies whatever its `feature:` says.
    #[test]
    fn an_unlock_kept_on_the_copy_without_its_set_is_a_fault() {
        let lines = faults(|derived| {
            let kept =
                derived["runes"]["qsOwe@ss07"]["stances"]["sole"]["surface"]["unlocks"].clone();
            derived["runes"]["qsOwe"]["stances"]["sole"]["surface"]["unlocks"] = kept;
        });
        assert_eq!(
            lines,
            [
                "·Owe with ss07 off: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml applies, and the rune file turns it on only with ss07"
            ]
        );
    }

    /// ·May's `policy.refuse[2]` is turned on by ss03 and names ·Tea in its `right:`.
    fn narrow(derived: &mut Value, copies: &[&str]) {
        let gated = policy(derived, "qsMay", "refuse")
            .iter_mut()
            .find(|record| record["provenance"][1] == "policy.refuse[2]")
            .expect("·May's set-gated refuse");
        assert_eq!(
            gated["when"]["right"]["family"],
            json!(["qsTea@ss03", "qsTea@ss03_ss05"])
        );
        gated["when"]["right"]["family"] = json!(copies);
    }

    #[test]
    fn a_record_not_narrowed_applies_with_its_set_off() {
        assert_eq!(
            faults(|derived| narrow(derived, &TEAS)),
            [
                "·May with ss03 off: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml applies, and the rune file turns it on only with ss03"
            ]
        );
    }

    #[test]
    fn a_record_narrowed_too_far_is_missing_where_it_should_apply() {
        assert_eq!(
            faults(|derived| narrow(derived, &["qsTea@ss03"])),
            [
                "·May: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml names ·Tea in `when.right.family` only with ss03 on and ss05 off, and must name exactly the copies of ·Tea with ss03 on",
                "·May with ss03 and ss05 on: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml does not apply, and by the rune file it does"
            ]
        );
    }

    /// A condition that names several letters loses one of them under the subsets whose copy it leaves out, and the message gives the field with the letters it has and should have.
    #[test]
    fn a_right_condition_that_leaves_out_a_copy_is_named_by_field() {
        let (mut original, mut derived) = specs();
        let refuse = |letters: &[&str]| {
            made(
                "refuse",
                "policy.refuse[9]",
                &[("when", &when(&[("right", &family(letters))]))],
            )
        };
        policy(&mut original, "qsNo", "refuse").push(refuse(&["qsTea", "qsMay"]));
        policy(&mut derived, "qsNo", "refuse").push(refuse(&[
            "qsTea",
            "qsTea@ss03",
            "qsTea@ss03_ss05",
            "qsMay",
        ]));
        assert_eq!(
            fault_lines(&original, &derived),
            [
                "·No: `policy.refuse[9]` in made-up.yaml names ·Tea in `when.right.family` only with ss03 and ss05 off, or with ss03 on and ss05 off, or with ss03 and ss05 on, and must name every copy of ·Tea or none",
                "·No with ss05 on and ss03 off: `policy.refuse[9]` in made-up.yaml has `when.right.family` wrong: it leaves out ·Tea"
            ]
        );
    }

    #[test]
    fn a_missing_copy_is_named_by_its_sets() {
        assert_eq!(
            faults(|derived| {
                derived["runes"]
                    .as_object_mut()
                    .expect("runes")
                    .shift_remove("qsTea@ss03_ss05");
            }),
            [
                "·Tea: the copy with ss03 and ss05 on is missing, so no text with those sets can be spelled"
            ]
        );
    }

    /// A copy for a set that does not change the letter, a copy of a letter no set changes, a letter the rune files do not have, and a copy whose sets are named out of order are each extra.
    #[test]
    fn an_extra_copy_is_named_by_its_sets() {
        for (from, name, line) in [
            (
                "qsTea@ss05",
                "qsTea@ss07",
                "·Tea: the copy with ss07 on is extra: ·Tea changes by ss03 and ss05 alone",
            ),
            (
                "qsMay",
                "qsMay@ss05",
                "·May: the copy with ss05 on is extra: no set changes ·May",
            ),
            (
                "qsMay",
                "qsFee",
                "·Fee: it is a letter the rune files do not have",
            ),
            (
                "qsTea@ss03_ss05",
                "qsTea@ss05_ss03",
                "·Tea: the copy with ss05 and ss03 on is a second copy for that state, or is not named by its sets in order",
            ),
        ] {
            let lines = faults(|derived| {
                let mut copy = derived["runes"][from].clone();
                copy["name"] = json!(name);
                copy["codepoint"] = json!(0xF_FFFF);
                derived["runes"][name] = copy;
            });
            assert_eq!(lines, [line], "{name}");
        }
    }

    /// Two copies with one code point cannot be told apart in a text, and a copy without one is in no text.
    #[test]
    fn a_copy_has_a_code_point_of_its_own() {
        assert_eq!(
            faults(|derived| {
                derived["runes"]["qsTea@ss05"]["codepoint"] = json!(0xE652);
                derived["registry"]["families"]["qsTea@ss05"]["codepoint"] = json!(0xE652);
            }),
            [
                "·Tea: the code point of the copy with ss05 on and ss03 off is U+E652, which another letter has too"
            ]
        );
        assert_eq!(
            faults(|derived| {
                derived["runes"]["qsTea@ss05"]["codepoint"] = Value::Null;
                derived["registry"]["families"]["qsTea@ss05"]["codepoint"] = Value::Null;
            }),
            [
                "·Tea: the code point of the copy with ss05 on and ss03 off is missing, so no text can hold the copy"
            ]
        );
    }

    /// ·It's `policy.refuse[5]` names ·Owe in its `left:`. No subset shows the fault under every copy of ·It, because the projection takes a letter in a left slot for any of its copies.
    #[test]
    fn a_narrowed_left_slot_is_a_fault() {
        let lines = faults(|derived| {
            for it in ["qsIt", "qsIt@ss04"] {
                let refuse = policy(derived, it, "refuse")
                    .iter_mut()
                    .find(|record| record["provenance"][1] == "policy.refuse[5]")
                    .expect("·It's refuse after ·Owe");
                assert_eq!(
                    refuse["when"]["left"]["family"],
                    json!(["qsOwe", "qsOwe@ss07"])
                );
                refuse["when"]["left"]["family"] = json!(["qsOwe@ss07"]);
            }
        });
        assert_eq!(
            lines,
            [
                "·It: `policy.refuse[5]` in glyph_data/runes/qsIt.yaml names ·Owe in `when.left.family` only with ss07 on, and must name every copy of ·Owe or none"
            ]
        );
    }

    /// ·It named only with ss04 off is found wherever a condition, a group or a class can name a letter, and naming both its copies there passes.
    #[test]
    fn a_letter_named_in_part_is_found_wherever_a_name_stands() {
        let read = |text: String| -> Value { serde_json::from_str(&text).expect("JSON") };
        let excepting =
            |letters: &[&str]| read(condition(&[("except_", &format!("[{}]", family(letters)))]));
        let chained = |letters: &[&str]| read(condition(&[("then", &family(letters))]));
        let plain = |letters: &[&str]| read(family(letters));
        type Place<'a> = (&'a str, &'a dyn Fn(&mut Value, &[&str]));
        let refuse = |spec: &mut Value, side: &str, condition: Value| {
            let mut record = made("refuse", "x", &[("when", &when(&[]))]);
            record["when"][side] = condition;
            policy(spec, "qsMay", "refuse").push(record);
        };
        let unlock = |spec: &mut Value, side: &str, condition: Value| {
            for owe in ["qsOwe", "qsOwe@ss07"] {
                let Some(rune) = spec["runes"].get_mut(owe) else {
                    continue;
                };
                if let Some(unlock) = rune["stances"]["sole"]["surface"]["unlocks"].get_mut(0) {
                    if unlock["when"].is_null() {
                        unlock["when"] = read(when(&[]));
                    }
                    unlock["when"][side] = condition.clone();
                }
            }
        };
        let scope = |spec: &mut Value, side: &str, condition: Value| {
            let row = &mut spec["runes"]["qsMay"]["stances"];
            let (_, stance) = row
                .as_object_mut()
                .expect("stances")
                .iter_mut()
                .next()
                .expect("a stance");
            let (_, row) = stance["surface"][side]
                .as_object_mut()
                .expect("rows")
                .iter_mut()
                .next()
                .expect("a row");
            row["scope"] = json!([condition]);
        };
        let unlocked = "·Owe: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml";
        let places: [Place<'_>; 13] = [
            (
                "·May: `x` in made-up.yaml names ·It in `when.left.family`",
                &|spec, its| refuse(spec, "left", plain(its)),
            ),
            (
                "·May: `x` in made-up.yaml names ·It in `when.left.except[0].family`",
                &|spec, its| refuse(spec, "left", excepting(its)),
            ),
            (
                "·May: `x` in made-up.yaml names ·It in `when.right.family`",
                &|spec, its| refuse(spec, "right", plain(its)),
            ),
            (
                "·May: `x` in made-up.yaml names ·It in `when.right.except[0].family`",
                &|spec, its| refuse(spec, "right", excepting(its)),
            ),
            (
                "·May: `x` in made-up.yaml names ·It in `when.right.then.family`",
                &|spec, its| refuse(spec, "right", chained(its)),
            ),
            (
                &format!("{unlocked} names ·It in `when.left.family`"),
                &|spec, its| unlock(spec, "left", plain(its)),
            ),
            (
                &format!("{unlocked} names ·It in `when.left.except[0].family`"),
                &|spec, its| unlock(spec, "left", excepting(its)),
            ),
            (
                &format!("{unlocked} names ·It in `when.right.family`"),
                &|spec, its| unlock(spec, "right", plain(its)),
            ),
            (".surface.entries.", &|spec, its| {
                scope(spec, "entries", plain(its))
            }),
            (".surface.exits.", &|spec, its| {
                scope(spec, "exits", plain(its))
            }),
            (".surface.exits.", &|spec, its| {
                scope(spec, "exits", chained(its))
            }),
            ("·May: `policy.groups.made-up` names ·It", &|spec, its| {
                spec["runes"]["qsMay"]["policy"]["groups"]["made-up"] = json!(its);
            }),
            (
                "the script registry: `predicate_classes.made-up` names ·It",
                &|spec, its| {
                    spec["registry"]["predicate_classes"]["made-up"] = json!(its);
                },
            ),
        ];
        for (start, place) in places {
            let (mut original, right) = specs();
            place(&mut original, &["qsIt"]);
            let mut whole = right.clone();
            place(&mut whole, &["qsIt", "qsIt@ss04"]);
            assert!(outcome(&original, &whole).is_ok(), "{start}");
            let mut part = right.clone();
            place(&mut part, &["qsIt"]);
            let lines = fault_lines(&original, &part);
            assert!(
                lines.iter().any(|line| line.contains(start)
                    && line
                        .ends_with("only with ss04 off, and must name every copy of ·It or none")),
                "{start}: {lines:#?}"
            );
            let mut none = right;
            place(&mut none, &[]);
            assert!(outcome(&original, &none).is_err(), "{start}");
        }
    }

    /// ·Owe's own group names ·Owe, and each copy of ·Owe names only itself there. With ss07 on, the middle letter of ·Owe·Owe·Owe would lose the contraction the group gives it, and another letter's `class:` reads the same group.
    #[test]
    fn a_letters_own_group_names_every_copy() {
        let round = |spec: &mut Value, rune: &str, owes: &[&str]| {
            let mut members = vec!["qsNo"];
            members.extend_from_slice(owes);
            spec["runes"][rune]["policy"]["groups"]["round"] = json!(members);
        };
        let (mut original, derived) = specs();
        round(&mut original, "qsOwe", &["qsOwe"]);
        let copies = ["qsOwe", "qsOwe@ss07"];
        let (mut whole, mut own) = (derived.clone(), derived);
        for owe in copies {
            round(&mut whole, owe, &copies);
            round(&mut own, owe, &[owe]);
        }
        assert!(outcome(&original, &whole).is_ok());
        assert_eq!(
            fault_lines(&original, &own),
            [
                "·Owe: `policy.groups.round` names ·Owe only with ss07 off, and must name every copy of ·Owe or none",
                "·Owe: `policy.groups.round` names ·Owe only with ss07 on, and must name every copy of ·Owe or none",
            ]
        );
    }

    /// A record of ·It that its own set turns on, before ·It: the copy with the set off holds it too, with a `right:` that only the copies with the set on answer. Every subset gives the rune file back, and the engine counts the prefer as met while the slot is unknown.
    #[test]
    fn a_letters_own_gated_prefer_is_not_kept_on_the_copy_without_its_set() {
        let prefer = |its: &[&str]| {
            let when = when(&[("right", &family(its)), ("feature", "\"ss04\"")]);
            made(
                "prefer",
                "x",
                &[
                    ("when", &when),
                    ("mode", "\"absolute\""),
                    ("cell", r#"{"entry":"none"}"#),
                ],
            )
        };
        let (mut original, mut derived) = specs();
        policy(&mut original, "qsIt", "prefer").push(prefer(&["qsIt"]));
        policy(&mut derived, "qsIt@ss04", "prefer").push(prefer(&["qsIt", "qsIt@ss04"]));
        assert!(outcome(&original, &derived).is_ok());
        policy(&mut derived, "qsIt", "prefer").push(prefer(&["qsIt@ss04"]));
        let lines = fault_lines(&original, &derived);
        assert_eq!(
            lines[0],
            "·It: `x` in made-up.yaml names ·It in `when.right.family` only with ss04 on, and must name every copy of ·It or none"
        );
    }

    /// A derived record that departs from the rune file's in one field has that fault alone: the copies its `right:` names are still those the rune file's set asks for.
    #[test]
    fn a_wrong_field_of_a_gated_record_is_its_only_fault() {
        assert_eq!(
            faults(|derived| {
                let gated = policy(derived, "qsMay", "refuse")
                    .iter_mut()
                    .find(|record| record["provenance"][1] == "policy.refuse[2]")
                    .expect("·May's set-gated refuse");
                gated["when"]["word"] = json!("final");
            }),
            [
                "·May with ss03 on: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml has `when.word` wrong: it is `final`, and should be nothing"
            ]
        );
    }

    /// A letter's own set says by the copy that holds the record that it is on, so the record's `right:` still names every copy.
    #[test]
    fn a_letters_own_gated_record_names_every_copy() {
        let (mut original, derived) = specs();
        policy(&mut original, "qsOwe", "extend").push(extend(&["qsOwe"], "\"ss07\""));
        let with = |owes: &[&str]| {
            let mut derived = derived.clone();
            policy(&mut derived, "qsOwe@ss07", "extend").push(extend(owes, "\"ss07\""));
            derived
        };
        assert!(outcome(&original, &with(&["qsOwe", "qsOwe@ss07"])).is_ok());
        assert_eq!(
            fault_lines(&original, &with(&["qsOwe@ss07"])),
            [
                "·Owe: `x` in made-up.yaml names ·Owe in `when.right.family` only with ss07 on, and must name every copy of ·Owe or none"
            ]
        );
    }

    fn extend(letters: &[&str], set: &str) -> Value {
        let when = when(&[("right", &family(letters)), ("feature", set)]);
        made(
            "extend",
            "x",
            &[("when", &when), ("exit", "\"baseline\""), ("by", "1")],
        )
    }

    /// A record no set turns on names fewer copies than the rune file means, and every subset gives the rune file back: each copy of ·Owe names only itself, or one record of ·No is written as two that share ·Tea's copies. Either makes the record more specific than it is.
    #[test]
    fn a_record_no_set_turns_on_names_every_copy() {
        let (mut original, mut derived) = specs();
        policy(&mut original, "qsOwe", "extend").push(extend(&["qsOwe"], "null"));
        for owe in ["qsOwe", "qsOwe@ss07"] {
            policy(&mut derived, owe, "extend").push(extend(&[owe], "null"));
        }
        assert_eq!(
            fault_lines(&original, &derived),
            [
                "·Owe: `x` in made-up.yaml names ·Owe in `when.right.family` only with ss07 off, and must name every copy of ·Owe or none",
                "·Owe: `x` in made-up.yaml names ·Owe in `when.right.family` only with ss07 on, and must name every copy of ·Owe or none",
            ]
        );
        let (mut original, mut derived) = specs();
        policy(&mut original, "qsNo", "extend").push(extend(&["qsTea"], "null"));
        for teas in [&TEAS[..2], &TEAS[2..]] {
            policy(&mut derived, "qsNo", "extend").push(extend(teas, "null"));
        }
        let lines = fault_lines(&original, &derived);
        assert_eq!(lines.len(), 2, "{lines:#?}");
        assert!(
            lines[0].contains("names ·Tea in `when.right.family` only with ss03 and ss05 off, or"),
            "{lines:#?}"
        );
    }

    /// A `feature:` that no rune file wrote holds in the derived spec, whose sets are all on, and still counts in the specificity order.
    #[test]
    fn a_feature_the_rune_file_does_not_have_is_a_fault() {
        for (rune, copies) in [("qsNo", &["qsNo"][..]), ("qsTea", &TEAS)] {
            let (mut original, mut derived) = specs();
            policy(&mut original, rune, "extend").push(extend(&["qsTea"], "null"));
            for copy in copies {
                policy(&mut derived, copy, "extend").push(extend(&TEAS, "\"ss05\""));
            }
            assert_eq!(
                fault_lines(&original, &derived),
                [format!(
                    "{} whatever sets are on: `x` in made-up.yaml has `when.feature` wrong: it is `ss05`, and should be nothing",
                    rune_label(rune)
                )]
            );
        }
    }

    /// A gated resolve of a letter its set does not change is carried by its right slot, like a gated refuse.
    #[test]
    fn a_gated_resolve_names_the_copies_with_its_set_on() {
        let resolve = |teas: &[&str], against: &str, set: &str| {
            let when = when(&[("right", &family(teas)), ("feature", set)]);
            made(
                "resolve",
                "x",
                &[
                    ("when", &when),
                    ("against", &names(&[against, "theirs"])),
                    ("pick", r#"{"exit":"baseline"}"#),
                ],
            )
        };
        let (mut original, derived) = specs();
        policy(&mut original, "qsMay", "resolve").push(resolve(&["qsTea"], "qsTea", "\"ss05\""));
        let with = |right: &[&str]| {
            let mut derived = derived.clone();
            for tea in TEAS {
                policy(&mut derived, "qsMay", "resolve").push(resolve(right, tea, "null"));
            }
            derived
        };
        let narrowed = with(&["qsTea@ss05", "qsTea@ss03_ss05"]);
        assert!(outcome(&original, &narrowed).is_ok());
        assert_eq!(
            fault_lines(&original, &with(&TEAS)),
            [
                "·May with ss05 off: `x` in made-up.yaml applies, and the rune file turns it on only with ss05"
            ]
        );
    }

    /// The order of the letters decides whose group a class name reads, and the order of a letter's stances is the engine's order of candidates.
    #[test]
    fn letters_and_stances_come_in_the_rune_files_order() {
        let last = |object: &mut Value, key: &str| {
            let object = object.as_object_mut().expect("an object");
            let moved = object.shift_remove(key).expect("the key");
            object.insert(key.to_owned(), moved);
        };
        let (original, _) = specs();
        assert_ne!(
            object(&original["runes"])
                .keys()
                .next_back()
                .expect("a letter"),
            "qsMay"
        );
        assert_eq!(
            faults(|derived| last(&mut derived["runes"], "qsMay")),
            [
                "the alphabet whatever sets are on: the order of the letters is not the rune files', and it decides whose `groups:` a class name reads"
            ]
        );
        let first = object(&original["runes"]["qsTea"]["stances"])
            .keys()
            .next()
            .expect("a stance")
            .clone();
        let lines = faults(|derived| last(&mut derived["runes"]["qsTea@ss05"]["stances"], &first));
        assert_eq!(lines.len(), 1, "{lines:#?}");
        assert!(
            lines[0].starts_with("·Tea with ss05 on and ss03 off: `stances` lists `")
                && lines[0].contains("and should list `"),
            "{lines:#?}"
        );
    }

    /// The engine takes a letter's identity from its rune's `name`, and the specificity order takes its alphabet from the registry's families.
    #[test]
    fn a_copy_is_named_as_itself_and_listed_as_a_family() {
        let lines = faults(|derived| derived["runes"]["qsTea@ss05"]["name"] = json!("qsTea"));
        assert_eq!(lines.len(), 1, "{lines:#?}");
        assert!(
            lines[0].starts_with("·Tea: the name of the copy with ss05 on and ss03 off "),
            "{lines:#?}"
        );
        assert_eq!(
            faults(|derived| {
                derived["registry"]["families"]
                    .as_object_mut()
                    .expect("families")
                    .shift_remove("qsTea@ss05");
            }),
            [
                "·Tea: the registry entry of the copy with ss05 on and ss03 off is missing from the families"
            ]
        );
    }

    /// A `resolve:` of ·Tea against ·Tea is written once for each copy of ·Tea on each copy of ·Tea. One that names only the copy it stands on projects back exactly, and is a fault of its own.
    #[test]
    fn a_self_resolve_names_every_copy() {
        let resolve = |target: &str| {
            made(
                "resolve",
                "policy.resolve[0]",
                &[
                    ("against", &names(&[target, "theirs"])),
                    ("pick", r#"{"exit":"baseline"}"#),
                ],
            )
        };
        let (mut original, derived) = specs();
        policy(&mut original, "qsTea", "resolve").push(resolve("qsTea"));
        let with = |targets: &dyn Fn(&str) -> Vec<String>| {
            let mut derived = derived.clone();
            for tea in TEAS {
                for target in targets(tea) {
                    policy(&mut derived, tea, "resolve").push(resolve(&target));
                }
            }
            derived
        };
        let every = with(&|_| TEAS.iter().map(|tea| (*tea).to_owned()).collect());
        assert!(outcome(&original, &every).is_ok());
        let own = with(&|tea| vec![tea.to_owned()]);
        assert_eq!(
            fault_lines(&original, &own),
            [
                "·Tea: `policy.resolve[0]` in made-up.yaml has an `against:` that names 1 of the 4 copies of ·Tea. It must name every copy, because the table also settles texts in which two letters stand side by side in different states."
            ]
        );
    }

    #[test]
    fn a_changed_drawing_or_anchor_on_one_copy_is_named_by_field() {
        let lines = faults(|derived| {
            derived["runes"]["qsTea@ss05"]["stances"]["half"]["bitmap"]["y_offset"] = json!(-7);
        });
        assert_eq!(lines.len(), 1, "{lines:#?}");
        assert!(
            lines[0].starts_with(
                "·Tea with ss05 on and ss03 off: `stances.half.bitmap.y_offset` is `-7`, and should be `"
            ),
            "{lines:#?}"
        );
        let lines = faults(|derived| {
            derived["runes"]["qsIt@ss04"]["stances"]["sole"]["surface"]["exits"]["baseline"]["x"] =
                json!(40);
        });
        assert_eq!(lines.len(), 1, "{lines:#?}");
        assert!(
            lines[0].starts_with(
                "·It with ss04 on: `stances.sole.surface.exits.baseline.x` is `40`, and should be `"
            ),
            "{lines:#?}"
        );
    }

    /// A letter's own record keeps its `feature:` on the copies that have the set on, because the specificity order counts it.
    #[test]
    fn a_letters_own_record_keeps_its_gate() {
        let refuse = |set: &str| {
            made(
                "refuse",
                "policy.refuse[9]",
                &[("when", &when(&[("feature", set)]))],
            )
        };
        let (mut original, derived) = specs();
        policy(&mut original, "qsOwe", "refuse").push(refuse("\"ss07\""));
        let mut kept = derived.clone();
        policy(&mut kept, "qsOwe@ss07", "refuse").push(refuse("\"ss07\""));
        assert!(outcome(&original, &kept).is_ok());
        let mut dropped = derived;
        policy(&mut dropped, "qsOwe@ss07", "refuse").push(refuse("null"));
        assert_eq!(
            fault_lines(&original, &dropped),
            [
                "·Owe with ss07 on: `policy.refuse[9]` in made-up.yaml has `when.feature` wrong: it is nothing, and should be `ss07`"
            ]
        );
    }

    /// The order of a list, the letters of a group or class, and the registry are compared too.
    #[test]
    fn a_moved_record_a_class_member_and_the_registry_are_compared() {
        let lines = faults(|derived| {
            policy(derived, "qsMay", "refuse").swap(0, 1);
            derived["registry"]["heights"]["x-height"] = json!(6);
            derived["registry"]["predicate_classes"]["can-enter-at-baseline"]
                .as_array_mut()
                .expect("a class")
                .retain(|member| member != "qsTea@ss05");
            for group in derived["runes"]["qsMay"]["policy"]["groups"]
                .as_object_mut()
                .expect("groups")
                .values_mut()
            {
                *group = json!([]);
            }
        });
        assert_eq!(lines.len(), 4, "{lines:#?}");
        let found = |start: &str| lines.iter().any(|line| line.starts_with(start));
        assert!(
            found("the script registry: `heights.x-height` is `6`, and should be `5`"),
            "{lines:#?}"
        );
        assert!(
            found(
                "the script registry: `predicate_classes.can-enter-at-baseline` names ·Tea only with ss03 and ss05 off, or"
            ),
            "{lines:#?}"
        );
        assert!(
            found("·May whatever sets are on: `policy.groups."),
            "{lines:#?}"
        );
        assert!(
            lines.iter().any(
                |line| line.starts_with("·May whatever sets are on: `policy.refuse[")
                    && line.contains("comes in another place in its list")
            ),
            "{lines:#?}"
        );
    }

    /// What the confinement rule says of one record added to `rune`, with the original spec given as its own derived one, since the rule reads only the original.
    fn refusal(rune: &str, record: Value) -> Option<String> {
        let (mut original, _) = specs();
        let kind = record["kind"].as_str().expect("a kind").to_owned();
        policy(&mut original, rune, &kind).push(record);
        let same = original.clone();
        let message =
            outcome(&original, &same).expect_err("a spec with sets is not its own derived spec");
        message
            .starts_with("the rune files hold set-gated records")
            .then(|| {
                let lines: Vec<&str> = message.lines().skip(1).collect();
                assert_eq!(lines.len(), 1, "{message}");
                lines[0].trim_start().to_owned()
            })
    }

    /// A set-gated record of a letter its set does not change passes only as a refuse, extend, contract or resolve record whose `right:` lists letters the set changes, and each refusal says why.
    #[test]
    fn a_gated_record_is_confined_by_its_right_slot() {
        let gated = |kind: &str, left: &[&str], right: &[&str]| {
            let side = |letters: &[&str]| {
                if letters.is_empty() {
                    "null".to_owned()
                } else {
                    family(letters)
                }
            };
            let when = when(&[
                ("left", &side(left)),
                ("right", &side(right)),
                ("feature", "\"ss05\""),
            ]);
            made(kind, "x", &[("when", &when)])
        };
        for kind in ["refuse", "extend", "contract", "resolve"] {
            assert_eq!(refusal("qsMay", gated(kind, &[], &["qsTea"])), None);
            assert_eq!(refusal("qsMay", gated(kind, &["qsTea"], &["qsTea"])), None);
        }
        assert_eq!(refusal("qsTea", gated("prefer", &["qsMay"], &[])), None);
        let refused = |record| refusal("qsMay", record).expect("the record is refused");
        assert_eq!(
            refused(gated("extend", &["qsTea"], &[])),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and only its `left:` names ·Tea. A settled letter on the left does not show which sets it had, so the record would not follow ss05"
        );
        assert_eq!(
            refused(gated("extend", &[], &["qsTea", "qsIt"])),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` names ·It, which ss05 does not change either, so there it would apply with ss05 off"
        );
        assert_eq!(
            refused(gated("resolve", &[], &[])),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` lists no letters, so it would apply with ss05 off"
        );
        assert_eq!(
            refused(gated("prefer", &[], &["qsTea"])),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and a prefer is also read several letters ahead, where the letter in `right:` is out of sight and counts as a match, so it could apply with ss05 off"
        );
        let mut classed = gated("extend", &[], &["qsTea"]);
        classed["when"]["right"] =
            serde_json::from_str(&condition(&[("klass", &names(&["round"]))])).expect("JSON");
        assert_eq!(
            refused(classed),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` lists no letters in a `family:`, only `class:` `round`, so it would apply with ss05 off"
        );
    }

    /// An unlock that also asks for a set of another letter is refused.
    #[test]
    fn an_unlock_that_asks_for_another_letters_set_is_refused() {
        let (mut original, derived) = specs();
        original["runes"]["qsOwe"]["stances"]["sole"]["surface"]["unlocks"][0]["when"]["feature"] =
            json!("ss04");
        assert_eq!(
            fault_lines(&original, &derived),
            [
                "·Owe: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml asks for ss04 beside its own set, and ss04 does not change ·Owe, so no copy of ·Owe shows whether ss04 is on"
            ]
        );
    }

    /// A fault under subsets that no one state of the sets describes lists the first of them.
    #[test]
    fn subsets_are_described_by_the_sets_that_decide_them() {
        let sets = ["ss03", "ss04", "ss05"].map(str::to_owned);
        let on = |names: &[&str]| {
            names
                .iter()
                .map(|name| (*name).to_owned())
                .collect::<Sets>()
        };
        assert_eq!(subset_words(&subsets(&sets), &sets), "whatever sets are on");
        assert_eq!(
            subset_words(&[on(&["ss03"]), on(&["ss03", "ss04"])], &sets),
            "with ss03 on and ss05 off"
        );
        assert_eq!(
            subset_words(&[on(&[]), on(&["ss03", "ss04"])], &sets),
            "with no set and ss03+ss04 on"
        );
        assert_eq!(
            subset_words(&subsets(&sets)[..5], &sets),
            "with no set, ss03, ss04, ss03+ss04 and ss05 on"
        );
        assert_eq!(
            subset_words(&subsets(&sets)[..6], &sets),
            "with no set, ss03, ss04, ss03+ss04 and 2 other combinations on"
        );
    }

    /// Why a prefer cannot be confined by its right slot. ·May prefers not to be entered before ·Tea, with ss05. In the derived spec the record names the copies of ·Tea with ss05 on, which is all a derivation could write. With no set on, ·It·No·No·It·May holds no ·Tea and the record is off, and yet the derived spec settles the first ·It another way: four letters ahead, what follows ·May is unknown, and the prefer counts its `right:` as met.
    #[test]
    fn a_prefer_narrowed_by_its_right_slot_applies_with_its_set_off() {
        let prefer = |teas: &[&str], set: &str| {
            let when = when(&[("right", &family(teas)), ("feature", set)]);
            made(
                "prefer",
                "x",
                &[
                    ("when", &when),
                    ("mode", "\"absolute\""),
                    ("cell", r#"{"entry":"none"}"#),
                ],
            )
        };
        let first_exit = |spec: &Value, sets: &[&str]| {
            let index = index_of(&spec.to_string());
            let sets: Vec<String> = sets.iter().map(|set| (*set).to_owned()).collect();
            let text = [0xE670, 0xE666, 0xE666, 0xE670, 0xE665].map(Codepoint::of);
            let settled = Settler::new(&index, "spec.json", Modes::default())
                .settle(&[Request::new(text.to_vec(), &sets)])
                .expect("the text settles");
            let Outcome::Settled(trace) = &settled[0][0] else {
                panic!("·It is a letter");
            };
            trace
                .settled
                .cell
                .exit
                .map(|height| index.resolve(height).to_owned())
        };
        let every = ["ss03", "ss04", "ss05", "ss07"];
        let (mut original, mut derived) = specs();
        assert_eq!(first_exit(&derived, &every), first_exit(&original, &[]));
        policy(&mut original, "qsMay", "prefer").push(prefer(&["qsTea"], "\"ss05\""));
        policy(&mut derived, "qsMay", "prefer")
            .push(prefer(&["qsTea@ss05", "qsTea@ss03_ss05"], "null"));
        assert_eq!(first_exit(&original, &[]).as_deref(), Some("x-height"));
        assert_eq!(first_exit(&derived, &every).as_deref(), Some("baseline"));
        assert!(
            fault_lines(&original, &derived)[0]
                .contains("a prefer is also read several letters ahead")
        );
    }
}
