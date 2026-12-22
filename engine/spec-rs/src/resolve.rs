//! The resolution stages of `load_spec` between linting and the kern glyphs: left-condition `bitmap:` resolution ([`resolve_left_bitmaps`]), predicate-class evaluation, rune-local group resolution, ligature outgoing inheritance and left-facing ligature expansion.

use std::collections::BTreeSet;

use crate::lint::height_class;
use crate::load::{FileContext, RECORD_KINDS, Warnings};
use crate::model::*;
use crate::ordered::OrderedMap;
use crate::pyvalue::{Value, str_list_repr, str_repr};
use crate::raw::{as_tuple, get, has, items, list, text};

/// The key path of every top-level left-facing condition a rune authors, in this order: each policy record's `when.left`, then per stance each unlock's `when.left` and each entry row's `from:` entries.
fn left_facing_paths(raw: &Value) -> Vec<(String, Vec<PathStep>)> {
    let mut found = Vec::new();
    let policy = get(raw, "policy");
    for kind in [
        "refuse", "prefer", "extend", "contract", "pad_left", "resolve",
    ] {
        for (index, record) in list(policy.and_then(|policy| get(policy, kind)))
            .iter()
            .enumerate()
        {
            if let Some(Value::Dict(_)) = get(record, "when").and_then(|when| get(when, "left")) {
                found.push((
                    format!("policy.{kind}[{index}].when.left"),
                    vec![
                        PathStep::Key("policy".into()),
                        PathStep::Key(kind.into()),
                        PathStep::Index(index),
                        PathStep::Key("when".into()),
                        PathStep::Key("left".into()),
                    ],
                ));
            }
        }
    }
    for (stance_name, stance_raw) in items(get(raw, "stances")) {
        let surface = get(stance_raw, "surface");
        let base = vec![
            PathStep::Key("stances".into()),
            PathStep::Key(stance_name.into()),
            PathStep::Key("surface".into()),
        ];
        for (index, unlock) in list(surface.and_then(|surface| get(surface, "unlocks")))
            .iter()
            .enumerate()
        {
            if let Some(Value::Dict(_)) = get(unlock, "when").and_then(|when| get(when, "left")) {
                let mut steps = base.clone();
                steps.extend([
                    PathStep::Key("unlocks".into()),
                    PathStep::Index(index),
                    PathStep::Key("when".into()),
                    PathStep::Key("left".into()),
                ]);
                found.push((
                    format!("stances.{stance_name}.surface.unlocks[{index}].when.left"),
                    steps,
                ));
            }
        }
        for (height, row) in items(surface.and_then(|surface| get(surface, "entries"))) {
            for (index, condition) in list(get(row, "from")).iter().enumerate() {
                if matches!(condition, Value::Dict(_)) {
                    let mut steps = base.clone();
                    steps.extend([
                        PathStep::Key("entries".into()),
                        PathStep::Key(height.into()),
                        PathStep::Key("from".into()),
                        PathStep::Index(index),
                    ]);
                    found.push((
                        format!("stances.{stance_name}.surface.entries.{height}.from[{index}]"),
                        steps,
                    ));
                }
            }
        }
    }
    found
}

#[derive(Clone)]
enum PathStep {
    Key(String),
    Index(usize),
}

fn follow<'a>(value: &'a Value, steps: &[PathStep]) -> Option<&'a Value> {
    let mut current = value;
    for step in steps {
        current = match step {
            PathStep::Key(key) => get(current, key)?,
            PathStep::Index(index) => current.as_list()?.get(*index)?,
        };
    }
    Some(current)
}

fn follow_mut<'a>(value: &'a mut Value, steps: &[PathStep]) -> Option<&'a mut Value> {
    let mut current = value;
    for step in steps {
        current = match step {
            PathStep::Key(key) => current.as_dict_mut()?.get_mut(key)?,
            PathStep::Index(index) => match current {
                Value::List(items) => items.get_mut(*index)?,
                _ => return None,
            },
        };
    }
    Some(current)
}

/// Rewrites each left condition's `bitmap:` to the `stance:` whose sole drawing it names, in place, reporting a bitmap the settled left cannot carry.
pub fn resolve_left_bitmaps(contexts: &mut [FileContext], names: &[String]) {
    let mut rewrites: Vec<(usize, Vec<PathStep>)> = Vec::new();
    {
        let raws: Vec<&Value> = contexts.iter().map(|context| &context.data).collect();
        let rune_raw = |family: &str| {
            names
                .iter()
                .position(|name| name == family)
                .map(|index| raws[index])
        };
        for (context_index, context) in contexts.iter().enumerate() {
            for (path, steps) in left_facing_paths(&context.data) {
                let Some(condition) = follow(&context.data, &steps) else {
                    continue;
                };
                let Some(bitmap) = get(condition, "bitmap").filter(|bitmap| !bitmap.is_none())
                else {
                    continue;
                };
                let bitmap_name = bitmap.as_str().unwrap_or_default();
                let families = as_tuple(get(condition, "family"));
                if families.is_empty() {
                    context.error(
                        &format!("{path}.bitmap"),
                        "bitmap: needs family: beside it, naming the runes whose drawing this is",
                    );
                    continue;
                }
                if get(condition, "stance").is_some_and(|stance| !stance.is_none()) {
                    context.error(
                        &format!("{path}.bitmap"),
                        "bitmap: and stance: name the same axis; write one or the other",
                    );
                    continue;
                }
                let mut resolved = true;
                for family in &families {
                    let Some(raw) = rune_raw(family) else {
                        context.error(
                            &format!("{path}.bitmap"),
                            format!(
                                "bitmap {}: {family} is not a modeled rune",
                                str_repr(bitmap_name)
                            ),
                        );
                        resolved = false;
                        continue;
                    };
                    let stance_raw =
                        get(raw, "stances").and_then(|stances| get(stances, bitmap_name));
                    match stance_raw {
                        None => {
                            context.error(
                                &format!("{path}.bitmap"),
                                format!(
                                    "bitmap {} names no stance of {family}: a bitmap is addressed by the stance whose base drawing it is",
                                    str_repr(bitmap_name)
                                ),
                            );
                            resolved = false;
                        }
                        Some(stance_raw)
                            if get(stance_raw, "bitmaps").is_some_and(Value::truthy) =>
                        {
                            let mut siblings: Vec<&str> = items(get(stance_raw, "bitmaps"))
                                .map(|(name, _)| name)
                                .collect();
                            siblings.sort();
                            context.error(
                                &format!("{path}.bitmap"),
                                format!(
                                    "bitmap {} is one of several drawings {family}.{bitmap_name} renders (siblings {}); the settled left carries stance and junction only, so a bitmap condition can name only a stance's sole drawing",
                                    str_repr(bitmap_name),
                                    str_list_repr(&siblings)
                                ),
                            );
                            resolved = false;
                        }
                        Some(_) => {}
                    }
                }
                if resolved {
                    rewrites.push((context_index, steps));
                }
            }
        }
    }
    for (context_index, steps) in rewrites {
        if let Some(Value::Dict(condition)) = follow_mut(&mut contexts[context_index].data, &steps)
            && let Some(bitmap) = condition.remove("bitmap")
        {
            condition.insert(Value::str("stance"), bitmap);
        }
    }
}

/// Refuses each `stance:` of a left-facing condition, its `except:` entries' included, that the letters it is written about do not have, since such a condition matches nothing. Every letter `family:` names must have the stance, and at least one member of the class, or one letter of the store where the condition names no letters. A letter the condition itself names has it too where a ligature that ends in the letter does, because [`expand_ligature_lefts`] adds those ligatures to the condition; it adds none to an `except:` entry. An `except:` entry that names none is about its condition's, and takes out only the ones that have the stance, so one with it is enough. A family with no rune in the store is passed over.
pub fn check_left_stances(
    contexts: &[FileContext],
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
    by_trailing: &OrderedMap<Vec<String>>,
) {
    for (context, rune) in contexts.iter().zip(runes.values()) {
        for (path, steps) in left_facing_paths(&context.data) {
            let Some(condition) = follow(&context.data, &steps) else {
                continue;
            };
            let widened = Letters::Widened(condition, by_trailing);
            check_condition_stance(context, rune, runes, classes, condition, widened, &path);
            for (index, atom) in list(get(condition, "except")).iter().enumerate() {
                let named = has(atom, "family") || has(atom, "class");
                check_condition_stance(
                    context,
                    rune,
                    runes,
                    classes,
                    atom,
                    if named { Letters::Named(atom) } else { widened },
                    &format!("{path}.except[{index}]"),
                );
            }
        }
    }
}

/// What names the letters of a left condition's `stance:`.
#[derive(Clone, Copy)]
enum Letters<'a> {
    /// A top-level condition, whose families stand for the ligatures that end in them too.
    Widened(&'a Value, &'a OrderedMap<Vec<String>>),
    /// An `except:` entry, whose families are the letters it writes and no others.
    Named(&'a Value),
}

/// [`check_left_stances`] over one condition or `except:` entry, whose letters `letters` names: the condition itself, or the one an entry that names no letters stands in.
fn check_condition_stance(
    context: &FileContext,
    rune: &Rune,
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
    condition: &Value,
    letters: Letters<'_>,
    path: &str,
) {
    let Some(stance) = text(get(condition, "stance")) else {
        return;
    };
    let has_stance = |name: &str| {
        runes
            .get(name)
            .is_none_or(|rune| rune.stances.contains_key(stance))
    };
    let (letters, by_trailing) = match letters {
        Letters::Widened(letters, by_trailing) => (letters, Some(by_trailing)),
        Letters::Named(letters) => (letters, None),
    };
    let ligature_has_stance = |name: &String| {
        let ligatures = by_trailing.and_then(|by_trailing| by_trailing.get(name));
        ligatures
            .into_iter()
            .flatten()
            .any(|ligature| has_stance(ligature))
    };
    let families = as_tuple(get(letters, "family"));
    let message = if !families.is_empty() {
        let lacking: Vec<String> = families
            .iter()
            .filter(|name| !has_stance(name) && !ligature_has_stance(name))
            .map(|name| {
                let known: Vec<&str> = runes
                    .get(name)
                    .into_iter()
                    .flat_map(|rune| rune.stances.keys())
                    .collect();
                format!("{name}, whose stances are {}", str_list_repr(&known))
            })
            .collect();
        let borrowed = !std::ptr::eq(condition, letters);
        if lacking.is_empty() || (borrowed && lacking.len() < families.len()) {
            return;
        }
        let ligatures: Vec<&str> = runes
            .iter()
            .filter(|(_, rune)| {
                let last = rune.sequence.as_ref().and_then(|sequence| sequence.last());
                last.is_some_and(|last| families.contains(last) && !has_stance(last))
                    && rune.stances.contains_key(stance)
            })
            .map(|(name, _)| name)
            .collect();
        let ligatures = if ligatures.is_empty() {
            String::new()
        } else {
            format!(
                "; {} has it, and family: names a ligature only by its own name",
                ligatures.join(" or ")
            )
        };
        format!(
            "stance {} is no stance of {}{ligatures}",
            str_repr(stance),
            lacking.join("; nor of ")
        )
    } else {
        let class = text(get(letters, "class"));
        let members: Vec<&str> = match class {
            Some(class) => classes
                .get(class)
                .or_else(|| rune.policy.groups.get(class))
                .into_iter()
                .flatten()
                .map(String::as_str)
                .collect(),
            None => runes.keys().collect(),
        };
        if members.is_empty() || members.iter().any(|name| has_stance(name)) {
            return;
        }
        match class {
            Some(class) => format!(
                "stance {} is no stance of any letter in {class}",
                str_repr(stance)
            ),
            None => format!("stance {} is no stance of any letter", str_repr(stance)),
        }
    };
    context.error(&format!("{path}.stance"), message);
}

fn stance_satisfies(expression: &Value, stance_raw: &Value, is_ligature: bool) -> bool {
    let surface = get(stance_raw, "surface");
    let rows = |key: &str| surface.and_then(|surface| get(surface, key));
    if let Some(height) = get(expression, "can_enter_at") {
        let row = rows("entries")
            .and_then(|entries| height.as_str().and_then(|height| get(entries, height)));
        return row.is_some_and(|row| get(row, "selectable").is_none_or(Value::truthy));
    }
    if let Some(height) = get(expression, "can_exit_at") {
        return rows("exits")
            .is_some_and(|exits| height.as_str().is_some_and(|height| has(exits, height)));
    }
    if let Some(trait_name) = get(expression, "trait") {
        return list(get(stance_raw, "traits"))
            .iter()
            .any(|item| crate::pyvalue::py_eq(item, trait_name));
    }
    if let Some(class) = get(expression, "height_class") {
        if is_ligature {
            return false;
        }
        let y_offset = get(stance_raw, "y_offset")
            .cloned()
            .unwrap_or(Value::int(0));
        return height_class(list(get(stance_raw, "bitmap")).len(), &y_offset) == class.as_str();
    }
    if let Some(kind) = get(expression, "kind") {
        return kind.as_str() == Some(if is_ligature { "ligature" } else { "letter" });
    }
    if let Some(stroke_at) = get(expression, "stroke_at") {
        for (side, key) in [("entry", "entries"), ("exit", "exits")] {
            let Some(wanted) = get(stroke_at, side).filter(|wanted| !wanted.is_none()) else {
                continue;
            };
            let any = items(rows(key)).any(|(_, row)| {
                get(row, "stroke").is_some_and(|stroke| crate::pyvalue::py_eq(stroke, wanted))
            });
            if !any {
                return false;
            }
        }
        return true;
    }
    if let Some(all) = get(expression, "all") {
        return list(Some(all))
            .iter()
            .all(|sub| stance_satisfies(sub, stance_raw, is_ligature));
    }
    if let Some(union) = get(expression, "union") {
        return list(Some(union))
            .iter()
            .any(|sub| stance_satisfies(sub, stance_raw, is_ligature));
    }
    false
}

/// Each predicate class's member runes, those with a stance that satisfies its expression.
pub fn evaluate_predicate_classes(
    registry_raw: &Value,
    raws: &[(&str, &Value)],
) -> OrderedMap<BTreeSet<String>> {
    let mut members = OrderedMap::new();
    for (class_name, expression) in items(get(registry_raw, "predicate_classes")) {
        let mut matched = BTreeSet::new();
        for (rune_name, rune_raw) in raws {
            let is_ligature = has(rune_raw, "sequence");
            if items(get(rune_raw, "stances"))
                .any(|(_, stance_raw)| stance_satisfies(expression, stance_raw, is_ligature))
            {
                matched.insert(rune_name.to_string());
            }
        }
        members.insert(class_name.to_string(), matched);
    }
    members
}

/// The modeled ligatures by trailing component, in rune-name order.
pub fn ligatures_by_trailing(raws: &[(&str, &Value)]) -> OrderedMap<Vec<String>> {
    let mut sorted: Vec<&(&str, &Value)> = raws.iter().collect();
    sorted.sort_by_key(|(name, _)| *name);
    let mut by_trailing: OrderedMap<Vec<String>> = OrderedMap::new();
    for (name, raw) in sorted {
        let sequence = as_tuple(get(raw, "sequence"));
        if let Some(last) = sequence.last() {
            match by_trailing.get_mut(last) {
                Some(names) => names.push(name.to_string()),
                None => by_trailing.insert(last.clone(), vec![name.to_string()]),
            }
        }
    }
    by_trailing
}

/// The family list with each modeled ligature that ends in one of its families appended, once.
pub fn expanded_family(family: &[String], by_trailing: &OrderedMap<Vec<String>>) -> Vec<String> {
    let mut expanded = family.to_vec();
    for name in family {
        for ligature in by_trailing.get(name).into_iter().flatten() {
            if !family.contains(ligature) && !expanded.contains(ligature) {
                expanded.push(ligature.clone());
            }
        }
    }
    expanded
}

/// Each rune-local group's member families. A `minus:` that takes out no member of the `union:`, and one that leaves the group empty, are refused; a family with no rune in the store, which `modeled` lacks, is passed over.
pub fn resolve_groups(
    context: &FileContext,
    policy_raw: Option<&Value>,
    classes: &OrderedMap<BTreeSet<String>>,
    by_trailing: &OrderedMap<Vec<String>>,
    modeled: &BTreeSet<&str>,
    warnings: &Warnings,
) -> OrderedMap<BTreeSet<String>> {
    let mut resolved = OrderedMap::new();
    for (group_name, group) in items(policy_raw.and_then(|policy| get(policy, "groups"))) {
        let mut members: BTreeSet<String> = BTreeSet::new();
        let qualified = |atom: &Value| {
            get(atom, "trait").is_some_and(Value::truthy)
                || get(atom, "stance").is_some_and(Value::truthy)
        };
        for atom in list(get(group, "union")) {
            if qualified(atom) {
                warnings.borrow_mut().push(format!(
                    "{}: policy.groups.{group_name} carries a trait/stance qualifier; the frozen model resolves groups at family grain, so the qualifier is widened away",
                    context.file
                ));
            }
            members.extend(expanded_family(&as_tuple(get(atom, "family")), by_trailing));
            for klass in as_tuple(get(atom, "class")) {
                members.extend(classes.get(&klass).into_iter().flatten().cloned());
            }
        }
        let united = members.clone();
        for (index, atom) in list(get(group, "minus")).iter().enumerate() {
            let atom_path = format!("policy.groups.{group_name}.minus[{index}]");
            for family in as_tuple(get(atom, "family")) {
                if modeled.contains(family.as_str()) && !united.contains(&family) {
                    context.error(
                        &format!("{atom_path}.family"),
                        format!("{family} is not in this group's union:, so taking it out changes nothing: delete it here"),
                    );
                }
            }
            for klass in as_tuple(get(atom, "class")) {
                if classes
                    .get(&klass)
                    .is_some_and(|class| !class.is_empty() && class.is_disjoint(&united))
                {
                    context.error(
                        &format!("{atom_path}.class"),
                        format!("no letter in {klass} is in this group's union:, so taking the class out changes nothing: delete it here"),
                    );
                }
            }
            let mut removed: BTreeSet<String> = as_tuple(get(atom, "family")).into_iter().collect();
            for klass in as_tuple(get(atom, "class")) {
                removed.extend(classes.get(&klass).into_iter().flatten().cloned());
            }
            if !qualified(atom) {
                members.retain(|member| !removed.contains(member));
            } else {
                warnings.borrow_mut().push(format!(
                    "{}: policy.groups.{group_name} subtracts a qualified atom; family-grain resolution keeps the families (the qualifier cannot be honored)",
                    context.file
                ));
            }
        }
        if members.is_empty() && !united.is_empty() {
            context.error(
                &format!("policy.groups.{group_name}.minus"),
                format!("this minus: takes every letter out of {group_name}, so a condition that names the group matches nothing"),
            );
        }
        resolved.insert(group_name.to_string(), members);
    }
    resolved
}

/// `outgoing_policy_record(record, source, target_stance)`: a trailing component's exit-side record projected onto a ligature stance, or None when it does not apply.
pub fn outgoing_policy_record(
    record: &PolicyRecord,
    source: &Stance,
    target_stance: &str,
) -> Option<PolicyRecord> {
    if record
        .stance
        .as_deref()
        .is_some_and(|stance| stance != source.name)
        || record.entry.is_some()
    {
        return None;
    }
    let when = &record.when;
    if when.left.is_some() || when.word.is_some() || when.self_entry.is_some() {
        return None;
    }
    let mut heights: BTreeSet<&str> = source.surface.exits.keys().collect();
    heights.extend(
        source
            .surface
            .unlocks
            .iter()
            .filter_map(|unlock| unlock.exit.as_deref()),
    );
    match record.kind.as_str() {
        "prefer" => {
            let only_exit =
                |pattern: &OrderedMap<String>| pattern.len() == 1 && pattern.contains_key("exit");
            let cell = record.cell.as_ref().filter(|cell| !cell.is_empty())?;
            if !only_exit(cell) {
                return None;
            }
            if let Some(over) = &record.over
                && !only_exit(over)
            {
                return None;
            }
            for pattern in [Some(cell), record.over.as_ref()].into_iter().flatten() {
                if pattern.is_empty() {
                    continue;
                }
                let exit = pattern.get("exit").map(String::as_str).unwrap_or_default();
                if exit != "none" && !heights.contains(exit) {
                    return None;
                }
            }
        }
        "refuse" => {
            if let Some(exit) = &record.exit
                && !heights.contains(exit.as_str())
            {
                return None;
            }
        }
        "extend" | "contract" => {
            if !record
                .exit
                .as_deref()
                .is_some_and(|exit| heights.contains(exit))
            {
                return None;
            }
        }
        _ => return None,
    }
    let mut projected = record.clone();
    projected.stance = Some(target_stance.to_string());
    Some(projected)
}

struct Inheritance<'a> {
    runes: &'a OrderedMap<Rune>,
    contexts: &'a OrderedMap<&'a FileContext>,
    classes: &'a OrderedMap<BTreeSet<String>>,
    resolved: OrderedMap<Rune>,
    visiting: BTreeSet<String>,
}

impl Inheritance<'_> {
    fn inherit(&mut self, name: &str) -> Rune {
        if let Some(rune) = self.resolved.get(name) {
            return rune.clone();
        }
        let rune = self.runes.get(name).expect("an inherited rune is loaded");
        let context = *self.contexts.get(name).expect("every rune has a context");
        if self.visiting.contains(name) {
            context.error("sequence", "cyclic outgoing inheritance");
            return rune.clone();
        }
        self.visiting.insert(name.to_string());
        let mut stances = rune.stances.clone();
        let mut kern_sources: OrderedMap<String> = OrderedMap::new();
        let mut records: Vec<(&str, Vec<PolicyRecord>)> = RECORD_KINDS
            .iter()
            .map(|kind| (*kind, rune.policy.records(kind).clone()))
            .collect();
        let mut groups = rune.policy.groups.clone();
        let source_rune = match &rune.sequence {
            Some(sequence)
                if sequence
                    .last()
                    .is_some_and(|last| self.runes.contains_key(last)) =>
            {
                Some(self.inherit(sequence.last().expect("checked")))
            }
            _ => None,
        };
        for (stance_name, stance) in rune.stances.iter() {
            let raw = get(&context.data, "stances")
                .and_then(|stances| get(stances, stance_name))
                .unwrap_or(&Value::None);
            let declaration = get(raw, "outgoing");
            let path = format!("stances.{stance_name}.outgoing");
            if rune.sequence.is_none() {
                if has(raw, "outgoing") {
                    context.error(&path, "outgoing is only valid on a ligature stance");
                }
                continue;
            }
            if let Some(exception) =
                declaration.and_then(|declaration| get(declaration, "exception"))
            {
                if crate::pyvalue::strip(exception.as_str().unwrap_or_default()).is_empty() {
                    context.error(&path, "an outgoing exception needs a reason");
                }
                continue;
            }
            let Some(source_rune) = &source_rune else {
                context.error(&path, "the trailing component has no rune in the spec, so the stance must declare an outgoing exception");
                continue;
            };
            let source_name = match text(
                declaration.and_then(|declaration| get(declaration, "stance")),
            ) {
                Some(name) => name.to_string(),
                None => {
                    if source_rune.stances.len() == 1 {
                        source_rune
                            .stances
                            .keys()
                            .next()
                            .expect("one stance")
                            .to_string()
                    } else {
                        context.error(&path, "the trailing component has multiple stances; declare outgoing.stance explicitly");
                        continue;
                    }
                }
            };
            let Some(source) = source_rune.stances.get(&source_name) else {
                context.error(
                    &path,
                    format!(
                        "unknown trailing stance {} on {}",
                        str_repr(&source_name),
                        source_rune.name
                    ),
                );
                continue;
            };
            kern_sources.insert(stance_name.to_string(), source_name.clone());
            let exceptions: Vec<(&str, &Value)> =
                items(declaration.and_then(|declaration| get(declaration, "exceptions"))).collect();
            let replacements: Vec<(&str, &Value)> =
                items(declaration.and_then(|declaration| get(declaration, "replacements")))
                    .collect();
            if refuse_positions(
                context,
                &path,
                (&exceptions, &replacements),
                (source_rune, source),
                rune,
            ) {
                continue;
            }
            let mut used: Vec<String> = Vec::new();
            let excepted = |key: &str, used: &mut Vec<String>| -> bool {
                let Some((_, reason)) = exceptions.iter().find(|(name, _)| *name == key) else {
                    return false;
                };
                if !used.iter().any(|seen| seen == key) {
                    used.push(key.to_string());
                }
                if crate::pyvalue::strip(reason.as_str().unwrap_or_default()).is_empty() {
                    context.error(
                        &format!("{path}.exceptions"),
                        format!("{key} needs an exception reason"),
                    );
                }
                true
            };
            let rename =
                |condition: &Condition, groups: &mut OrderedMap<BTreeSet<String>>| -> Condition {
                    fn walk(
                        condition: &Condition,
                        source: &Rune,
                        groups: &mut OrderedMap<BTreeSet<String>>,
                    ) -> Condition {
                        let mut renamed = Vec::new();
                        for group in &condition.klass {
                            match source.policy.groups.get(group) {
                                Some(members) => {
                                    let key = format!("{}.{group}", source.name);
                                    groups.insert(key.clone(), members.clone());
                                    renamed.push(key);
                                }
                                None => renamed.push(group.clone()),
                            }
                        }
                        Condition {
                            klass: renamed,
                            except: condition
                                .except
                                .iter()
                                .map(|item| walk(item, source, groups))
                                .collect(),
                            then: condition
                                .then
                                .as_ref()
                                .map(|then| Box::new(walk(then, source, groups))),
                            ..condition.clone()
                        }
                    }
                    walk(condition, source_rune, groups)
                };
            let rename_when = |value: &When, groups: &mut OrderedMap<BTreeSet<String>>| -> When {
                When {
                    right: value.right.as_ref().map(|right| rename(right, groups)),
                    ..value.clone()
                }
            };
            let mut kept: Vec<Kept> = Vec::new();
            let mut exits = stance.surface.exits.clone();
            let raw_exits = get(raw, "surface").and_then(|surface| get(surface, "exits"));
            for (height, row) in source.surface.exits.iter() {
                let key = format!("surface.exits.{height}");
                if excepted(&key, &mut used) {
                    continue;
                }
                let Some(local) = exits.get(height).cloned() else {
                    context.error(&path, format!("preserved outgoing join loses {key}; declare ligature-local geometry or an explicit exception"));
                    continue;
                };
                kept.push(Kept {
                    height: height.to_string(),
                    key: key.clone(),
                    copied: (!row.scope.is_empty()).then(|| {
                        format!(
                            "its toward: list into stances.{stance_name}.surface.exits.{height}"
                        )
                    }),
                });
                let scope: Vec<Condition> = row
                    .scope
                    .iter()
                    .map(|item| rename(item, &mut groups))
                    .collect();
                let overrides = raw_exits
                    .and_then(|exits| get(exits, height))
                    .is_some_and(|row| has(row, "toward"));
                if overrides && local.scope != row.scope {
                    context.error(&path, format!("{key}.toward overrides the trailing component; declare an explicit exception"));
                }
                exits.insert(height.to_string(), SurfaceRow { scope, ..local });
            }
            let mut unlocks = stance.surface.unlocks.clone();
            for unlock in &source.surface.unlocks {
                let Some(height) = &unlock.exit else {
                    continue;
                };
                if unlock.entry.is_some() || unlock.pairing.is_some() {
                    continue;
                }
                if let Some(when) = &unlock.when
                    && (when.left.is_some() || when.self_entry.is_some() || when.word.is_some())
                {
                    continue;
                }
                let key = format!("surface.unlocks.{}.{height}", unlock.feature);
                if !excepted(&key, &mut used) {
                    if !kept.iter().any(|exit| exit.key == key) {
                        kept.push(Kept {
                            height: height.clone(),
                            copied: Some(format!(
                                "its {} unlock of {height} into stances.{stance_name}.surface.unlocks",
                                unlock.feature
                            )),
                            key,
                        });
                    }
                    let when = unlock
                        .when
                        .as_ref()
                        .map(|when| rename_when(when, &mut groups));
                    unlocks.push(Unlock {
                        when,
                        ..unlock.clone()
                    });
                }
            }
            let replacing: Vec<(&str, &str)> = replacements
                .iter()
                .filter_map(|(_, replacement)| parse_replacement(replacement.as_str()?))
                .collect();
            refuse_unseen_conditions(
                context,
                self.classes,
                rune,
                (stance_name, stance),
                &format!("{}.{source_name}", source_rune.name),
                &kept,
                &replacing,
            );
            for kind in RECORD_KINDS {
                for (index, record) in source_rune.policy.records(kind).iter().enumerate() {
                    let Some(projected) = outgoing_policy_record(record, source, stance_name)
                    else {
                        continue;
                    };
                    let named = record.id.as_ref().map(|id| format!("policy.{kind}.{id}"));
                    if let Some(key) = &named
                        && excepted(key, &mut used)
                    {
                        if projected.bind.is_some()
                            && !replacements.iter().any(|(name, _)| name == key)
                        {
                            context.error(
                                &format!("{path}.replacements"),
                                format!("{key} binds a component bitmap; its exception needs a replacements entry naming the ligature-local policy"),
                            );
                        }
                        continue;
                    }
                    if projected.bind.is_some() {
                        let key = named.unwrap_or_else(|| {
                            format!(
                                "{}'s policy.{kind}[{index}] (give it an id: to name it by)",
                                source_rune.name
                            )
                        });
                        context.error(&path, format!("{key} binds a component bitmap; declare an exception and a ligature-local policy"));
                        continue;
                    }
                    let when = rename_when(&projected.when, &mut groups);
                    let target = records
                        .iter_mut()
                        .find(|(name, _)| *name == kind)
                        .expect("every kind");
                    target.1.push(PolicyRecord { when, ..projected });
                }
            }
            for (key, _) in &exceptions {
                if !used.iter().any(|seen| seen == key) {
                    context.error(
                        &format!("{path}.exceptions"),
                        format!(
                            "{} does not name an applicable inherited exit, unlock, or policy",
                            str_repr(key)
                        ),
                    );
                }
            }
            for (key, replacement) in &replacements {
                let replacement = replacement.as_str().unwrap_or_default();
                let usable = used.iter().any(|seen| seen == key) && key.starts_with("policy.");
                let Some((kind, id)) = parse_replacement(replacement).filter(|_| usable) else {
                    context.error(
                        &format!("{path}.replacements"),
                        format!("{} must name an excepted source policy and point to a local policy record", str_repr(key)),
                    );
                    continue;
                };
                let local_records = rune.policy.records(kind);
                let local = local_records
                    .iter()
                    .find(|record| record.id.as_deref() == Some(id));
                let applies = key.starts_with(&format!("policy.{kind}."))
                    && local.is_some_and(|record| {
                        record
                            .stance
                            .as_deref()
                            .is_none_or(|stance| stance == stance_name)
                    });
                if !applies {
                    context.error(
                        &format!("{path}.replacements"),
                        format!("{} must name a local record of the same kind applicable to {stance_name}", str_repr(replacement)),
                    );
                }
            }
            let surface = Surface {
                exits,
                unlocks,
                ..stance.surface.clone()
            };
            stances.insert(
                stance_name.to_string(),
                Stance {
                    surface,
                    ..stance.clone()
                },
            );
        }
        self.visiting.remove(name);
        let mut policy = rune.policy.clone();
        policy.groups = groups;
        for (kind, items) in records {
            *policy.records_mut(kind) = items;
        }
        let resolved = Rune {
            stances,
            policy,
            kern: KernBlock {
                records: rune.kern.records.clone(),
                inherits: kern_sources,
            },
            ..rune.clone()
        };
        self.resolved.insert(name.to_string(), resolved.clone());
        resolved
    }
}

/// The kind and the id a replacement names its record by, `policy.<kind>.<id>`.
fn parse_replacement(replacement: &str) -> Option<(&'static str, &str)> {
    let (kind, id) = replacement.strip_prefix("policy.")?.split_once('.')?;
    let kind = RECORD_KINDS.iter().find(|known| **known == kind)?;
    Some((kind, id))
}

/// A path that names an entry by its place in a list, `policy.<kind>[<index>]` or `surface.unlocks[<index>]`: the list's path and the index.
fn positional(path: &str) -> Option<(&str, usize)> {
    let (list, index) = path.strip_suffix(']')?.split_once('[')?;
    let index = index.parse().ok()?;
    Some((list, index))
}

/// One entry of a declaration's `exceptions` or `replacements`: the path it names and what it gives for it.
type Named<'a> = (&'a str, &'a Value);

/// Refuses every exception and replacement of one `outgoing:` declaration that names an entry by its place in a list, since an entry added above it would move it to another, and says what to write instead. Whether it refused any.
fn refuse_positions(
    context: &FileContext,
    path: &str,
    (exceptions, replacements): (&[Named<'_>], &[Named<'_>]),
    (source, source_stance): (&Rune, &Stance),
    ligature: &Rune,
) -> bool {
    let stated = |key: &str, written: &str, owner: &Rune| -> bool {
        let Some((list, index)) = positional(written) else {
            return false;
        };
        let instead = if list == "surface.unlocks" {
            let unlock = source_stance.surface.unlocks.get(index);
            match unlock.and_then(|unlock| Some((&unlock.feature, unlock.exit.as_ref()?))) {
                Some((feature, height)) => {
                    format!(
                        "write {list}.{feature}.{height}, which names every {feature} unlock of that exit"
                    )
                }
                None => format!(
                    "{}.{} unlocks no exit there; write {list}.<feature>.<height> for the one you mean",
                    source.name, source_stance.name
                ),
            }
        } else {
            let record = list
                .strip_prefix("policy.")
                .filter(|kind| RECORD_KINDS.contains(kind))
                .and_then(|kind| owner.policy.records(kind).get(index));
            match record.map(|record| &record.id) {
                Some(Some(id)) => format!("write {list}.{id}"),
                Some(None) => {
                    format!(
                        "give that record of {} an id: and write {list}.<id>",
                        owner.name
                    )
                }
                None => format!(
                    "{} has no such record; write {list}.<id> with the id: of the one you mean",
                    owner.name
                ),
            }
        };
        context.error(
            &format!("{path}.{key}"),
            format!("{written} names a record by its place in the list, and a record added above it would move it: {instead}"),
        );
        true
    };
    let mut refused = false;
    for (key, _) in exceptions {
        refused |= stated("exceptions", key, source);
    }
    for (key, replacement) in replacements {
        if !exceptions.iter().any(|(excepted, _)| excepted == key) {
            refused |= stated("replacements", key, source);
        }
        refused |= stated(
            "replacements",
            replacement.as_str().unwrap_or_default(),
            ligature,
        );
    }
    refused
}

/// An exit a ligature stance inherits: its height, the path an exception names it by, and what the stance has to copy from the trailing component where it excepts the exit and is still to join as before, `None` for an exit row with no `toward:`.
struct Kept {
    height: String,
    key: String,
    copied: Option<String>,
}

/// Each state a record asks of the stance's left side, wherever it writes one: a height, `none`, or `live` for any join.
fn entries_named(record: &PolicyRecord) -> Vec<&str> {
    let mut named: Vec<&str> = [&record.when.self_entry, &record.entry]
        .into_iter()
        .flatten()
        .map(String::as_str)
        .collect();
    named.extend(
        [&record.cell, &record.over]
            .into_iter()
            .flatten()
            .filter_map(|pattern| pattern.get("entry"))
            .map(String::as_str),
    );
    named.extend(picked(record, "entry"));
    named
}

/// The value a resolve's `pick:` gives `field`, when it is text.
fn picked<'a>(record: &'a PolicyRecord, field: &str) -> Option<&'a str> {
    let pick = record.pick.as_ref()?;
    pick.iter()
        .find(|(name, _)| name == field)
        .and_then(|(_, value)| value.as_str())
}

/// Whether `stance` can be joined on its left as `entry` asks, by an entry row or an unlock of one.
fn enters(stance: &Stance, entry: &str) -> bool {
    let unlocked = || {
        stance
            .surface
            .unlocks
            .iter()
            .filter_map(|unlock| unlock.entry.as_deref())
    };
    match entry {
        "none" => true,
        "live" => stance.surface.entries.keys().next().is_some() || unlocked().next().is_some(),
        height => {
            stance.surface.entries.get(height).is_some() || unlocked().any(|held| held == height)
        }
    }
}

/// Whether a record applies only after a letter, or only where the stance is joined on its left. The ligature outgoing check settles a stance after each boundary, with nothing joining it there, so it never sees such a record apply. It does see every word position, since a letter after the namer dot is medial or final.
fn waits_for_a_left_letter(record: &PolicyRecord) -> bool {
    record
        .when
        .left
        .as_ref()
        .is_some_and(|left| left.is_token.is_none())
        || entries_named(record).iter().any(|entry| *entry != "none")
}

/// Whether a refuse, prefer or resolve record can take a join from the exit at `height` or give it one: every exit for a refusal that names neither side, for a preference that outranks whatever it does not name, and for a resolve, whose pick stands against every other exit; otherwise the exits it names.
fn moves_exit(record: &PolicyRecord, height: &str) -> bool {
    let exit = |side: &Option<OrderedMap<String>>| {
        side.as_ref()
            .and_then(|pattern| pattern.get("exit"))
            .map(|exit| exit == height)
    };
    match record.kind.as_str() {
        "refuse" => match &record.exit {
            Some(exit) => exit == height,
            None => record.entry.is_none(),
        },
        "prefer" => match (exit(&record.cell), exit(&record.over)) {
            (None, None) => false,
            (Some(cell), Some(over)) => cell || over,
            _ => true,
        },
        _ => true,
    }
}

/// Whether `right`, a condition of `owner`'s on the next letter, is false of `family` whatever follows it, by the rules of `Engine::cond_matches_right` (`engine/kernel-rs/src/engine.rs`) that read the letter's name: its families, its classes and an exception of those alone. An answer that takes more, such as a stroke or a `then:`, is no.
fn rules_out(
    right: &Condition,
    family: &str,
    owner: &Rune,
    classes: &OrderedMap<BTreeSet<String>>,
) -> bool {
    let holds = |klass: &String| {
        classes
            .get(klass)
            .or_else(|| owner.policy.groups.get(klass))
            .map(|members| members.contains(family))
    };
    let excepted = |except: &Condition| {
        let named = Condition {
            family: except.family.clone(),
            klass: except.klass.clone(),
            ..Condition::default()
        };
        *except == named
            && (except.family.is_empty() || except.family.iter().any(|name| name == family))
            && except.klass.iter().all(|klass| holds(klass) == Some(true))
    };
    right.is_token.is_some()
        || (!right.family.is_empty() && !right.family.iter().any(|name| name == family))
        || right.klass.iter().any(|klass| holds(klass) == Some(false))
        || right.except.iter().any(excepted)
}

/// Whether `record` is a resolve of `ligature`'s that only ever narrows the cell of the letter before the ligature. A resolve settles a conflict between a letter's prefer and its follower's, one of them its own rune's and the other that of the rune it is `against:`, and narrows the letter's cell with its `when:` read from the letter (`Engine::apply_resolution`). It narrows the ligature's cell only where the rune it is against is the follower, so never where its `right:` rules that rune out.
fn picks_for_the_letter_before(
    record: &PolicyRecord,
    ligature: &Rune,
    classes: &OrderedMap<BTreeSet<String>>,
) -> bool {
    let (Some((against, _)), Some(right)) = (&record.against, &record.when.right) else {
        return false;
    };
    rules_out(right, against, ligature, classes)
}

/// Refuses each of a ligature's own refuse, prefer and resolve records that can move a join at an exit `stance` inherits from `source`, but only after some letter: the ligature outgoing check would pass it unseen ([`waits_for_a_left_letter`]). It passes over a record that cannot apply to the stance, which names another stance or an entry this one lacks, a resolve that never narrows the ligature's cell ([`picks_for_the_letter_before`]), and one that `replacing` names by its kind and id: that is a declared replacement, and the check puts it in both versions it compares. A stance that excepts the exit answers for its joins itself, so the exit is not in `kept`.
fn refuse_unseen_conditions(
    context: &FileContext,
    classes: &OrderedMap<BTreeSet<String>>,
    rune: &Rune,
    (stance_name, stance): (&str, &Stance),
    source: &str,
    kept: &[Kept],
    replacing: &[(&str, &str)],
) {
    for kind in ["refuse", "prefer", "resolve"] {
        for (index, record) in rune.policy.records(kind).iter().enumerate() {
            let declared = record
                .id
                .as_deref()
                .is_some_and(|id| replacing.contains(&(kind, id)));
            let elsewhere = record
                .stance
                .as_deref()
                .or_else(|| picked(record, "stance"))
                .is_some_and(|name| name != stance_name);
            if declared
                || elsewhere
                || picks_for_the_letter_before(record, rune, classes)
                || !entries_named(record)
                    .iter()
                    .all(|entry| enters(stance, entry))
                || !waits_for_a_left_letter(record)
            {
                continue;
            }
            let moved: Vec<&Kept> = kept
                .iter()
                .filter(|exit| moves_exit(record, &exit.height))
                .collect();
            if moved.is_empty() {
                continue;
            }
            let keys: Vec<&str> = moved.iter().map(|exit| exit.key.as_str()).collect();
            let copied: Vec<&str> = moved
                .iter()
                .filter_map(|exit| exit.copied.as_deref())
                .collect();
            let copy = if copied.is_empty() {
                String::new()
            } else {
                format!(
                    ". The exception also drops what the stance takes from {source} there, so other joins can change unless you copy {}",
                    copied.join(" and ")
                )
            };
            context.error(
                &format!("policy.{kind}[{index}]"),
                format!(
                    "this record can change where {}.{stance_name} joins the next letter depending on the letter before it, and the check that the ligature joins as its last letter does never sees a letter there: condition it on the right alone, or name {} under stances.{stance_name}.outgoing.exceptions with the reason{copy}",
                    rune.name,
                    keys.join(" and ")
                ),
            );
        }
    }
}

/// Ligature outgoing inheritance: each ligature stance takes its trailing component's outgoing records, less the exceptions its `outgoing:` declaration names, and records the trailing stance its kern records come from.
pub fn inherit_ligature_outgoing(
    runes: &OrderedMap<Rune>,
    contexts: &OrderedMap<&FileContext>,
    classes: &OrderedMap<BTreeSet<String>>,
) -> OrderedMap<Rune> {
    let mut state = Inheritance {
        runes,
        contexts,
        classes,
        resolved: OrderedMap::new(),
        visiting: BTreeSet::new(),
    };
    for name in runes.keys() {
        state.inherit(name);
    }
    runes
        .keys()
        .map(|name| {
            (
                name.to_string(),
                state
                    .resolved
                    .get(name)
                    .cloned()
                    .unwrap_or_else(|| runes.get(name).cloned().unwrap_or_default()),
            )
        })
        .collect()
}

fn expanded_left(condition: &Condition, by_trailing: &OrderedMap<Vec<String>>) -> Condition {
    Condition {
        family: expanded_family(&condition.family, by_trailing),
        ..condition.clone()
    }
}

fn expanded_when(when: &When, by_trailing: &OrderedMap<Vec<String>>) -> When {
    When {
        left: when
            .left
            .as_ref()
            .map(|left| expanded_left(left, by_trailing)),
        ..when.clone()
    }
}

/// Every family a `from:` scope or a `when.left` names also matches each modeled ligature that ends in it.
pub fn expand_ligature_lefts(
    mut runes: OrderedMap<Rune>,
    by_trailing: &OrderedMap<Vec<String>>,
) -> OrderedMap<Rune> {
    if by_trailing.is_empty() {
        return runes;
    }
    for (_, rune) in runes.iter_mut() {
        for (_, stance) in rune.stances.iter_mut() {
            for (_, row) in stance.surface.entries.iter_mut() {
                row.scope = row
                    .scope
                    .iter()
                    .map(|condition| expanded_left(condition, by_trailing))
                    .collect();
            }
            for unlock in &mut stance.surface.unlocks {
                unlock.when = unlock
                    .when
                    .as_ref()
                    .map(|when| expanded_when(when, by_trailing));
            }
        }
        for kind in ["refuse", "prefer", "extend", "contract", "resolve"] {
            for record in rune.policy.records_mut(kind) {
                record.when = expanded_when(&record.when, by_trailing);
            }
        }
    }
    runes
}
