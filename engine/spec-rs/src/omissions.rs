//! `_check_ligature_omissions`: every right-facing selector that names a letter and leaves out a ligature beginning with it (`_ligature_omissions`) is held to the ledger, `engine/ligature-omissions.yaml` for the checkout's own store; an omission the ledger does not list is refused at the selector with the line that would list it, and a ledger entry that matches no omission is refused at the entry.

use std::collections::BTreeSet;
use std::fmt::Write as _;

use crate::load::{FileContext, Issues, SpecLoadError};
use crate::model::Rune;
use crate::ordered::OrderedMap;
use crate::pyvalue::{Dict, Value, float_repr, py_eq};
use crate::raw::{as_tuple, get, items, list};
use regex::Regex;

const OMISSION_KEYS: [&str; 5] = ["rune", "record", "selector", "lead", "ligature"];
/// The rune, key path and lead letter one refused selector is reported under.
type SelectorKey = (String, String, String);

#[derive(Clone)]
struct Omission {
    rune: String,
    record: Value,
    selector: String,
    lead: String,
    ligature: String,
    path: String,
    dropped: bool,
}

impl Omission {
    fn key(&self) -> String {
        omission_key(&[
            Value::str(self.rune.clone()),
            self.record.clone(),
            Value::str(self.selector.clone()),
            Value::str(self.lead.clone()),
            Value::str(self.ligature.clone()),
        ])
    }

    fn entry(&self) -> Value {
        let mut entry = Dict::new();
        entry.insert(Value::str("rune"), Value::str(self.rune.clone()));
        entry.insert(Value::str("record"), self.record.clone());
        entry.insert(Value::str("selector"), Value::str(self.selector.clone()));
        entry.insert(Value::str("lead"), Value::str(self.lead.clone()));
        entry.insert(Value::str("ligature"), Value::str(self.ligature.clone()));
        Value::Dict(entry)
    }

    fn line(&self) -> String {
        format!("- {}", flow(&self.entry()))
    }
}

/// `json.dumps(value)` with the default separators, for a value `json` can write; `sort_keys` and `default=str` as `_omission_key` passes them.
fn dumps(value: &Value, sort_keys: bool, out: &mut String) {
    match value {
        Value::None => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Int(int) => {
            let _ = write!(out, "{int}");
        }
        Value::Float(float) => out.push_str(&if float.is_nan() {
            "NaN".to_string()
        } else if float.is_infinite() {
            if *float > 0.0 {
                "Infinity"
            } else {
                "-Infinity"
            }
            .to_string()
        } else {
            float_repr(*float)
        }),
        Value::Str(text) => crate::json::write_str(out, text),
        Value::List(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                dumps(item, sort_keys, out);
            }
            out.push(']');
        }
        Value::Dict(dict) => {
            let mut entries: Vec<(String, &Value)> = Vec::new();
            for (key, item) in dict.iter() {
                let key_text = match key {
                    Value::Str(text) => text.clone(),
                    Value::Int(int) => int.to_string(),
                    Value::Float(float) => float_repr(*float),
                    Value::Bool(flag) => (if *flag { "true" } else { "false" }).to_string(),
                    Value::None => "null".to_string(),
                    other => other.repr(),
                };
                entries.push((key_text, item));
            }
            if sort_keys {
                entries.sort_by(|a, b| a.0.cmp(&b.0));
            }
            out.push('{');
            for (index, (key, item)) in entries.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                crate::json::write_str(out, key);
                out.push_str(": ");
                dumps(item, sort_keys, out);
            }
            out.push('}');
        }
    }
}

/// `_omission_key(*parts)`: `json.dumps(parts, sort_keys=True, default=str)`.
fn omission_key(parts: &[Value]) -> String {
    let mut out = String::new();
    dumps(&Value::List(parts.to_vec()), true, &mut out);
    out
}

fn plain_word() -> &'static Regex {
    static PATTERN: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
    PATTERN.get_or_init(|| {
        Regex::new("\\A[A-Za-z][\\w.-]*\\z").expect("the plain-word pattern compiles")
    })
}

/// `_flow(value)`: a ledger value as one line of flow YAML, a string plain wherever YAML reads it back as the same string.
fn flow(value: &Value) -> String {
    match value {
        Value::Dict(dict) => {
            let parts: Vec<String> = dict
                .iter()
                .map(|(key, item)| format!("{}: {}", key.py_str(), flow(item)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
        Value::List(items) => {
            let parts: Vec<String> = items.iter().map(flow).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Str(text)
            if plain_word().is_match(text) && py_eq(&crate::yaml::plain_value(text), value) =>
        {
            text.clone()
        }
        other => {
            let mut out = String::new();
            dumps(other, false, &mut out);
            out
        }
    }
}

/// `_entry_heights(raw)`: every height some stance of a rune can be joined into from its left.
fn entry_heights(raw: &Value) -> BTreeSet<String> {
    let mut heights = BTreeSet::new();
    for (_, stance) in items(get(raw, "stances")) {
        let surface = get(stance, "surface");
        for (height, row) in items(surface.and_then(|surface| get(surface, "entries"))) {
            if get(row, "selectable").is_none_or(Value::truthy) {
                heights.insert(height.to_string());
            }
        }
        for unlock in list(surface.and_then(|surface| get(surface, "unlocks"))) {
            let pairing_entry = get(unlock, "pairing").and_then(|pairing| get(pairing, "entry"));
            for height in [get(unlock, "entry"), pairing_entry].into_iter().flatten() {
                if let Some(height) = height.as_str().filter(|height| *height != "none") {
                    heights.insert(height.to_string());
                }
            }
        }
    }
    heights
}

fn record_keys(record: &Value, into: &mut Dict) {
    if let Some(dict) = record.as_dict() {
        for (key, value) in dict.iter() {
            if !matches!(key.as_str(), Some("when" | "why")) {
                into.insert(key.clone(), value.clone());
            }
        }
    }
}

fn named_heights(values: &[Option<&Value>]) -> Option<BTreeSet<String>> {
    let heights: BTreeSet<String> = values
        .iter()
        .flatten()
        .filter_map(|value| value.as_str())
        .filter(|value| *value != "none")
        .map(str::to_string)
        .collect();
    if heights.is_empty() {
        None
    } else {
        Some(heights)
    }
}

struct Selector {
    record: Value,
    path: String,
    selector: &'static str,
    conditions: Vec<Value>,
    heights: Option<BTreeSet<String>>,
}

/// `_right_facing_selectors(raw)`.
fn right_facing_selectors(raw: &Value) -> Vec<Selector> {
    let mut found = Vec::new();
    let stances = get(raw, "stances");
    let rows = crate::load::stance_rows(raw);
    for (stance_name, stance) in items(stances) {
        let surface = get(stance, "surface");
        for (height, row) in items(surface.and_then(|surface| get(surface, "exits"))) {
            if get(row, "toward").is_some_and(Value::truthy) {
                let mut record = Dict::new();
                record.insert(Value::str("kind"), Value::str("toward"));
                record.insert(Value::str("stance"), Value::str(stance_name));
                record.insert(Value::str("exit"), Value::str(height));
                found.push(Selector {
                    record: Value::Dict(record),
                    path: format!("stances.{stance_name}.surface.exits.{height}.toward"),
                    selector: "toward",
                    conditions: list(get(row, "toward")).to_vec(),
                    heights: Some(BTreeSet::from([height.to_string()])),
                });
            }
        }
        for (index, unlock) in list(surface.and_then(|surface| get(surface, "unlocks")))
            .iter()
            .enumerate()
        {
            let Some(right @ Value::Dict(_)) =
                get(unlock, "when").and_then(|when| get(when, "right"))
            else {
                continue;
            };
            let exit = get(unlock, "exit")
                .filter(|exit| exit.truthy())
                .or_else(|| get(unlock, "pairing").and_then(|pairing| get(pairing, "exit")));
            let mut record = Dict::new();
            record.insert(Value::str("kind"), Value::str("unlock"));
            record.insert(Value::str("stance"), Value::str(stance_name));
            record_keys(unlock, &mut record);
            found.push(Selector {
                record: Value::Dict(record),
                path: format!("stances.{stance_name}.surface.unlocks[{index}].when.right"),
                selector: "when.right",
                conditions: vec![right.clone()],
                heights: named_heights(&[exit]),
            });
        }
    }
    let policy = get(raw, "policy");
    let first = items(stances)
        .next()
        .map(|(name, _)| name.to_string())
        .unwrap_or_default();
    for kind in [
        "refuse", "prefer", "extend", "contract", "pad_left", "resolve",
    ] {
        for (index, item) in list(policy.and_then(|policy| get(policy, kind)))
            .iter()
            .enumerate()
        {
            let Some(right @ Value::Dict(_)) =
                get(item, "when").and_then(|when| get(when, "right"))
            else {
                continue;
            };
            let heights = match kind {
                "prefer" => named_heights(&[
                    get(item, "cell").and_then(|cell| get(cell, "exit")),
                    get(item, "over").and_then(|over| get(over, "exit")),
                ]),
                "resolve" => named_heights(&[get(item, "pick").and_then(|pick| get(pick, "exit"))]),
                "pad_left" => {
                    let stance = crate::raw::text(get(item, "stance"))
                        .filter(|name| !name.is_empty())
                        .map(str::to_string)
                        .unwrap_or_else(|| first.clone());
                    rows.get(&stance)
                        .map(|(_, exits)| exits.clone())
                        .filter(|exits| !exits.is_empty())
                }
                _ => named_heights(&[get(item, "exit")]),
            };
            let mut record = Dict::new();
            record.insert(Value::str("kind"), Value::str(kind));
            record_keys(item, &mut record);
            found.push(Selector {
                record: Value::Dict(record),
                path: format!("policy.{kind}[{index}].when.right"),
                selector: "when.right",
                conditions: vec![right.clone()],
                heights,
            });
        }
    }
    found
}

struct Finder<'a> {
    rune: &'a str,
    groups: &'a OrderedMap<BTreeSet<String>>,
    classes: &'a OrderedMap<BTreeSet<String>>,
    by_lead: &'a OrderedMap<Vec<String>>,
    entries: &'a OrderedMap<BTreeSet<String>>,
    found: &'a mut OrderedMap<Omission>,
}

impl Finder<'_> {
    fn matches(&self, condition: &Value, ligature: &str) -> bool {
        if get(condition, "is").is_some_and(|is| !is.is_none()) {
            return false;
        }
        let families = as_tuple(get(condition, "family"));
        if !families.is_empty() && !families.iter().any(|family| family == ligature) {
            return false;
        }
        for klass in as_tuple(get(condition, "class")) {
            let members = self.groups.get(&klass).or_else(|| self.classes.get(&klass));
            if !members.is_some_and(|members| members.contains(ligature)) {
                return false;
            }
        }
        !list(get(condition, "except")).iter().any(|atom| {
            let plain = atom.as_dict().is_some_and(|dict| {
                dict.keys()
                    .all(|key| matches!(key.as_str(), Some("family" | "class")))
            });
            plain && self.matches(atom, ligature)
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn walk(
        &mut self,
        record: &Value,
        conditions: &[Value],
        paths: &[String],
        selector: &str,
        hop: usize,
        heights: Option<&BTreeSet<String>>,
    ) {
        let joins = |ligature: &str, entries: &OrderedMap<BTreeSet<String>>| -> bool {
            let entry = entries.get(ligature).expect("every ligature has entries");
            match heights {
                Some(heights) if hop == 0 => !entry.is_disjoint(heights),
                _ => !entry.is_empty(),
            }
        };
        for (condition, path) in conditions.iter().zip(paths) {
            for lead in as_tuple(get(condition, "family")) {
                for ligature in self.by_lead.get(&lead).cloned().unwrap_or_default() {
                    if joins(&ligature, self.entries)
                        && !conditions
                            .iter()
                            .any(|other| self.matches(other, &ligature))
                    {
                        self.note(
                            record,
                            &lead,
                            &ligature,
                            format!("{path}.family"),
                            format!("{selector}.family"),
                            false,
                        );
                    }
                }
            }
        }
        for (condition, path) in conditions.iter().zip(paths) {
            for (index, atom) in list(get(condition, "except")).iter().enumerate() {
                let atom_path = format!("{path}.except[{index}]");
                for lead in as_tuple(get(atom, "family")) {
                    for ligature in self.by_lead.get(&lead).cloned().unwrap_or_default() {
                        if joins(&ligature, self.entries) && self.matches(condition, &ligature) {
                            self.note(
                                record,
                                &lead,
                                &ligature,
                                format!("{atom_path}.family"),
                                format!("{selector}.except"),
                                true,
                            );
                        }
                    }
                }
                if let Some(then @ Value::Dict(_)) = get(atom, "then") {
                    self.walk(
                        record,
                        std::slice::from_ref(then),
                        &[format!("{atom_path}.then")],
                        &format!("{selector}.except.then"),
                        hop + 1,
                        None,
                    );
                }
            }
            if let Some(then @ Value::Dict(_)) = get(condition, "then") {
                self.walk(
                    record,
                    std::slice::from_ref(then),
                    &[format!("{path}.then")],
                    &format!("{selector}.then"),
                    hop + 1,
                    None,
                );
            }
        }
    }

    fn note(
        &mut self,
        record: &Value,
        lead: &str,
        ligature: &str,
        path: String,
        selector: String,
        dropped: bool,
    ) {
        let omission = Omission {
            rune: self.rune.to_string(),
            record: record.clone(),
            selector,
            lead: lead.to_string(),
            ligature: ligature.to_string(),
            path,
            dropped,
        };
        self.found.setdefault(omission.key(), omission);
    }
}

/// `_ligature_omissions(rune_raws, classes, runes)`.
fn ligature_omissions(
    contexts: &OrderedMap<&FileContext>,
    classes: &OrderedMap<BTreeSet<String>>,
    runes: &OrderedMap<Rune>,
) -> Vec<Omission> {
    let mut names: Vec<&str> = contexts.keys().collect();
    names.sort();
    let mut by_lead: OrderedMap<Vec<String>> = OrderedMap::new();
    for name in names {
        let sequence = as_tuple(get(&contexts.get(name).expect("listed").data, "sequence"));
        if let Some(lead) = sequence.first() {
            match by_lead.get_mut(lead) {
                Some(ligatures) => ligatures.push(name.to_string()),
                None => by_lead.insert(lead.clone(), vec![name.to_string()]),
            }
        }
    }
    if by_lead.is_empty() {
        return Vec::new();
    }
    let mut entries: OrderedMap<BTreeSet<String>> = OrderedMap::new();
    for ligatures in by_lead.values() {
        for ligature in ligatures {
            entries.insert(
                ligature.clone(),
                entry_heights(&contexts.get(ligature).expect("listed").data),
            );
        }
    }
    let mut found: OrderedMap<Omission> = OrderedMap::new();
    for (rune_name, context) in contexts.iter() {
        let groups = &runes
            .get(rune_name)
            .expect("every rune is built")
            .policy
            .groups;
        let mut finder = Finder {
            rune: rune_name,
            groups,
            classes,
            by_lead: &by_lead,
            entries: &entries,
            found: &mut found,
        };
        for selector in right_facing_selectors(&context.data) {
            let paths: Vec<String> = if selector.selector == "toward" {
                (0..selector.conditions.len())
                    .map(|index| format!("{}[{index}]", selector.path))
                    .collect()
            } else {
                vec![selector.path.clone()]
            };
            finder.walk(
                &selector.record,
                &selector.conditions,
                &paths,
                selector.selector,
                0,
                selector.heights.as_ref(),
            );
        }
    }
    found.values().cloned().collect()
}

fn word_list(names: &[String], conjunction: &str) -> String {
    match names.split_last() {
        Some((last, rest)) if !rest.is_empty() => {
            format!("{} {conjunction} {last}", rest.join(", "))
        }
        _ => names.first().cloned().unwrap_or_default(),
    }
}

/// `_omission_message(omissions, ledger)`.
fn omission_message(omissions: &[&Omission], ledger: &str) -> String {
    let first = omissions[0];
    let lead = &first.lead;
    let names: Vec<String> = omissions
        .iter()
        .map(|omission| omission.ligature.clone())
        .collect();
    let one = names.len() == 1;
    let them = if one { "it" } else { "them" };
    let noun = if one {
        "the ligature that begins"
    } else {
        "the ligatures that begin"
    };
    let usual = format!(
        "as it usually does for a ligature that enters with {lead}'s own stroke at that height"
    );
    let lines: Vec<String> = omissions.iter().map(|omission| omission.line()).collect();
    let lines = lines.join("\n");
    let paste = format!(
        "add {} to {ledger}:\n{lines}",
        if one { "this line" } else { "these lines" }
    );
    if first.dropped {
        return format!(
            "this except: drops {lead} but not {}, {noun} with it, so the record still applies to {them}: an except: entry drops only the families it names, and the condition it narrows still matches {them}. If the exclusion belongs on {them} too, {usual}, add an entry for {} right after the one naming {lead}. If keeping {them} is the author's decision, {paste}",
            word_list(&names, "or"),
            if one { "it" } else { "each" }
        );
    }
    format!(
        "this right-facing selector names {lead} but leaves out {}, {noun} with it: a toward:, when.right or then: matches only the families it names, so the record does not reach {them}. If the change belongs on {them} too, {usual}, add {them} to this list right after {lead}. If leaving {them} out is the author's decision, {paste}",
        word_list(&names, "and")
    )
}

/// `_ledger_entries(ledger)`: the ledger's entries by key, each with its index.
fn ledger_entries(ledger: &FileContext) -> OrderedMap<(usize, Value)> {
    let mut listed = OrderedMap::new();
    let entries = match &ledger.data {
        Value::None => return listed,
        Value::List(entries) => entries,
        _ => {
            ledger.error("", "the ligature-omission ledger is a YAML list of entries");
            return listed;
        }
    };
    for (index, entry) in entries.iter().enumerate() {
        let shaped = entry.as_dict().is_some_and(|dict| {
            let keys: Vec<&Value> = dict.keys().collect();
            keys.len() == OMISSION_KEYS.len() && OMISSION_KEYS.iter().all(|key| dict.contains(key))
        });
        if !shaped {
            ledger.error(
                &format!("[{index}]"),
                "an entry is a mapping of exactly rune, record, selector, lead, ligature, as the loader prints it: - {rune: qsShe, record: {kind: contract, exit: baseline, by: 1}, selector: when.right.family, lead: qsDay, ligature: qsDay_qsEat}",
            );
            continue;
        }
        let parts: Vec<Value> = OMISSION_KEYS
            .iter()
            .map(|key| get(entry, key).cloned().unwrap_or(Value::None))
            .collect();
        let key = omission_key(&parts);
        if let Some((earlier, _)) = listed.get(&key) {
            ledger.error(
                &format!("[{index}]"),
                format!("this entry repeats [{earlier}]; delete it"),
            );
            continue;
        }
        listed.insert(key, (index, entry.clone()));
    }
    listed
}

/// `_check_ligature_omissions(contexts, classes, runes, ledger_path, issues)`. A ledger the YAML reader refuses is the reader's one issue, and no omission is checked against it.
pub fn check_ligature_omissions(
    contexts: &OrderedMap<&FileContext>,
    classes: &OrderedMap<BTreeSet<String>>,
    runes: &OrderedMap<Rune>,
    ledger_path: &str,
    root: Option<&str>,
    issues: &Issues,
) -> Result<(), SpecLoadError> {
    let ledger = if std::path::Path::new(ledger_path).is_file() {
        Some(FileContext::open(ledger_path, root, issues)?)
    } else {
        None
    };
    if ledger.as_ref().is_some_and(|ledger| ledger.unreadable) {
        return Ok(());
    }
    let listed = ledger.as_ref().map(ledger_entries).unwrap_or_default();
    let omissions = ligature_omissions(contexts, classes, runes);
    let mut grouped: Vec<(SelectorKey, Vec<&Omission>)> = Vec::new();
    for omission in &omissions {
        if listed.contains_key(&omission.key()) {
            continue;
        }
        let group = (
            omission.rune.clone(),
            omission.path.clone(),
            omission.lead.clone(),
        );
        match grouped.iter_mut().find(|(known, _)| *known == group) {
            Some(entry) => entry.1.push(omission),
            None => grouped.push((group, vec![omission])),
        }
    }
    let label = ledger
        .as_ref()
        .map_or_else(|| ledger_path.to_string(), |ledger| ledger.file.clone());
    for ((rune, path, _), group) in &grouped {
        let message = omission_message(group, &label);
        contexts
            .get(rune)
            .expect("every rune has a context")
            .error(path, message);
    }
    let found: BTreeSet<String> = omissions.iter().map(Omission::key).collect();
    if let Some(ledger) = &ledger {
        for (key, (index, entry)) in listed.iter() {
            if found.contains(key) {
                continue;
            }
            let field = |name: &str| get(entry, name).map(Value::py_str).unwrap_or_default();
            let record = flow(get(entry, "record").unwrap_or(&Value::None));
            ledger.error(
                &format!("[{index}]"),
                format!(
                    "this entry matches no omission: no {record} record of {} names {} at {} and leaves out {}. The ligature was added there, the letter dropped, the record changed, or the ligature can no longer join in that place; delete this entry. A changed record that still leaves the ligature out is reported again with its new line.",
                    field("rune"),
                    field("lead"),
                    field("selector"),
                    field("ligature")
                ),
            );
        }
    }
    Ok(())
}
