//! The kern records' reference checks ([`check_kern`], [`check_follower`]) and the registry's kern glyphs and kern groups, read from the glyph file they are drawn in ([`load_kern_glyphs`]).

use std::collections::BTreeSet;

use crate::load::{FileContext, Issues, SpecLoadError, follower};
use crate::model::*;
use crate::ordered::OrderedMap;
use crate::pyvalue::{Value, str_repr};
use crate::raw::{get, items};
use crate::schema::{Checker, Schema};

pub const KERN_GROUPS_KEY: &str = "kern_groups";
const KERN_GLYPH_KEYS: [&str; 4] = ["bitmap", "y_offset", "kern", "kerning"];
const NAMER_DOT_GLYPHS: [&str; 2] = ["periodcentered", "periodcentered.lowered"];

fn joined_or_none(names: &BTreeSet<String>) -> String {
    if names.is_empty() {
        "none".to_string()
    } else {
        names.iter().cloned().collect::<Vec<_>>().join(", ")
    }
}

/// Checks every rune's kern records against what the store holds, each follower through [`check_follower`].
pub fn check_kern(
    runes: &OrderedMap<Rune>,
    contexts: &OrderedMap<&FileContext>,
    classes: &OrderedMap<BTreeSet<String>>,
    kern_glyphs: &BTreeSet<String>,
) {
    let all: BTreeSet<String> = runes.keys().map(str::to_string).collect();
    for (name, rune) in runes.iter() {
        let context = *contexts.get(name).expect("every rune has a context");
        for (index, record) in rune.kern.records.iter().enumerate() {
            let path = format!("kern[{index}]");
            if let Some(stance) = &record.stance
                && !rune.stances.contains_key(stance)
            {
                context.error(
                    &format!("{path}.stance"),
                    format!(
                        "kern record names unknown stance {} of {name}",
                        str_repr(stance)
                    ),
                );
            }
            if let Some(bitmap) = &record.bitmap
                && record
                    .stance
                    .as_ref()
                    .is_none_or(|stance| rune.stances.contains_key(stance))
            {
                let bound = match &record.stance {
                    Some(stance) => rune
                        .stances
                        .get(stance)
                        .is_some_and(|stance| stance.bitmaps.contains_key(bitmap)),
                    None => rune
                        .stances
                        .values()
                        .any(|stance| stance.bitmaps.contains_key(bitmap)),
                };
                if !bound {
                    let owner = record
                        .stance
                        .as_ref()
                        .map_or_else(String::new, |stance| format!(".{stance}"));
                    context.error(
                        &format!("{path}.bitmap"),
                        format!(
                            "bitmap {} is not a bound drawing of {name}{owner}: name a bitmaps: sibling or a padded-left-N copy a pad_left record makes",
                            str_repr(bitmap)
                        ),
                    );
                }
            }
            check_follower(
                &record.right,
                &format!("{path}.right"),
                rune,
                runes,
                classes,
                context,
                &all,
                kern_glyphs,
            );
        }
    }
}

/// Checks what one kern record's follower names against what the store holds.
#[allow(clippy::too_many_arguments)]
pub fn check_follower(
    follower: &KernFollower,
    path: &str,
    rune: &Rune,
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
    context: &FileContext,
    parent: &BTreeSet<String>,
    kern_glyphs: &BTreeSet<String>,
) {
    if !follower.glyph.is_empty() {
        for glyph in &follower.glyph {
            if !kern_glyphs.contains(glyph) {
                context.error(
                    &format!("{path}.glyph"),
                    format!(
                        "kern follower {} is not one of the registry's kern_glyphs; a kern record names a punctuation mark only once the registry lists it",
                        str_repr(glyph)
                    ),
                );
            }
        }
        let beside: Vec<&str> = [
            ("family", !follower.family.is_empty()),
            (
                "class",
                follower
                    .klass
                    .as_deref()
                    .is_some_and(|klass| !klass.is_empty()),
            ),
            (
                "stance",
                follower
                    .stance
                    .as_deref()
                    .is_some_and(|stance| !stance.is_empty()),
            ),
            (
                "exit",
                follower
                    .exit
                    .as_deref()
                    .is_some_and(|exit| !exit.is_empty()),
            ),
            (
                "bitmap",
                follower
                    .bitmap
                    .as_deref()
                    .is_some_and(|bitmap| !bitmap.is_empty()),
            ),
            ("except", !follower.except.is_empty()),
        ]
        .into_iter()
        .filter(|(_, set)| *set)
        .map(|(key, _)| key)
        .collect();
        if !beside.is_empty() {
            context.error(
                path,
                format!(
                    "`glyph` stands alone in a kern follower, and this one also sets {}: a punctuation mark has one shape, and a record that kerns letters too is a second record",
                    beside.join(", ")
                ),
            );
        }
        return;
    }
    let mut followers = parent.clone();
    if !follower.family.is_empty() {
        for family in &follower.family {
            if !runes.contains_key(family) {
                context.error(
                    &format!("{path}.family"),
                    format!(
                        "kern follower {} has no rune file; a kern record names only loaded runes",
                        str_repr(family)
                    ),
                );
            }
        }
        followers = follower
            .family
            .iter()
            .filter(|family| runes.contains_key(family))
            .cloned()
            .collect();
    }
    if let Some(klass) = &follower.klass {
        let members = classes.get(klass).or_else(|| rune.policy.groups.get(klass));
        let members = match members {
            Some(members) => {
                refuse_families_outside_a_class(
                    &followers, follower, klass, members, path, context,
                );
                members.clone()
            }
            None => {
                context.error(
                    &format!("{path}.class"),
                    format!("unknown class {}; not a registry predicate class and not a rune-local group of this rune", str_repr(klass)),
                );
                BTreeSet::new()
            }
        };
        let base: BTreeSet<String> = if follower.family.is_empty() {
            runes.keys().map(str::to_string).collect()
        } else {
            followers.clone()
        };
        followers = base.intersection(&members).cloned().collect();
    }
    if let Some(stance) = &follower.stance
        && !followers.iter().any(|name| {
            runes
                .get(name)
                .is_some_and(|rune| rune.stances.contains_key(stance))
        })
    {
        context.error(
            &format!("{path}.stance"),
            format!(
                "no follower this record names ({}) has a stance {}",
                joined_or_none(&followers),
                str_repr(stance)
            ),
        );
    }
    if let Some(bitmap) = &follower.bitmap {
        let bound = followers
            .iter()
            .filter_map(|name| runes.get(name))
            .any(|rune| {
                rune.stances
                    .iter()
                    .filter(|(name, _)| {
                        follower
                            .stance
                            .as_deref()
                            .is_none_or(|stance| stance == *name)
                    })
                    .any(|(_, stance)| stance.bitmaps.contains_key(bitmap))
            });
        if !bound {
            context.error(
                &format!("{path}.bitmap"),
                format!(
                    "bitmap {} is not a bound drawing of any follower this record names ({})",
                    str_repr(bitmap),
                    joined_or_none(&followers)
                ),
            );
        }
    }
    for (index, atom) in follower.except.iter().enumerate() {
        check_follower(
            atom,
            &format!("{path}.except[{index}]"),
            rune,
            runes,
            classes,
            context,
            &followers,
            &BTreeSet::new(),
        );
    }
}

/// Refuses each family a follower names beside a `class` that does not hold it: a follower must be in both, so the family adds nothing and the record or exception does not say what it seems to. `followers` is the loaded families the follower names; one with no rune file has its own error.
fn refuse_families_outside_a_class(
    followers: &BTreeSet<String>,
    follower: &KernFollower,
    klass: &str,
    members: &BTreeSet<String>,
    path: &str,
    context: &FileContext,
) {
    for family in &follower.family {
        if followers.contains(family) && !members.contains(family) {
            context.error(
                &format!("{path}.family"),
                format!(
                    "kern follower {} is not in the class {} beside it, and a follower must be in both: take it out, or name it in a record of its own",
                    str_repr(family),
                    str_repr(klass)
                ),
            );
        }
    }
}

/// `kern_glyph_key(glyphs, name)`: the key of the record a kern glyph is drawn from, `<name>.prop` before `name`.
fn kern_glyph_key(glyphs: &crate::pyvalue::Dict, name: &str) -> Option<String> {
    [format!("{name}.prop"), name.to_string()]
        .into_iter()
        .find(|key| glyphs.contains(key))
}

/// The registry's kern glyphs, each read from its record in the glyph file with its kern list, and the file's kern groups.
#[allow(clippy::too_many_arguments)]
pub fn load_kern_glyphs(
    names: &[String],
    glyphs_path: &str,
    root: Option<&str>,
    registry_context: &FileContext,
    issues: &Issues,
    rune_schema: &Schema,
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
) -> Result<(OrderedMap<KernGlyph>, OrderedMap<KernGroup>), SpecLoadError> {
    let mut seen: BTreeSet<String> = BTreeSet::new();
    for (index, name) in names.iter().enumerate() {
        let path = format!("kern_glyphs[{index}]");
        if seen.contains(name) {
            registry_context.error(&path, format!("lists {} twice", str_repr(name)));
        }
        seen.insert(name.clone());
        if runes.contains_key(name) {
            registry_context.error(
                &path,
                format!(
                    "{} is a rune; a kern record names a rune with `family:`, not as a kern glyph",
                    str_repr(name)
                ),
            );
        }
    }
    let dots: Vec<&str> = NAMER_DOT_GLYPHS
        .iter()
        .copied()
        .filter(|dot| seen.contains(*dot))
        .collect();
    if !dots.is_empty() && dots.len() != NAMER_DOT_GLYPHS.len() {
        let missing: Vec<&str> = NAMER_DOT_GLYPHS
            .iter()
            .copied()
            .filter(|dot| !dots.contains(dot))
            .collect();
        registry_context.error(
            "kern_glyphs",
            format!(
                "lists {} without {}; the font draws the namer dot as either glyph, so the two are kern glyphs together or not at all",
                dots.join(", "),
                missing.join(", ")
            ),
        );
    }
    if names.is_empty() {
        return Ok((OrderedMap::new(), OrderedMap::new()));
    }
    if !std::path::Path::new(glyphs_path).is_file() {
        registry_context.error(
            "kern_glyphs",
            format!("lists kern glyphs, but the glyph file they are drawn in, {glyphs_path}, does not exist"),
        );
        return Ok((OrderedMap::new(), OrderedMap::new()));
    }
    let context = FileContext::open(glyphs_path, root, issues)?;
    let Some(Value::Dict(glyphs)) = get(&context.data, "glyphs") else {
        if !context.unreadable {
            context.error(
                "",
                "the file the kern glyphs are drawn in must hold a `glyphs:` mapping",
            );
        }
        return Ok((OrderedMap::new(), OrderedMap::new()));
    };
    let checker = rune_schema.for_definition("glyphKernBlock")?;
    let keys: Vec<(String, Option<String>)> = seen
        .iter()
        .map(|name| (name.clone(), kern_glyph_key(glyphs, name)))
        .collect();
    let owners: BTreeSet<&String> = keys.iter().filter_map(|(_, key)| key.as_ref()).collect();
    for (key, definition) in glyphs.iter() {
        let key_text = key.py_str();
        if matches!(definition, Value::Dict(_))
            && crate::raw::has(definition, "kern")
            && !owners.contains(&key_text)
        {
            let taken = owners.contains(&format!("{key_text}.prop"));
            let message = if taken {
                format!(
                    "the proportional fonts draw {} from its `.prop` record, so its `kern:` list goes there",
                    key.repr()
                )
            } else {
                format!(
                    "{} carries a `kern:` list, but the registry's kern_glyphs does not list it",
                    key.repr()
                )
            };
            context.error(&format!("glyphs.{key_text}.kern"), message);
        }
    }
    let mut kern_glyphs: OrderedMap<KernGlyph> = OrderedMap::new();
    for (index, name) in names.iter().enumerate() {
        if kern_glyphs.contains_key(name) || runes.contains_key(name) {
            continue;
        }
        let key = keys
            .iter()
            .find(|(known, _)| known == name)
            .and_then(|(_, key)| key.clone());
        let Some(key) = key else {
            registry_context.error(
                &format!("kern_glyphs[{index}]"),
                format!(
                    "{} is no glyph of {}; a kern glyph is a punctuation mark drawn there",
                    str_repr(name),
                    context.file
                ),
            );
            continue;
        };
        let definition = glyphs.get(&key).expect("the key names a record");
        let where_ = format!("glyphs.{key}");
        let rows = get(definition, "bitmap");
        let stray = rows
            .and_then(Value::as_list)
            .into_iter()
            .flatten()
            .enumerate()
            .find_map(|(index, row)| {
                let row = row.as_str()?;
                let stray = row.chars().find(|ch| !matches!(ch, '#' | ' '))?;
                Some((index, row, stray))
            });
        if let Some((index, row, stray)) = stray {
            context.error(
                &format!("{where_}.bitmap[{index}]"),
                format!(
                    "the kern glyph {} has {} in its row {}, where a pixel is `#` for ink or a space for blank",
                    str_repr(name),
                    str_repr(&stray.to_string()),
                    str_repr(row)
                ),
            );
            continue;
        }
        let drawn = match rows {
            Some(Value::List(rows)) => {
                let texts: Option<Vec<&str>> = rows.iter().map(Value::as_str).collect();
                texts.filter(|texts| {
                    let widths: BTreeSet<usize> =
                        texts.iter().map(|row| row.chars().count()).collect();
                    !texts.is_empty()
                        && widths.len() == 1
                        && texts.iter().any(|row| row.contains('#'))
                })
            }
            _ => None,
        };
        let Some(rows) = drawn else {
            context.error(
                &where_,
                format!(
                    "the kern glyph {} needs a drawing: bitmap rows of one width with ink",
                    str_repr(name)
                ),
            );
            continue;
        };
        let mut extra: Vec<String> = definition
            .as_dict()
            .into_iter()
            .flat_map(|dict| dict.keys())
            .map(Value::py_str)
            .filter(|key| !KERN_GLYPH_KEYS.contains(&key.as_str()))
            .collect();
        extra.sort();
        extra.dedup();
        if !extra.is_empty() {
            context.error(
                &where_,
                format!(
                    "the kern glyph {} carries {}; a kern glyph takes its advance and its ink position from its drawing alone",
                    str_repr(name),
                    extra.join(", ")
                ),
            );
            continue;
        }
        let stem = name.split('.').next().unwrap_or(name);
        let tightened = stem.starts_with("qs") || stem.starts_with("uniE6");
        let advance = rows[0].chars().count() as i64 + 2 - if tightened { 1 } else { 0 };
        let record = GlyphRecord {
            name: name.clone(),
            bitmap: rows.iter().map(|row| row.to_string()).collect(),
            y_offset: get(definition, "y_offset")
                .cloned()
                .unwrap_or(Value::int(0)),
            advance_width: advance,
            provenance: format!("{}:{where_}", context.file),
        };
        let records = glyph_kern_records(
            get(definition, "kern")
                .filter(|kern| kern.truthy())
                .unwrap_or(&Value::List(Vec::new())),
            &format!("{where_}.kern"),
            name,
            &checker,
            &context,
            runes,
            classes,
            &seen,
        );
        kern_glyphs.insert(
            name.clone(),
            KernGlyph {
                name: name.clone(),
                record,
                kern: KernBlock {
                    records,
                    inherits: OrderedMap::new(),
                },
            },
        );
    }
    let groups = load_kern_groups(
        get(&context.data, KERN_GROUPS_KEY),
        &kern_glyphs,
        &seen,
        glyphs,
        rune_schema,
        &context,
        runes,
        classes,
    )?;
    Ok((kern_glyphs, groups))
}

/// One kern glyph's or kern group's kern list, each record checked against the rune schema's kern record and the store.
#[allow(clippy::too_many_arguments)]
fn glyph_kern_records(
    raw_records: &Value,
    where_: &str,
    owner_name: &str,
    checker: &Checker<'_>,
    context: &FileContext,
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
    kern_glyphs: &BTreeSet<String>,
) -> Vec<KernRecord> {
    let problems = checker.check(raw_records);
    for (problem_path, message) in &problems {
        let joiner = if problem_path.starts_with('[') || problem_path.is_empty() {
            ""
        } else {
            "."
        };
        context.error(&format!("{where_}{joiner}{problem_path}"), message.clone());
    }
    let Value::List(raw_records) = raw_records else {
        return Vec::new();
    };
    if !problems.is_empty() {
        return Vec::new();
    }
    let owner = Rune {
        name: owner_name.to_string(),
        ..Rune::default()
    };
    let all: BTreeSet<String> = runes.keys().map(str::to_string).collect();
    let mut records = Vec::new();
    for (record_index, item) in raw_records.iter().enumerate() {
        let record_path = format!("{where_}[{record_index}]");
        let right = follower(get(item, "right").unwrap_or(&Value::None));
        check_follower(
            &right,
            &format!("{record_path}.right"),
            &owner,
            runes,
            classes,
            context,
            &all,
            kern_glyphs,
        );
        records.push(KernRecord {
            rune: owner_name.to_string(),
            right,
            by: match get(item, "by") {
                Some(Value::Int(int)) => *int,
                _ => 0,
            },
            stance: None,
            entry: None,
            bitmap: None,
            why: crate::raw::text(get(item, "why")).map(str::to_string),
            provenance: Some(context.provenance(record_path)),
        });
    }
    records
}

/// The glyph file's kern groups, each with its members and its kern list.
#[allow(clippy::too_many_arguments)]
fn load_kern_groups(
    raw: Option<&Value>,
    kern_glyphs: &OrderedMap<KernGlyph>,
    listed: &BTreeSet<String>,
    glyph_keys: &crate::pyvalue::Dict,
    rune_schema: &Schema,
    context: &FileContext,
    runes: &OrderedMap<Rune>,
    classes: &OrderedMap<BTreeSet<String>>,
) -> Result<OrderedMap<KernGroup>, SpecLoadError> {
    let Some(raw) = raw.filter(|raw| !raw.is_none()) else {
        return Ok(OrderedMap::new());
    };
    let problems = rune_schema.for_definition("glyphKernGroups")?.check(raw);
    for (problem_path, message) in &problems {
        let joiner = if problem_path.is_empty() { "" } else { "." };
        context.error(
            &format!("{KERN_GROUPS_KEY}{joiner}{problem_path}"),
            message.clone(),
        );
    }
    if !problems.is_empty() || !matches!(raw, Value::Dict(_)) {
        return Ok(OrderedMap::new());
    }
    let checker = rune_schema.for_definition("glyphKernBlock")?;
    let mut groups: OrderedMap<KernGroup> = OrderedMap::new();
    for (name, definition) in items(Some(raw)) {
        let where_ = format!("{KERN_GROUPS_KEY}.{name}");
        if glyph_keys.contains(name) {
            context.error(
                &where_,
                format!(
                    "{} is a glyph of this file; name the group something else",
                    str_repr(name)
                ),
            );
            continue;
        }
        let key = if crate::raw::has(definition, "glyphs") {
            "glyphs"
        } else {
            "except"
        };
        let named = crate::raw::as_tuple(get(definition, key));
        let unknown: Vec<String> = named
            .iter()
            .filter(|glyph| !listed.contains(*glyph))
            .map(|glyph| str_repr(glyph))
            .collect();
        if !unknown.is_empty() {
            context.error(
                &format!("{where_}.{key}"),
                format!("names {}, which the registry's kern_glyphs does not list; a kern group holds kern glyphs", unknown.join(", ")),
            );
            continue;
        }
        let members: Vec<String> = kern_glyphs
            .keys()
            .filter(|glyph| named.iter().any(|named| named == glyph) == (key == "glyphs"))
            .map(str::to_string)
            .collect();
        if members.is_empty() && named.iter().all(|glyph| kern_glyphs.contains_key(glyph)) {
            context.error(
                &format!("{where_}.{key}"),
                "leaves the group no kern glyph to hold",
            );
            continue;
        }
        let records = glyph_kern_records(
            get(definition, "kern")
                .filter(|kern| kern.truthy())
                .unwrap_or(&Value::List(Vec::new())),
            &format!("{where_}.kern"),
            name,
            &checker,
            context,
            runes,
            classes,
            listed,
        );
        groups.insert(
            name.to_string(),
            KernGroup {
                name: name.to_string(),
                glyphs: members,
                kern: KernBlock {
                    records,
                    inherits: OrderedMap::new(),
                },
            },
        );
    }
    let entries: Vec<(&str, &KernGroup)> = groups.iter().collect();
    for (position, (first_name, first)) in entries.iter().enumerate() {
        for (second_name, second) in &entries[position + 1..] {
            let one: BTreeSet<&String> = first.glyphs.iter().collect();
            let other: BTreeSet<&String> = second.glyphs.iter().collect();
            let shared: Vec<&str> = one
                .intersection(&other)
                .map(|glyph| glyph.as_str())
                .collect();
            let nested =
                (one.is_subset(&other) && one != other) || (other.is_subset(&one) && one != other);
            if !shared.is_empty() && !nested {
                context.error(
                    &format!("{KERN_GROUPS_KEY}.{second_name}"),
                    format!(
                        "shares {} with the group {}, and neither group's marks lie strictly inside the other's; a mark reads its groups from the narrowest out, so two groups that share a mark nest",
                        shared.join(", "),
                        str_repr(first_name)
                    ),
                );
            }
        }
    }
    Ok(groups)
}
