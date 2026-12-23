//! The lints: the design rules a rune file is held to beyond its schema.
//!
//! The shallow lints run on any document whose keys are strings, beside the schema errors: stance and motion naming, the reserved `sole` name, ductus parity, no `right.then` on refusals, no prefer without a `stance:` or a `cell:` or with an `over:` and no `cell:`, the right-side `then:` chain depth caps, and `kern:` as the file's last key. They read shapes the schema has not vouched for, so each skips a value of a shape it does not expect, where the schema's own issue says what is wrong with it. The deep lints run on a schema-clean document: registry and reference checks, families in code-point order, one extend or contract record per shape, a `why:` beside every `word:` condition, pairings and cell bindings against the declared rows, cosmetic records, height classes and row widths, and the constructs that can do nothing: a record written twice, a `by:` its record ignores, an `ok:` range that leaves out its own `by:`, a boundary beside a letter, a `then:` past a boundary, and a `joined_x:` without its `joined:`.

use std::collections::BTreeSet;

use crate::load::{FileContext, RECORD_KINDS, Registry, Warnings, stance_rows};
use crate::ordered::OrderedMap;
use regex::Regex;

use crate::pyvalue::{Value, hex4, py_eq, str_list_repr, str_repr, strip};
use crate::raw::{as_tuple, get, has, items, join, list, text};

pub const FORBIDDEN_ID_PATTERN: &str = "(before|after|noentry|noexit|nonjoining|ss[0-9])";
pub const SOLE_NAME: &str = "sole";
/// The most `then:` hops past the immediate right neighbor a prefer or a resolve may take, hops inside `except:` entries among them: `model.RIGHT_WINDOW_SLOTS` less one.
pub const RIGHT_CHAIN_CAP: usize = 3;
/// How many letters past the right neighbor an unlock, an extend, a contract or a `pad_left` may read. The kernel decides each of them from the two letters that follow (`Slots::pair` in `engine/kernel-rs/src/engine.rs`), so past those an extend or a contract would never apply and an unlock would grant whatever the letter is.
pub const SHORT_CHAIN_CAP: usize = 1;
/// The most blank columns a `pad_left` record may put before its stance's drawing; a wider pad is refused, so a mistyped `by:` cannot make the loader build an enormous drawing.
pub const MAX_PAD_LEFT: i64 = 4096;
const NO_CODEPOINT: i128 = 0x110000;
/// Each height class's row count and `y_offset`, in `HEIGHT_CLASSES` order.
pub const HEIGHT_CLASSES: [(&str, usize, i64); 3] =
    [("short", 6, 0), ("tall", 9, 0), ("deep", 9, -3)];

const NAMING_RULE: &str = "stance IDs and motion names describe pen motions, never neighbors, boundaries, or features, except that a single-stance rune names its only stance and only motion 'sole' (a reserved name; the pen-motion label lives in the ductus prose)";
const WORD_RULE: &str = "a join is decided by the two letters that bound it, never by where a letter sits in its word: name the neighbors in left: and right: instead. A word: condition stands only where The Manual mandates word-position treatment, and then the record carries the user's why: citing it";
const WINDOW_RULE: &str = "refuse and require records must be decidable one position to the left of the rune they constrain, so right.then is forbidden on them";
const ENTRY_UNLOCK_RULE: &str = "an entry unlock must be decidable one position to the left of the rune it opens, because the letter before offers the join and sees only one letter past this rune, so right.then is forbidden on it: name only the next letter here, and have the letter before stand down with a prefer, which may read further";
const BOUNDARY_THEN_RULE: &str = "a then: beside is: can never see a letter, because past a boundary every further hop reads as the end of the text, whatever letters follow: drop the then:, or the is:";
const OVER_RULE: &str = "a prefer's over: names the candidates its cell: outranks, so over: takes effect only beside a cell: and needs one";
const PREFER_RULE: &str = "a prefer favors a stance: or a cell:, and this one names neither, so it would favor nothing: say which it favors, or delete it";
const KERN_LAST_RULE: &str = "kern: is the last key of a rune file, so the kern editor can rewrite the block from its first line to the end of the file without touching anything before it";

fn chain_rule() -> String {
    format!(
        "a right-side then: chain may reach at most three letters past the immediate right neighbor — the depth-{} window edge, counting hops carried by except: entries",
        RIGHT_CHAIN_CAP + 1
    )
}

/// The rule for the records [`SHORT_CHAIN_CAP`] holds, of which `owner` is one, with what ending each too long chain at the cap does. The kernel reads the letter past the second as unknown, and it applies an unlock on an unknown answer and leaves the others out. So a chain of an unlock's own condition reads as met and one of the others' as unmet, and each `except:` around a chain turns that over.
fn short_chain_rule(owner: &str, right: &Value) -> String {
    let mut depths = BTreeSet::new();
    overlong_depths(right, 0, 0, &mut depths);
    let effects: Vec<String> = depths
        .into_iter()
        .map(|depth| {
            let what = match depth {
                0 => "the record".to_string(),
                _ => format!("the exception{}", " to the exception".repeat(depth - 1)),
            };
            if (owner == "an unlock") == (depth % 2 == 0) {
                format!("{what} already applies whatever letter comes next, so ending its chain there changes nothing")
            } else {
                format!("as written {what} never applies, and with its chain ended there it applies whatever letter comes next")
            }
        })
        .collect();
    format!(
        "{owner} is decided by the two letters that follow, so its right-side then: chain may reach only one letter past the immediate right neighbor, counting hops carried by except: entries: end the chain there; {}",
        effects.join("; ")
    )
}

/// The message for a pairing unlock with a right-side `then:` on a stance that takes `entry` only through a further unlock or join.
fn pairing_unlock_rule(entry: &str) -> String {
    format!(
        "this pairing unlock is the stance's only way to take {entry} without a further unlock or join, so it must be decidable one position to the left, and right.then is forbidden on it: allow {entry} with exit: none, or name only the next letter here"
    )
}

/// Whether a stance's `pairings:` and `require:` let it take a join at `entry` and leave its exit unjoined, with no unlock.
fn entry_stands_alone(surface: &Value, entry: &str) -> bool {
    let lists_it = |pairs: Option<&Value>| {
        list(pairs).iter().any(|pair| {
            get(pair, "entry").and_then(Value::as_str) == Some(entry)
                && get(pair, "exit").and_then(Value::as_str) == Some("none")
        })
    };
    let pairings = get(surface, "pairings");
    let only = pairings.and_then(|pairings| get(pairings, "only"));
    !lists_it(pairings.and_then(|pairings| get(pairings, "never")))
        && (only.is_none() || lists_it(only))
        && !list(get(surface, "require"))
            .iter()
            .any(|side| side.as_str() == Some("exit"))
}

/// How many `except:` entries stand around each chain that reads past [`SHORT_CHAIN_CAP`]. `raw` is `hops` past the record's right neighbor and `depth` entries deep.
fn overlong_depths(raw: &Value, hops: usize, depth: usize, out: &mut BTreeSet<usize>) {
    if hops > SHORT_CHAIN_CAP {
        out.insert(depth);
    }
    if let Some(then) = get(raw, "then") {
        overlong_depths(then, hops + 1, depth, out);
    }
    for atom in list(get(raw, "except")) {
        overlong_depths(atom, hops, depth + 1, out);
    }
}

/// The message that steers a cosmetic set out of a condition or an unlock toward a `cosmetic:` record.
pub fn cosmetic_steer_message(feature: &str) -> String {
    format!(
        "feature {} is a cosmetic set (`overlay: cosmetic`), which redraws unjoined shapes after joining has settled and never steers a join, so no `when:` condition or unlock may name it",
        str_repr(feature)
    )
}

fn forbidden() -> &'static Regex {
    static PATTERN: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
    PATTERN.get_or_init(|| {
        Regex::new(FORBIDDEN_ID_PATTERN).expect("the forbidden-ID pattern compiles")
    })
}

/// The height class a drawing's row count and `y_offset` name.
pub fn height_class(rows: usize, y_offset: &Value) -> Option<&'static str> {
    HEIGHT_CLASSES
        .iter()
        .find(|(_, class_rows, class_offset)| {
            *class_rows == rows && py_eq(y_offset, &Value::int(*class_offset))
        })
        .map(|(name, _, _)| *name)
}

/// Each condition and its `except:` and `then:` conditions, with their key paths.
pub fn walk_conditions<'a>(raw: &'a Value, path: &str, out: &mut Vec<(String, &'a Value)>) {
    if !matches!(raw, Value::Dict(_)) {
        return;
    }
    out.push((path.to_string(), raw));
    for (index, atom) in list(get(raw, "except")).iter().enumerate() {
        walk_conditions(atom, &format!("{path}.except[{index}]"), out);
    }
    if let Some(then) = get(raw, "then").filter(|then| matches!(then, Value::Dict(_))) {
        walk_conditions(then, &format!("{path}.then"), out);
    }
}

/// How many slots past its own a right condition's `then:` chains read, hops inside `except:` entries counted from their parent's slot.
fn right_chain_reach(raw: &Value) -> usize {
    let mut reach = 0;
    if let Some(then) = get(raw, "then").filter(|then| matches!(then, Value::Dict(_))) {
        reach = reach.max(1 + right_chain_reach(then));
    }
    for atom in list(get(raw, "except")) {
        if matches!(atom, Value::Dict(_)) {
            reach = reach.max(right_chain_reach(atom));
        }
    }
    reach
}

/// `node` with every `family:` in it a list, sorted, each family once.
fn one_spelling(node: &Value) -> Value {
    match node {
        Value::Dict(dict) => Value::Dict(
            dict.iter()
                .map(|(key, value)| {
                    let value = if key.as_str() == Some("family") {
                        let families: BTreeSet<String> =
                            as_tuple(Some(value)).into_iter().collect();
                        Value::List(families.into_iter().map(Value::Str).collect())
                    } else {
                        one_spelling(value)
                    };
                    (key.clone(), value)
                })
                .collect(),
        ),
        Value::List(items) => Value::List(items.iter().map(one_spelling).collect()),
        other => other.clone(),
    }
}

/// `record` without a `mode:` or an `ok:` that writes out what the record means with none.
fn without_defaults(record: &Value) -> Value {
    let mut record = record.clone();
    let by = get(&record, "by").cloned();
    if let Some(dict) = record.as_dict_mut() {
        if text(dict.get("mode")) == Some("yields-to-joins") {
            dict.remove("mode");
        }
        if let (Some(by), [low, high]) = (by, list(dict.get("ok")))
            && py_eq(low, &by)
            && py_eq(high, &by)
        {
            dict.remove("ok");
        }
    }
    record
}

/// The key path and families of each `family:` outside an `except:`.
fn family_slots(
    node: &Value,
    path: &mut Vec<String>,
    out: &mut Vec<(Vec<String>, BTreeSet<String>)>,
) {
    match node {
        Value::Dict(dict) => {
            for (key, value) in dict.iter() {
                let key_text = key.py_str();
                if key_text == "family" && matches!(key, Value::Str(_)) {
                    let mut slot = path.clone();
                    slot.push(key_text);
                    let families: BTreeSet<String> = as_tuple(Some(value)).into_iter().collect();
                    match out.iter_mut().find(|(existing, _)| *existing == slot) {
                        Some(entry) => entry.1 = families,
                        None => out.push((slot, families)),
                    }
                } else if !(key_text == "except" && matches!(key, Value::Str(_))) {
                    path.push(key_text);
                    family_slots(value, path, out);
                    path.pop();
                }
            }
        }
        Value::List(items) => {
            for (index, item) in items.iter().enumerate() {
                path.push(index.to_string());
                family_slots(item, path, out);
                path.pop();
            }
        }
        _ => {}
    }
}

/// The record with every `family:` outside an `except:` blanked and each one inside in [`one_spelling`].
fn without_families(node: &Value) -> Value {
    match node {
        Value::Dict(dict) => Value::Dict(
            dict.iter()
                .map(|(key, value)| {
                    let blanked = match key.as_str() {
                        Some("family") => Value::None,
                        Some("except") => one_spelling(value),
                        _ => without_families(value),
                    };
                    (key.clone(), blanked)
                })
                .collect(),
        ),
        Value::List(items) => Value::List(items.iter().map(without_families).collect()),
        other => other.clone(),
    }
}

pub struct Linter<'a> {
    context: &'a FileContext,
    raw: &'a Value,
    registry: &'a Registry<'a>,
    group_names: Vec<String>,
    stance_rows: OrderedMap<(BTreeSet<String>, BTreeSet<String>)>,
    warnings: &'a Warnings,
}

impl<'a> Linter<'a> {
    pub fn new(
        context: &'a FileContext,
        registry: &'a Registry<'a>,
        warnings: &'a Warnings,
    ) -> Self {
        let raw = &context.data;
        let group_names =
            crate::raw::names(get(raw, "policy").and_then(|policy| get(policy, "groups")));
        Linter {
            context,
            raw,
            registry,
            group_names,
            stance_rows: OrderedMap::new(),
            warnings,
        }
    }

    fn error(&self, path: &str, message: impl Into<String>) {
        self.context.error(path, message);
    }

    /// The lints safe on any document shape, which run beside schema errors.
    pub fn run_shallow(&self) {
        self.lint_identifiers();
        self.lint_single_stance_name();
        self.lint_single_motion_name();
        self.lint_ductus_parity();
        self.lint_refuse_window_rule();
        self.lint_prefer_names_what_it_favors();
        self.lint_right_chain_depth();
        self.lint_kern_is_last();
    }

    /// The lints that need a schema-clean document.
    pub fn run_deep(mut self) {
        self.stance_rows = stance_rows(self.raw);
        self.lint_registry_consistency();
        self.lint_stances();
        self.lint_policy();
        self.lint_cosmetic();
        self.lint_family_order(self.raw, "");
        self.lint_height_class();
        self.lint_row_widths();
        self.lint_repeated_records();
    }

    /// `self._stances()`: the stances whose values are mappings.
    fn stances(&self) -> Vec<(&'a str, &'a Value)> {
        items(get(self.raw, "stances"))
            .filter(|(_, value)| matches!(value, Value::Dict(_)))
            .collect()
    }

    fn lint_identifiers(&self) {
        for (stance_name, stance_raw) in self.stances() {
            if forbidden().is_match(stance_name) {
                self.error(
                    &format!("stances.{stance_name}"),
                    format!("stance ID {} matches the forbidden pattern {FORBIDDEN_ID_PATTERN}; {NAMING_RULE}", str_repr(stance_name)),
                );
            }
            if let Some(motion) = text(get(stance_raw, "motion"))
                && forbidden().is_match(motion)
            {
                self.error(
                    &format!("stances.{stance_name}.motion"),
                    format!("motion name {} matches the forbidden pattern {FORBIDDEN_ID_PATTERN}; {NAMING_RULE}", str_repr(motion)),
                );
            }
        }
        if let Some(Value::Dict(ductus)) = get(self.raw, "ductus") {
            for motion_name in ductus.keys() {
                let name = motion_name.py_str();
                if forbidden().is_match(&name) {
                    self.error(
                        &format!("ductus.{name}"),
                        format!("motion name {} matches the forbidden pattern {FORBIDDEN_ID_PATTERN}; {NAMING_RULE}", motion_name.repr()),
                    );
                }
            }
        }
    }

    fn lint_single_stance_name(&self) {
        let keys: Vec<&str> = self.stances().iter().map(|(name, _)| *name).collect();
        if keys.len() == 1 && keys[0] != SOLE_NAME {
            self.error(
                &format!("stances.{}", keys[0]),
                format!(
                    "single-stance rune must name its only stance 'sole' (the reserved name for one-stance runes; the pen-motion label lives in the ductus prose), not {}",
                    str_repr(keys[0])
                ),
            );
        } else if keys.len() > 1 && keys.contains(&SOLE_NAME) {
            self.error(
                "stances.sole",
                "'sole' is reserved for the only stance of a single-stance rune; a rune with multiple stances may not use it",
            );
        }
    }

    fn lint_single_motion_name(&self) {
        let keys: Vec<String> = match get(self.raw, "ductus") {
            Some(Value::Dict(ductus)) => ductus.keys().map(Value::py_str).collect(),
            _ => Vec::new(),
        };
        if keys.len() == 1 && keys[0] != SOLE_NAME {
            self.error(
                &format!("ductus.{}", keys[0]),
                format!(
                    "single-motion ductus must name its only motion 'sole' (the reserved name for one-motion runes; the pen-motion label lives in the ductus prose), not {}",
                    str_repr(&keys[0])
                ),
            );
        } else if keys.len() > 1 && keys.iter().any(|key| key == SOLE_NAME) {
            self.error(
                "ductus.sole",
                "'sole' is reserved for the only motion of a single-motion ductus; a rune with multiple motions may not use it",
            );
        }
    }

    fn lint_ductus_parity(&self) {
        let ductus = match get(self.raw, "ductus") {
            Some(Value::Dict(ductus)) => Some(ductus),
            _ => None,
        };
        let mut used: Vec<Value> = Vec::new();
        for (stance_name, stance_raw) in self.stances() {
            let motion = get(stance_raw, "motion").cloned().unwrap_or(Value::None);
            if !used.iter().any(|seen| py_eq(seen, &motion)) {
                used.push(motion.clone());
            }
            if !ductus.is_some_and(|ductus| ductus.contains_value(&motion)) {
                self.error(
                    &format!("stances.{stance_name}.motion"),
                    format!(
                        "stance {} names motion {}, which is not in the ductus",
                        str_repr(stance_name),
                        motion.repr()
                    ),
                );
            }
        }
        let mut unused: Vec<String> = ductus
            .into_iter()
            .flat_map(|ductus| ductus.keys())
            .filter(|key| !used.iter().any(|seen| py_eq(seen, key)))
            .map(Value::py_str)
            .collect();
        unused.sort();
        for motion in unused {
            self.error(
                &format!("ductus.{motion}"),
                format!(
                    "motion {} is realized in the ductus but no stance names it (ductus parity): name it in the motion: of the stance that draws it, or delete it from the ductus",
                    str_repr(&motion)
                ),
            );
        }
    }

    fn policy(&self) -> Option<&'a Value> {
        get(self.raw, "policy").filter(|policy| matches!(policy, Value::Dict(_)))
    }

    fn lint_refuse_window_rule(&self) {
        let refuse = self.policy().and_then(|policy| get(policy, "refuse"));
        for (index, record) in refuse
            .and_then(Value::as_list)
            .unwrap_or(&[])
            .iter()
            .enumerate()
        {
            let right = get(record, "when").and_then(|when| get(when, "right"));
            if right.is_some_and(|right| matches!(right, Value::Dict(_)) && has(right, "then")) {
                self.error(
                    &format!("policy.refuse[{index}].when.right.then"),
                    WINDOW_RULE,
                );
            }
        }
    }

    fn lint_prefer_names_what_it_favors(&self) {
        let prefer = self.policy().and_then(|policy| get(policy, "prefer"));
        for (index, record) in prefer
            .and_then(Value::as_list)
            .unwrap_or(&[])
            .iter()
            .enumerate()
        {
            if has(record, "over") && !has(record, "cell") {
                self.error(&format!("policy.prefer[{index}].over"), OVER_RULE);
            } else if matches!(record, Value::Dict(_))
                && !has(record, "stance")
                && !has(record, "cell")
            {
                self.error(&format!("policy.prefer[{index}]"), PREFER_RULE);
            }
        }
    }

    fn lint_right_chain_depth(&self) {
        for (kind, owner) in [
            ("prefer", None),
            ("resolve", None),
            ("extend", Some("an extend")),
            ("contract", Some("a contract")),
            ("pad_left", Some("a pad_left")),
        ] {
            let cap = owner.map_or(RIGHT_CHAIN_CAP, |_| SHORT_CHAIN_CAP);
            let records = self.policy().and_then(|policy| get(policy, kind));
            for (index, record) in records
                .and_then(Value::as_list)
                .unwrap_or(&[])
                .iter()
                .enumerate()
            {
                let right = get(record, "when").and_then(|when| get(when, "right"));
                if let Some(right @ Value::Dict(_)) = right
                    && right_chain_reach(right) > cap
                {
                    self.error(
                        &format!("policy.{kind}[{index}].when.right"),
                        owner.map_or_else(chain_rule, |owner| short_chain_rule(owner, right)),
                    );
                }
            }
        }
        for (stance_name, stance_raw) in self.stances() {
            let Some(surface) = get(stance_raw, "surface") else {
                continue;
            };
            for (index, unlock) in list(get(surface, "unlocks")).iter().enumerate() {
                let Some(right @ Value::Dict(_)) =
                    get(unlock, "when").and_then(|when| get(when, "right"))
                else {
                    continue;
                };
                let reach = right_chain_reach(right);
                if reach == 0 {
                    continue;
                }
                // The letter before offers its join after asking whether this rune accepts it, and that check reads one letter past this rune. An unlock whose `when:` reads two is granted there and may be refused once this rune settles, so a stance that needs the unlock to accept the join must not read the second.
                let needed_entry = get(unlock, "pairing")
                    .and_then(|pairing| get(pairing, "entry"))
                    .and_then(Value::as_str)
                    .filter(|entry| *entry != "none" && !entry_stands_alone(surface, entry));
                let message = if has(unlock, "entry") {
                    ENTRY_UNLOCK_RULE.to_string()
                } else if let Some(entry) = needed_entry {
                    pairing_unlock_rule(entry)
                } else if reach > SHORT_CHAIN_CAP {
                    short_chain_rule("an unlock", right)
                } else {
                    continue;
                };
                self.error(
                    &format!("stances.{stance_name}.surface.unlocks[{index}].when.right"),
                    message,
                );
            }
        }
    }

    fn lint_kern_is_last(&self) {
        let Some(Value::Dict(dict)) = Some(self.raw) else {
            return;
        };
        let keys: Vec<&Value> = dict.keys().collect();
        if dict.contains("kern") && keys.last().and_then(|key| key.as_str()) != Some("kern") {
            self.error("kern", KERN_LAST_RULE);
        }
    }

    fn lint_registry_consistency(&self) {
        let rune_name = get(self.raw, "rune").cloned().unwrap_or(Value::None);
        let stem = self.context.stem();
        if rune_name.as_str() != Some(stem.as_str()) {
            self.error(
                "rune",
                format!(
                    "rune {} does not match its file name {}",
                    rune_name.repr(),
                    str_repr(&stem)
                ),
            );
        }
        let info = rune_name
            .as_str()
            .and_then(|name| get(self.registry.families, name));
        let Some(info) = info else {
            self.error(
                "rune",
                format!(
                    "rune {} is not in the registry's families table",
                    rune_name.repr()
                ),
            );
            return;
        };
        let name = rune_name.py_str();
        if let Some(Value::Int(codepoint)) = get(self.raw, "codepoint") {
            let registered = get(info, "codepoint");
            if !registered.is_some_and(|registered| py_eq(registered, &Value::Int(*codepoint))) {
                let shown = match registered {
                    Some(Value::Int(int)) => hex4(*int),
                    Some(Value::None) | None => hex4(0),
                    Some(other) => other.repr(),
                };
                self.error(
                    "codepoint",
                    format!(
                        "codepoint 0x{} disagrees with the registry's 0x{shown} for {name}",
                        hex4(*codepoint)
                    ),
                );
            }
        }
        if let Some(sequence) = get(self.raw, "sequence") {
            let registered = get(info, "sequence");
            let registered_items: Vec<Value> = registered
                .filter(|value| value.truthy())
                .and_then(Value::as_list)
                .map(<[Value]>::to_vec)
                .unwrap_or_default();
            if !py_eq(
                &Value::List(registered_items),
                &Value::List(list(Some(sequence)).to_vec()),
            ) {
                self.error(
                    "sequence",
                    format!(
                        "sequence {} disagrees with the registry's {}",
                        sequence.repr(),
                        registered.map_or("None".to_string(), Value::repr)
                    ),
                );
            }
        }
        let sequence = list(get(self.raw, "sequence"));
        if sequence.len() > 2 {
            self.error(
                "sequence",
                format!(
                    "a ligature of {} letters: the tables do not support one of more than two yet",
                    sequence.len()
                ),
            );
        }
        for (position, member) in sequence.iter().enumerate() {
            self.check_family(member, &format!("sequence[{position}]"));
        }
    }

    fn check_family(&self, name: &Value, path: &str) {
        if !name
            .as_str()
            .is_some_and(|name| self.registry.has_family(name))
        {
            self.error(
                path,
                format!(
                    "unknown family {}; every family reference must resolve against the registry",
                    name.repr()
                ),
            );
        }
    }

    fn check_class(&self, name: &str, path: &str) {
        let local = self.group_names.iter().any(|group| group == name);
        if !self.registry.has_class(name) && !local {
            self.error(
                path,
                format!("unknown class {}; not a registry predicate class and not a rune-local group of this rune", str_repr(name)),
            );
        }
    }

    fn check_condition_atom(&self, condition: &Value, path: &str) {
        for family in as_tuple(get(condition, "family")) {
            self.check_family(&Value::Str(family), &format!("{path}.family"));
        }
        for klass in as_tuple(get(condition, "class")) {
            self.check_class(&klass, &format!("{path}.class"));
        }
        if let Some(boundary) = text(get(condition, "is")) {
            for key in ["family", "class", "stance", "bitmap", "joined_at", "stroke"] {
                if has(condition, key) {
                    self.error(
                        &format!("{path}.{key}"),
                        format!(
                            "is: {boundary} matches a boundary and {key}: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two"
                        ),
                    );
                }
            }
            if has(condition, "then") {
                self.error(&format!("{path}.then"), BOUNDARY_THEN_RULE);
            }
        }
        if has(condition, "trait") {
            self.error(
                &format!("{path}.trait"),
                "trait qualifiers in conditions are not representable in the frozen model contract (Condition has no trait axis); use a predicate class or a rune-local group",
            );
        }
    }

    fn check_condition_refs(&self, raw: &Value, path: &str) {
        let mut conditions = Vec::new();
        walk_conditions(raw, path, &mut conditions);
        for (condition_path, condition) in conditions {
            self.check_condition_atom(condition, &condition_path);
        }
    }

    fn check_condition_refs_list(&self, scope: Option<&Value>, path: &str) {
        for (index, condition) in list(scope).iter().enumerate() {
            self.check_condition_refs(condition, &format!("{path}[{index}]"));
        }
    }

    fn check_when_refs(&self, raw: Option<&Value>, path: &str) {
        let Some(raw) = raw.filter(|raw| raw.truthy()) else {
            return;
        };
        for side in ["left", "right"] {
            if let Some(condition @ Value::Dict(_)) = get(raw, side) {
                self.check_condition_refs(condition, &format!("{path}.{side}"));
            }
        }
        let feature = get(raw, "feature").filter(|feature| !feature.is_none());
        if let Some(feature) = feature {
            let tag = feature.as_str().unwrap_or_default();
            if !self.registry.features.contains(tag) {
                self.error(
                    &format!("{path}.feature"),
                    format!(
                        "feature {} is not registered in script.yaml",
                        feature.repr()
                    ),
                );
            } else if self.registry.cosmetic_features.contains(tag) {
                self.error(&format!("{path}.feature"), cosmetic_steer_message(tag));
            }
        }
    }

    fn lint_word_position(&self, record: &Value, path: &str) {
        let when = get(record, "when");
        let why = text(get(record, "why")).unwrap_or_default();
        if when.is_some_and(|when| matches!(when, Value::Dict(_)) && has(when, "word"))
            && strip(why).is_empty()
        {
            self.error(&format!("{path}.when.word"), WORD_RULE);
        }
    }

    fn rows(&self, stance: &str) -> (&BTreeSet<String>, &BTreeSet<String>) {
        let (entries, exits) = self.stance_rows.get(stance).expect("every stance has rows");
        (entries, exits)
    }

    fn lint_stances(&self) {
        for (stance_name, stance_raw) in items(get(self.raw, "stances")) {
            let base = format!("stances.{stance_name}");
            let bitmaps: Vec<&str> = items(get(stance_raw, "bitmaps"))
                .map(|(name, _)| name)
                .collect();
            let surface = get(stance_raw, "surface");
            let surface_get = |key: &str| surface.and_then(|surface| get(surface, key));
            for (height, row) in items(surface_get("entries")) {
                let row_path = format!("{base}.surface.entries.{height}");
                self.check_condition_refs_list(get(row, "from"), &format!("{row_path}.from"));
                if let Some(joined) = text(get(row, "joined"))
                    && !bitmaps.contains(&joined)
                {
                    self.error(
                        &format!("{row_path}.joined"),
                        format!(
                            "joined binding {} names no bitmaps: sibling",
                            str_repr(joined)
                        ),
                    );
                }
                if has(row, "joined_x") && !has(row, "joined") {
                    self.error(
                        &format!("{row_path}.joined_x"),
                        "joined_x: is the anchor's column in the drawing joined: names, and this row has no joined:, so nothing reads it: add the joined: or delete this",
                    );
                }
            }
            for (height, row) in items(surface_get("exits")) {
                let row_path = format!("{base}.surface.exits.{height}");
                self.check_condition_refs_list(get(row, "toward"), &format!("{row_path}.toward"));
                if let Some(unjoined) = text(get(row, "unjoined"))
                    && unjoined != "safe"
                    && !bitmaps.contains(&unjoined)
                {
                    self.error(
                        &format!("{row_path}.unjoined"),
                        format!(
                            "unjoined binding {} names no bitmaps: sibling",
                            str_repr(unjoined)
                        ),
                    );
                }
            }
            let (entries, exits) = self.rows(stance_name);
            let pairings = surface_get("pairings");
            for group_key in ["never", "only"] {
                for (index, pair) in list(pairings.and_then(|pairings| get(pairings, group_key)))
                    .iter()
                    .enumerate()
                {
                    for (side, declared) in [("entry", entries), ("exit", exits)] {
                        if let Some(height) = text(get(pair, side))
                            && height != "none"
                            && !declared.contains(height)
                        {
                            self.warnings.borrow_mut().push(format!(
                                "{}: {base}.surface.pairings.{group_key}[{index}] names {side} {}, which {} never declares; the pairing is vacuous",
                                self.context.file,
                                str_repr(height),
                                str_repr(stance_name)
                            ));
                        }
                    }
                }
            }
            for (index, cell) in list(surface_get("cells")).iter().enumerate() {
                let cell_path = format!("{base}.surface.cells[{index}]");
                let bitmap = get(cell, "bitmap").cloned().unwrap_or(Value::None);
                if !bitmap
                    .as_str()
                    .is_some_and(|bitmap| bitmaps.contains(&bitmap))
                {
                    self.error(
                        &format!("{cell_path}.bitmap"),
                        format!("cell binding {} names no bitmaps: sibling", bitmap.repr()),
                    );
                }
                for (side, declared) in [("entry", entries), ("exit", exits)] {
                    if let Some(state) = text(get(cell, side)) {
                        let height = state.strip_suffix("-unjoined").unwrap_or(state);
                        if height != "none" && !declared.contains(height) {
                            self.error(
                                &format!("{cell_path}.{side}"),
                                format!(
                                    "cell binding references {side} {}, but {} declares no {side} row at {}",
                                    str_repr(state),
                                    str_repr(stance_name),
                                    str_repr(height)
                                ),
                            );
                        }
                    }
                }
            }
            for (index, unlock) in list(surface_get("unlocks")).iter().enumerate() {
                let unlock_path = format!("{base}.surface.unlocks[{index}]");
                let feature = get(unlock, "feature").cloned().unwrap_or(Value::None);
                let tag = feature.as_str().unwrap_or_default();
                if !self.registry.features.contains(tag) {
                    self.error(
                        &format!("{unlock_path}.feature"),
                        format!(
                            "feature {} is not registered in script.yaml",
                            feature.repr()
                        ),
                    );
                } else if self.registry.cosmetic_features.contains(tag) {
                    self.error(
                        &format!("{unlock_path}.feature"),
                        cosmetic_steer_message(tag),
                    );
                }
                self.check_when_refs(get(unlock, "when"), &format!("{unlock_path}.when"));
                self.lint_word_position(unlock, &unlock_path);
                if let Some(pairing) = get(unlock, "pairing").filter(|pairing| pairing.truthy()) {
                    for (side, declared) in [("entry", entries), ("exit", exits)] {
                        if let Some(height) = text(get(pairing, side))
                            && height != "none"
                            && !declared.contains(height)
                        {
                            self.error(
                                &format!("{unlock_path}.pairing.{side}"),
                                format!(
                                    "unlock pairing references {side} {}, but {} declares no {side} row there",
                                    str_repr(height),
                                    str_repr(stance_name)
                                ),
                            );
                        }
                    }
                }
            }
        }
    }

    fn lint_policy(&self) {
        let policy = get(self.raw, "policy");
        let policy_get = |key: &str| policy.and_then(|policy| get(policy, key));
        let stances: BTreeSet<&str> = items(get(self.raw, "stances"))
            .map(|(name, _)| name)
            .collect();
        for (position, stance_name) in list(policy_get("order")).iter().enumerate() {
            if !stance_name
                .as_str()
                .is_some_and(|name| stances.contains(name))
            {
                self.error(
                    &format!("policy.order[{position}]"),
                    format!("order names unknown stance {}", stance_name.repr()),
                );
            }
        }
        for kind in RECORD_KINDS {
            for (index, record) in list(policy_get(kind)).iter().enumerate() {
                self.lint_record(kind, record, &format!("policy.{kind}[{index}]"), &stances);
            }
        }
        for kind in ["extend", "contract"] {
            self.lint_one_record_per_shape(kind, list(policy_get(kind)));
        }
        for (index, record) in list(policy_get("pad_left")).iter().enumerate() {
            let record_path = format!("policy.pad_left[{index}]");
            self.lint_record("pad_left", record, &record_path, &stances);
            self.lint_pad_left(record, &record_path, &stances);
        }
        for (index, record) in list(policy_get("resolve")).iter().enumerate() {
            let record_path = format!("policy.resolve[{index}]");
            if strip(text(get(record, "why")).unwrap_or_default()).is_empty() {
                self.error(
                    &record_path,
                    "a resolve is a judgment call and its why: is mandatory",
                );
            }
            if let Some(against @ Value::Dict(_)) = get(record, "against") {
                let rune = get(against, "rune").cloned().unwrap_or(Value::str(""));
                self.check_family(&rune, &format!("{record_path}.against.rune"));
            }
            self.check_when_refs(get(record, "when"), &format!("{record_path}.when"));
        }
        for (group_name, group) in items(policy_get("groups")) {
            let group_path = format!("policy.groups.{group_name}");
            if self.registry.has_class(group_name) {
                self.error(
                    &group_path,
                    format!(
                        "group {} shadows a registry predicate class",
                        str_repr(group_name)
                    ),
                );
            }
            for part in ["union", "minus"] {
                for (index, atom) in list(get(group, part)).iter().enumerate() {
                    let atom_path = format!("{group_path}.{part}[{index}]");
                    for family in as_tuple(get(atom, "family")) {
                        self.check_family(&Value::Str(family), &format!("{atom_path}.family"));
                    }
                    for klass in as_tuple(get(atom, "class")) {
                        if !self.registry.has_class(&klass) {
                            self.error(
                                &format!("{atom_path}.class"),
                                format!(
                                    "group atom class {} is not a registry predicate class",
                                    str_repr(&klass)
                                ),
                            );
                        }
                    }
                }
            }
        }
    }

    fn lint_record(&self, kind: &str, record: &Value, record_path: &str, stances: &BTreeSet<&str>) {
        self.check_when_refs(get(record, "when"), &format!("{record_path}.when"));
        self.lint_word_position(record, record_path);
        let stance_name = text(get(record, "stance"));
        if let Some(stance_name) = stance_name
            && !stances.contains(stance_name)
        {
            self.error(
                &format!("{record_path}.stance"),
                format!("record names unknown stance {}", str_repr(stance_name)),
            );
        }
        for side in ["entry", "exit"] {
            let Some(height) = text(get(record, side)) else {
                continue;
            };
            let side_rows = |rows: &(BTreeSet<String>, BTreeSet<String>)| -> bool {
                if side == "entry" {
                    rows.0.contains(height)
                } else {
                    rows.1.contains(height)
                }
            };
            let offering: Vec<&str> = self
                .stance_rows
                .iter()
                .filter(|(_, rows)| side_rows(rows))
                .map(|(name, _)| name)
                .collect();
            if let Some(stance_name) = stance_name {
                if stances.contains(stance_name)
                    && !side_rows(self.stance_rows.get(stance_name).expect("declared stance"))
                {
                    self.error(
                        &format!("{record_path}.{side}"),
                        format!(
                            "stance {} declares no {side} row at {} (unlock rows included)",
                            str_repr(stance_name),
                            str_repr(height)
                        ),
                    );
                }
            } else if offering.is_empty() {
                self.error(
                    &format!("{record_path}.{side}"),
                    format!("no stance declares a {side} row at {}", str_repr(height)),
                );
            } else if offering.len() > 1 && (kind == "extend" || kind == "contract") {
                let mut sorted = offering.clone();
                sorted.sort();
                self.error(
                    &format!("{record_path}.{side}"),
                    format!(
                        "{kind} target is ambiguous: stances {} all offer {side} {}; declare stance: explicitly (refuse-to-guess)",
                        str_list_repr(&sorted),
                        str_repr(height)
                    ),
                );
            }
        }
        if kind == "contract" && has(record, "by") {
            let instead: Vec<&str> = ["bind", "trim"]
                .into_iter()
                .filter(|key| has(record, key))
                .collect();
            if !instead.is_empty() {
                let instead: Vec<String> = instead.iter().map(|key| format!("{key}:")).collect();
                self.error(
                    &format!("{record_path}.by"),
                    format!(
                        "a contract takes its shape from {} when it has one, so this by: is ignored: delete it, or keep it alone",
                        instead.join(" and ")
                    ),
                );
            }
        }
        if let (Some(Value::Int(by)), [Value::Int(low), Value::Int(high)]) =
            (get(record, "by"), list(get(record, "ok")))
        {
            if low > high {
                self.error(
                    &format!("{record_path}.ok"),
                    format!(
                        "ok: [{low}, {high}] runs backwards and accepts no extension: write the smaller number first"
                    ),
                );
            } else if !(low..=high).contains(&by) {
                self.error(
                    &format!("{record_path}.ok"),
                    format!(
                        "ok: [{low}, {high}] leaves out this record's own by: {by}, the extension it adds: widen the range or change the by:"
                    ),
                );
            }
        }
        if let Some(bind) = text(get(record, "bind")) {
            let owners: Vec<&str> = match stance_name.filter(|name| !name.is_empty()) {
                Some(name) => vec![name],
                None => stances.iter().copied().collect(),
            };
            let named = owners.iter().any(|owner| {
                let stance = get(self.raw, "stances").and_then(|stances| get(stances, owner));
                items(stance.and_then(|stance| get(stance, "bitmaps")))
                    .any(|(name, _)| name == bind)
            });
            if !named {
                self.error(
                    &format!("{record_path}.bind"),
                    format!(
                        "bind {} names no bitmaps: sibling of the targeted stance",
                        str_repr(bind)
                    ),
                );
            }
        }
    }

    fn lint_pad_left(&self, record: &Value, record_path: &str, stances: &BTreeSet<&str>) {
        if let Some(Value::Int(by)) = get(record, "by")
            && *by > MAX_PAD_LEFT
        {
            self.error(
                &format!("{record_path}.by"),
                format!("pad_left by {by} pads more than {MAX_PAD_LEFT} columns"),
            );
        }
        let stance_name = text(get(record, "stance")).filter(|name| !name.is_empty());
        if stance_name.is_none() && stances.len() > 1 {
            let sorted: Vec<&str> = stances.iter().copied().collect();
            self.error(
                record_path,
                format!(
                    "pad_left target is ambiguous: stances {}; declare stance: explicitly",
                    str_list_repr(&sorted)
                ),
            );
            return;
        }
        let first = items(get(self.raw, "stances")).next().map(|(name, _)| name);
        let Some(stance_name) = stance_name.or(first) else {
            return;
        };
        if !stances.contains(stance_name) {
            return;
        }
        let stance_raw = get(self.raw, "stances")
            .and_then(|stances| get(stances, stance_name))
            .unwrap_or(&Value::None);
        let (_, exits) = self.rows(stance_name);
        if exits.len() != 1 {
            let sorted: Vec<&String> = exits.iter().collect();
            self.error(
                record_path,
                format!(
                    "pad_left binds its padded bitmap on the stance's one exit, but {} has exits {}",
                    str_repr(stance_name),
                    str_list_repr(&sorted)
                ),
            );
        }
        let surface = get(stance_raw, "surface");
        let mut keys: BTreeSet<&str> = BTreeSet::new();
        for rows_key in ["entries", "exits"] {
            for (_, row) in items(surface.and_then(|surface| get(surface, rows_key))) {
                for key in [
                    "stub",
                    "joined_x",
                    "selectable",
                    "ink_y",
                    "x_off_convention",
                ] {
                    if has(row, key) {
                        keys.insert(key);
                    }
                }
            }
        }
        if get(stance_raw, "bitmaps").is_some_and(Value::truthy) {
            self.error(
                record_path,
                format!(
                    "pad_left pads {}'s one bitmap, so the stance may not declare bitmaps:",
                    str_repr(stance_name)
                ),
            );
        }
        if !keys.is_empty() {
            let keys: Vec<&str> = keys.into_iter().collect();
            self.error(
                record_path,
                format!(
                    "pad_left re-places {}'s anchors by convention, so its rows may not set {}",
                    str_repr(stance_name),
                    keys.join(", ")
                ),
            );
        }
    }

    /// The registry code points of a family's letters.
    pub fn family_order_key(&self, name: &Value) -> Vec<i128> {
        let info = name
            .as_str()
            .and_then(|name| get(self.registry.families, name));
        let Some(info @ Value::Dict(_)) = info else {
            return vec![NO_CODEPOINT];
        };
        let parts: Vec<Value> = match get(info, "sequence").filter(|sequence| sequence.truthy()) {
            Some(sequence) => list(Some(sequence)).to_vec(),
            None => vec![name.clone()],
        };
        parts
            .iter()
            .map(|part| {
                let entry = part
                    .as_str()
                    .and_then(|part| get(self.registry.families, part));
                match entry.and_then(|entry| get(entry, "codepoint")) {
                    Some(Value::Int(int)) => *int as i128,
                    _ => NO_CODEPOINT,
                }
            })
            .collect()
    }

    fn out_of_order(&self, names: &[Value]) -> Option<(Value, Value)> {
        names.windows(2).find_map(|pair| {
            (self.family_order_key(&pair[1]) < self.family_order_key(&pair[0]))
                .then(|| (pair[0].clone(), pair[1].clone()))
        })
    }

    fn sorted_by_order(&self, names: &[Value]) -> Vec<Value> {
        let mut sorted = names.to_vec();
        sorted.sort_by_key(|name| self.family_order_key(name));
        sorted
    }

    fn lint_family_order(&self, node: &Value, path: &str) {
        match node {
            Value::Dict(dict) => {
                for (key, value) in dict.iter() {
                    let key_text = key.py_str();
                    let child = join(path, &key_text);
                    let is_str = matches!(key, Value::Str(_));
                    if is_str && key_text == "sequence" {
                        continue;
                    }
                    if is_str
                        && key_text == "family"
                        && let Value::List(families) = value
                    {
                        if let Some((earlier, later)) = self.out_of_order(families) {
                            let ordered: Vec<String> = self
                                .sorted_by_order(families)
                                .iter()
                                .map(Value::py_str)
                                .collect();
                            self.error(
                                &child,
                                format!(
                                    "family list out of code-point order: {} belongs before {}; write [{}], each ligature right after its lead letter",
                                    later.py_str(),
                                    earlier.py_str(),
                                    ordered.join(", ")
                                ),
                            );
                        }
                        continue;
                    }
                    self.lint_family_order(value, &child);
                }
            }
            Value::List(entries) => {
                let mut leads = Vec::new();
                for item in entries {
                    let Some(family) = get(item, "family").filter(|family| family.truthy()) else {
                        continue;
                    };
                    match family {
                        Value::Str(_) => leads.push(family.clone()),
                        Value::List(families) => leads.push(families[0].clone()),
                        _ => {}
                    }
                }
                if let Some((earlier, later)) = self.out_of_order(&leads) {
                    self.error(
                        path,
                        format!(
                            "entries out of code-point order: the entry naming {} belongs before the one naming {}; order the entries that name a family by their first family, each ligature right after its lead letter",
                            later.py_str(),
                            earlier.py_str()
                        ),
                    );
                }
                for (index, item) in entries.iter().enumerate() {
                    self.lint_family_order(item, &format!("{path}[{index}]"));
                }
            }
            _ => {}
        }
    }

    fn lint_one_record_per_shape(&self, kind: &str, records: &[Value]) {
        type Slots = Vec<(Vec<String>, BTreeSet<String>)>;
        let mut seen: Vec<(usize, Slots, Value)> = Vec::new();
        for (index, record) in records.iter().enumerate() {
            let mut slots = Vec::new();
            family_slots(record, &mut Vec::new(), &mut slots);
            let shape = without_families(record);
            for (earlier, earlier_slots, earlier_shape) in &seen {
                let same_keys = slots.len() == earlier_slots.len()
                    && slots
                        .iter()
                        .all(|(slot, _)| earlier_slots.iter().any(|(other, _)| other == slot));
                if !py_eq(&shape, earlier_shape) || !same_keys {
                    continue;
                }
                let lookup = |slot: &Vec<String>| {
                    &earlier_slots
                        .iter()
                        .find(|(other, _)| other == slot)
                        .expect("same keys")
                        .1
                };
                let differing: Vec<&(Vec<String>, BTreeSet<String>)> = slots
                    .iter()
                    .filter(|(slot, families)| lookup(slot) != families)
                    .collect();
                if differing.len() > 1 {
                    continue;
                }
                let path = format!("policy.{kind}[{index}]");
                let Some((slot, families)) = differing.first() else {
                    self.error(
                        &path,
                        format!("{path} repeats policy.{kind}[{earlier}]; delete it"),
                    );
                    break;
                };
                let where_ = slot.join(".");
                let added: Vec<Value> = families
                    .difference(lookup(slot))
                    .map(|family| Value::Str(family.clone()))
                    .collect();
                let added: Vec<String> = self
                    .sorted_by_order(&added)
                    .iter()
                    .map(Value::py_str)
                    .collect();
                self.error(
                    &format!("{path}.{where_}"),
                    format!(
                        "{path} repeats policy.{kind}[{earlier}] but for its {where_}: a rune keeps one record per shape, so add {} to policy.{kind}[{earlier}].{where_} and delete this record",
                        added.join(", ")
                    ),
                );
                break;
            }
            seen.push((index, slots, shape));
        }
    }

    /// Refuses a record that repeats an earlier one of its kind but for its `id:` and `why:`, and so can change nothing. Two policy records or unlocks are one where they say the same in other words ([`one_spelling`], [`without_defaults`]). A `kern:` record is compared as written, because the kern editor (`engine/review/kern_routes.py`) checks a save before it drops a record that says what the pair has without it. An extend or a contract that repeats one whole is [`Self::lint_one_record_per_shape`]'s.
    fn lint_repeated_records(&self) {
        let policy = get(self.raw, "policy");
        for kind in [
            "refuse", "prefer", "extend", "contract", "pad_left", "resolve",
        ] {
            let records = list(policy.and_then(|policy| get(policy, kind)));
            let whole_reported = kind == "extend" || kind == "contract";
            self.report_repeats(records, &format!("policy.{kind}"), whole_reported, true);
        }
        self.report_repeats(list(get(self.raw, "kern")), "kern", false, false);
        for (stance_name, stance_raw) in self.stances() {
            let unlocks = get(stance_raw, "surface").and_then(|surface| get(surface, "unlocks"));
            let base = format!("stances.{stance_name}.surface.unlocks");
            self.report_repeats(list(unlocks), &base, false, true);
        }
    }

    fn report_repeats(&self, records: &[Value], base: &str, whole_reported: bool, normal: bool) {
        let bare: Vec<Value> = records
            .iter()
            .map(|record| {
                let mut bare = record.clone();
                if let Some(dict) = bare.as_dict_mut() {
                    dict.remove("id");
                    dict.remove("why");
                }
                if normal {
                    without_defaults(&one_spelling(&bare))
                } else {
                    bare
                }
            })
            .collect();
        for (index, record) in bare.iter().enumerate() {
            let Some(earlier) = bare[..index].iter().position(|other| py_eq(other, record)) else {
                continue;
            };
            if whole_reported
                && py_eq(
                    &one_spelling(&records[index]),
                    &one_spelling(&records[earlier]),
                )
            {
                continue;
            }
            self.error(
                &format!("{base}[{index}]"),
                format!("{base}[{index}] repeats {base}[{earlier}] and changes nothing; delete one of the two"),
            );
        }
    }

    /// Refuses a drawing whose rows are not all one width, at the first row that differs from most of them.
    fn lint_row_widths(&self) {
        let mut drawings: Vec<(String, &Value)> = Vec::new();
        if let Some(mono) = get(self.raw, "mono") {
            drawings.push(("mono".to_string(), mono));
        }
        for (name, stance) in self.stances() {
            drawings.push((format!("stances.{name}"), stance));
            for (sibling, drawing) in items(get(stance, "bitmaps")) {
                drawings.push((format!("stances.{name}.bitmaps.{sibling}"), drawing));
            }
        }
        for (index, record) in list(get(self.raw, "cosmetic")).iter().enumerate() {
            drawings.push((format!("cosmetic[{index}]"), record));
        }
        for (path, drawing) in drawings {
            let rows = as_tuple(get(drawing, "bitmap"));
            let widths: Vec<usize> = rows.iter().map(|row| row.chars().count()).collect();
            let count = |width: usize| widths.iter().filter(|other| **other == width).count();
            // The width most rows have, the first of those that tie.
            let Some(usual) = widths
                .iter()
                .copied()
                .rev()
                .max_by_key(|width| count(*width))
            else {
                continue;
            };
            if let Some(index) = widths.iter().position(|width| *width != usual) {
                self.error(
                    &format!("{path}.bitmap[{index}]"),
                    format!(
                        "row {} is {} wide, where most rows of this drawing are {usual} wide: every row takes the drawing's whole width, blanks included",
                        str_repr(&rows[index]),
                        widths[index]
                    ),
                );
            }
        }
    }

    fn lint_cosmetic(&self) {
        let stances = self.stances();
        let mut seen: Vec<(String, String)> = Vec::new();
        for (index, record) in list(get(self.raw, "cosmetic")).iter().enumerate() {
            let path = format!("cosmetic[{index}]");
            let feature = get(record, "feature").cloned().unwrap_or(Value::None);
            let tag = feature.as_str().unwrap_or_default();
            if !self.registry.features.contains(tag) {
                self.error(
                    &format!("{path}.feature"),
                    format!(
                        "feature {} is not registered in script.yaml",
                        feature.repr()
                    ),
                );
            } else if !self.registry.cosmetic_features.contains(tag) {
                self.error(
                    &format!("{path}.feature"),
                    format!(
                        "feature {} is not a cosmetic set: only a set the registry marks `overlay: cosmetic` can redraw an unjoined shape",
                        feature.repr()
                    ),
                );
            }
            let stance_name = get(record, "stance").cloned().unwrap_or(Value::None);
            let stance = stance_name.as_str().and_then(|name| {
                stances
                    .iter()
                    .find(|(stance, _)| *stance == name)
                    .map(|(_, raw)| *raw)
            });
            let Some(stance) = stance else {
                self.error(
                    &format!("{path}.stance"),
                    format!(
                        "cosmetic record names unknown stance {}",
                        stance_name.repr()
                    ),
                );
                continue;
            };
            let name = stance_name.as_str().unwrap_or_default().to_string();
            if let Some((_, earlier)) = seen.iter().find(|(stance, _)| *stance == name) {
                self.error(
                    &format!("{path}.stance"),
                    format!("stance {} is already redrawn by {earlier}", str_repr(&name)),
                );
            } else {
                seen.push((name.clone(), path.clone()));
            }
            let rows = as_tuple(get(record, "bitmap"));
            let base = as_tuple(get(stance, "bitmap"));
            let width = rows
                .iter()
                .map(|row| row.chars().count())
                .max()
                .unwrap_or(0);
            let base_width = base
                .iter()
                .map(|row| row.chars().count())
                .max()
                .unwrap_or(0);
            if rows.len() != base.len() || width != base_width {
                self.error(
                    &format!("{path}.bitmap"),
                    format!(
                        "the cosmetic drawing is {width}x{} but stance {} is {base_width}x{}: a cosmetic drawing keeps its stance's size, so the letter takes the same space",
                        rows.len(),
                        str_repr(&name),
                        base.len()
                    ),
                );
            }
            let offset = get(record, "y_offset").cloned().unwrap_or(Value::int(0));
            let base_offset = get(stance, "y_offset").cloned().unwrap_or(Value::int(0));
            if !py_eq(&offset, &base_offset) {
                self.error(
                    &format!("{path}.y_offset"),
                    format!(
                        "the cosmetic drawing's y_offset {} differs from stance {}'s {}",
                        offset.py_str(),
                        str_repr(&name),
                        base_offset.py_str()
                    ),
                );
            }
        }
    }

    fn lint_height_class(&self) {
        let shape = |drawing: &Value| -> (usize, Value) {
            (
                list(get(drawing, "bitmap")).len(),
                get(drawing, "y_offset").cloned().unwrap_or(Value::int(0)),
            )
        };
        let mut drawings: Vec<(String, &Value)> = Vec::new();
        if let Some(mono @ Value::Dict(_)) = get(self.raw, "mono") {
            drawings.push(("mono".to_string(), mono));
        }
        for (name, stance) in self.stances() {
            drawings.push((format!("stances.{name}"), stance));
        }
        for (path, drawing) in drawings {
            let (rows, y_offset) = shape(drawing);
            if height_class(rows, &y_offset).is_none() {
                self.error(
                    &format!("{path}.bitmap"),
                    format!(
                        "a drawing of {rows} rows at y_offset {} has no height class: draw it Short (6 rows), Tall (9 rows) or Deep (9 rows with y_offset: -3)",
                        y_offset.py_str()
                    ),
                );
            }
        }
        for (stance_name, stance_raw) in self.stances() {
            let (rows, y_offset) = shape(stance_raw);
            for (bitmap_name, drawing) in items(get(stance_raw, "bitmaps")) {
                let (drawing_rows, drawing_offset) = shape(drawing);
                if drawing_rows != rows || !py_eq(&drawing_offset, &y_offset) {
                    self.error(
                        &format!("stances.{stance_name}.bitmaps.{bitmap_name}.bitmap"),
                        format!(
                            "a sibling drawing redraws stance {} and keeps its {rows} rows and y_offset {}; this one has {drawing_rows} rows at y_offset {}",
                            str_repr(stance_name),
                            y_offset.py_str(),
                            drawing_offset.py_str()
                        ),
                    );
                }
            }
        }
    }
}
