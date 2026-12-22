//! The kern inventory's shape check, the authority on the document's shape: every way a parsed `kern-inventory.json` breaks the shape `ams_kernel::kern_document`'s **The document.** lays out, in a fixed order and fixed words (`tests/fixtures/kern-inventory/shapes.json` records them for a broken document of each kind), so [`crate::kern_inventory`] refuses a document it would not write. The shape holds every field the position check reads (`texts` in `engine/sweep-rs/src/check_inventory.rs`: each text's `config`, `notation`, `x`, `zwnj`, `glyphs` and `cp`, each glyph's name and rune, each configuration's name), so a document that check cannot read is never kept, and the next build writes it anew. It reads the parsed JSON with Python's types and equality: an integer is an `int` and so is a boolean (`isinstance(True, int)`), an index is an integer that is no boolean, two values are equal as Python compares them (a number with a number of equal value, a boolean as 0 or 1), and a value tested for truth is true as Python's is.
//!
//! An entry the check cannot read further (a list item that is no object where it reads an object's key, a value that is not a list where it reads a list's items, a list where it reads a set's member) is named as broken, in the words of the error for that entry's check. A value it quotes is written as Python's `repr` writes it ([`repr_value`]), but a float with an exponent, which it writes as Rust's `Debug` does (`1e16`, where `repr` writes `1e+16`). The crate's own documents raise none of these: the checks matter for a document the crate could write wrong.

use serde_json::Value;

use crate::pyjson::repr_text;

/// The document's format, `kern_inventory.INVENTORY_FORMAT`.
pub const INVENTORY_FORMAT: &str = ams_kernel::kern_document::INVENTORY_FORMAT;
/// The reaches a facing pair's `reach` names: a break mid-word, a break across a ZWNJ, and a break under the overlay (the kernel's `kern_ladder::reach_name`).
pub const REACHES: [&str; 3] = ["word", "zwnj", "ss10"];
const LISTS: [&str; 8] = [
    "configs",
    "runes",
    "glyphs",
    "sides",
    "pairs",
    "joined",
    "texts",
    "rune_pairs",
];

/// `value.get(key)` for an object, and `None` for anything else.
fn get<'v>(value: Option<&'v Value>, key: &str) -> Option<&'v Value> {
    value
        .and_then(Value::as_object)
        .and_then(|map| map.get(key))
}

/// The integer a value is to Python, a boolean as 0 or 1, or `None` for any other value.
fn integer(value: Option<&Value>) -> Option<i128> {
    match value? {
        Value::Bool(flag) => Some(i128::from(*flag)),
        Value::Number(number) => number
            .as_i64()
            .map(i128::from)
            .or_else(|| number.as_u64().map(i128::from)),
        _ => None,
    }
}

/// `isinstance(value, int)`.
fn is_int(value: Option<&Value>) -> bool {
    integer(value).is_some()
}

/// `isinstance(value, int) and not isinstance(value, bool) and 0 <= value < count`.
fn index_of(value: Option<&Value>, count: usize) -> Option<usize> {
    match value? {
        Value::Number(_) => integer(value)
            .and_then(|found| usize::try_from(found).ok())
            .filter(|found| *found < count),
        _ => None,
    }
}

/// A Unicode scalar value, as the position check reads a text's `cp`.
fn is_code_point(value: &Value) -> bool {
    value
        .as_u64()
        .and_then(|point| u32::try_from(point).ok())
        .is_some_and(|point| char::from_u32(point).is_some())
}

fn is_str(value: Option<&Value>) -> bool {
    matches!(value, Some(Value::String(_)))
}

fn list(value: Option<&Value>) -> Option<&Vec<Value>> {
    value.and_then(Value::as_array)
}

/// The value tested for truth, as Python tests it; an absent value is `None`, which is false.
fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(flag)) => *flag,
        Some(Value::Number(number)) => number.as_f64().is_some_and(|found| found != 0.0),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

/// The items Python iterates a value as: a list's items, an object's keys and a string's characters, each as a string; `None` for a value Python cannot iterate.
fn items(value: &Value) -> Option<Vec<Value>> {
    match value {
        Value::Array(items) => Some(items.clone()),
        Value::Object(map) => Some(map.keys().cloned().map(Value::String).collect()),
        Value::String(text) => Some(
            text.chars()
                .map(|character| Value::String(character.to_string()))
                .collect(),
        ),
        _ => None,
    }
}

/// Whether two values are equal as Python compares them.
fn py_eq(left: Option<&Value>, right: Option<&Value>) -> bool {
    let (left, right) = (left.unwrap_or(&Value::Null), right.unwrap_or(&Value::Null));
    match (left, right) {
        (Value::Null, Value::Null) => true,
        (Value::String(one), Value::String(other)) => one == other,
        (Value::Array(one), Value::Array(other)) => {
            one.len() == other.len()
                && one
                    .iter()
                    .zip(other)
                    .all(|(one, other)| py_eq(Some(one), Some(other)))
        }
        (Value::Object(one), Value::Object(other)) => {
            one.len() == other.len()
                && one.iter().all(|(key, value)| {
                    other.contains_key(key) && py_eq(Some(value), other.get(key))
                })
        }
        (Value::Bool(_) | Value::Number(_), Value::Bool(_) | Value::Number(_)) => {
            match (integer(Some(left)), integer(Some(right))) {
                (Some(one), Some(other)) => one == other,
                _ => {
                    let float = |value: &Value| match value {
                        Value::Bool(flag) => Some(f64::from(u8::from(*flag))),
                        Value::Number(number) => number.as_f64(),
                        _ => None,
                    };
                    float(left) == float(right)
                }
            }
        }
        _ => false,
    }
}

fn equals_int(value: Option<&Value>, wanted: i64) -> bool {
    py_eq(value, Some(&Value::from(wanted)))
}

/// `repr` of a parsed JSON value as Python writes it, as the module docstring says.
pub fn repr_value(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_owned(),
        Some(Value::Bool(true)) => "True".to_owned(),
        Some(Value::Bool(false)) => "False".to_owned(),
        Some(Value::Number(number)) => match (number.as_i64(), number.as_u64(), number.as_f64()) {
            (Some(found), _, _) => found.to_string(),
            (None, Some(found), _) => found.to_string(),
            (None, None, Some(found)) if found.fract() == 0.0 && found.abs() < 1e16 => {
                format!("{found:.1}")
            }
            (None, None, Some(found)) => format!("{found:?}"),
            _ => number.to_string(),
        },
        Some(Value::String(text)) => repr_text(text),
        Some(Value::Array(items)) => format!(
            "[{}]",
            items
                .iter()
                .map(|item| repr_value(Some(item)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        Some(Value::Object(map)) => format!(
            "{{{}}}",
            map.iter()
                .map(|(key, value)| format!("{}: {}", repr_text(key), repr_value(Some(value))))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// The document's lists, by key.
struct Lists<'d> {
    lists: Vec<&'d [Value]>,
}

impl<'d> Lists<'d> {
    fn of(&self, key: &str) -> &'d [Value] {
        let at = LISTS
            .iter()
            .position(|known| *known == key)
            .expect("a list the document holds");
        self.lists[at]
    }

    fn count(&self, key: &str) -> usize {
        self.of(key).len()
    }

    fn index(&self, value: Option<&Value>, key: &str) -> Option<usize> {
        index_of(value, self.count(key))
    }

    fn entry(&self, key: &str, at: usize) -> Option<&'d Value> {
        self.of(key).get(at)
    }
}

/// Every way `document` breaks the inventory's shape, in the order and words the module docstring says; an empty list means the document holds.
pub fn check_document(document: &Value) -> Vec<String> {
    let mut errors: Vec<String> = Vec::new();
    if !document.is_object() {
        return vec!["the inventory is not a JSON object".to_owned()];
    }
    let top = Some(document);
    let format = get(top, "format");
    if !py_eq(format, Some(&Value::from(INVENTORY_FORMAT))) {
        errors.push(format!(
            "format is {}, not {}",
            repr_value(format),
            repr_text(INVENTORY_FORMAT)
        ));
    }
    let stamp = get(top, "stamp");
    if !stamp.is_some_and(Value::is_object)
        || !["tables", "manual"]
            .iter()
            .all(|key| is_str(get(stamp, key)))
    {
        errors.push("stamp must name the tables and the Manual pages".to_owned());
    }
    if !is_int(get(top, "ink_x")) {
        errors.push("ink_x must be an integer".to_owned());
    }
    let mut lists: Vec<&[Value]> = Vec::with_capacity(LISTS.len());
    for key in LISTS {
        match list(get(top, key)) {
            Some(items) => lists.push(items),
            None => {
                errors.push(format!("{key} must be a list"));
                lists.push(&[]);
            }
        }
    }
    if !errors.is_empty() {
        return errors;
    }
    let lists = Lists { lists };
    check_configs(&lists, &mut errors);
    check_runes(&lists, &mut errors);
    check_glyphs(&lists, &mut errors);
    check_sides(&lists, &mut errors);
    check_pairs(&lists, &mut errors);
    check_joined(&lists, &mut errors);
    check_texts(&lists, &mut errors);
    check_rune_pairs(&lists, &mut errors);
    errors
}

fn check_configs(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, config) in lists.of("configs").iter().enumerate() {
        if !config.is_string() {
            errors.push(format!("configs[{number}] must be a configuration's name"));
        }
    }
}

fn check_runes(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, rune) in lists.of("runes").iter().enumerate() {
        let rune = Some(rune);
        let glyph_ok = match rune.and_then(Value::as_object) {
            Some(map) => map.get("glyph").is_none_or(Value::is_boolean),
            None => false,
        };
        if !glyph_ok || !is_str(get(rune, "name")) || !is_str(get(rune, "label")) {
            errors.push(format!(
                "runes[{number}] must have a name and a label, and `glyph` true or absent"
            ));
        }
    }
}

fn check_glyphs(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, glyph) in lists.of("glyphs").iter().enumerate() {
        if !glyph.is_object() {
            errors.push(format!("glyphs[{number}] is not an object"));
            continue;
        }
        let glyph = Some(glyph);
        if !is_str(get(glyph, "name")) {
            errors.push(format!("glyphs[{number}] must have a name"));
        }
        if lists.index(get(glyph, "rune"), "runes").is_none() {
            errors.push(format!("glyphs[{number}] names no rune"));
        }
        let rows_ok = list(get(glyph, "rows")).is_some_and(|rows| {
            rows.iter().all(|row| {
                row.as_str()
                    .is_some_and(|row| row.chars().all(|character| matches!(character, '#' | ' ')))
            })
        });
        if !rows_ok {
            errors.push(format!(
                "glyphs[{number}].rows must be strings of `#` and blanks"
            ));
        }
        if !is_int(get(glyph, "y")) || !is_int(get(glyph, "adv")) {
            errors.push(format!("glyphs[{number}] must have an integer y and adv"));
        }
    }
}

fn faces(value: Option<&Value>, facing: &str) -> bool {
    py_eq(get(value, "facing"), Some(&Value::from(facing)))
}

fn check_sides(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, side) in lists.of("sides").iter().enumerate() {
        let side = Some(side);
        if !side.is_some_and(Value::is_object)
            || !(faces(side, "leading") || faces(side, "following"))
        {
            errors.push(format!("sides[{number}] must face leading or following"));
            continue;
        }
        if lists.index(get(side, "rune"), "runes").is_none() {
            errors.push(format!("sides[{number}] names no rune"));
        }
        let cells = get(side, "cells");
        let named = if truthy(cells) {
            cells.and_then(items).is_some_and(|cells| {
                cells
                    .iter()
                    .all(|cell| lists.index(Some(cell), "glyphs").is_some())
            })
        } else {
            false
        };
        if !named {
            errors.push(format!("sides[{number}].cells must name glyphs"));
        }
    }
}

/// `check_witness`: that an entry's member is two glyphs, and that its witness text holds it at its gap, a facing pair `owner` at a break or -1 at a joined group's join.
fn check_witness(
    lists: &Lists<'_>,
    errors: &mut Vec<String>,
    place: &str,
    item: Option<&Value>,
    join: bool,
    owner: usize,
) {
    let member = get(item, "member");
    let member_list = list(member);
    if !member_list.is_some_and(|member| {
        member.len() == 2
            && member
                .iter()
                .all(|cell| lists.index(Some(cell), "glyphs").is_some())
    }) {
        errors.push(format!("{place}.member must name two glyphs"));
    }
    let (witness, at) = (get(item, "witness"), get(item, "at"));
    if witness.is_none_or(Value::is_null) {
        if !at.is_none_or(Value::is_null) {
            errors.push(format!("{place} has a gap but no witness text"));
        }
        return;
    }
    let Some(witness) = lists.index(witness, "texts") else {
        errors.push(format!("{place}.witness names no text"));
        return;
    };
    let text = lists.entry("texts", witness);
    let gaps = list(get(text, "gaps"));
    let gap = integer(at);
    let Some((gaps, gap)) = gaps.zip(gap).and_then(|(gaps, gap)| {
        usize::try_from(gap)
            .ok()
            .filter(|gap| *gap < gaps.len())
            .map(|gap| (gaps, gap))
    }) else {
        errors.push(format!("{place}.at is no gap of its witness"));
        return;
    };
    let wanted = if join {
        -1
    } else {
        i64::try_from(owner).unwrap_or(i64::MAX)
    };
    if !equals_int(gaps.get(gap), wanted) {
        errors.push(format!(
            "{place}'s witness does not hold it at gap {}",
            repr_value(at)
        ));
    }
    if let (Some(member), Some(glyphs)) = (member_list, list(get(text, "glyphs"))) {
        let slice: Vec<Value> = glyphs.iter().skip(gap).take(2).cloned().collect();
        if !py_eq(
            Some(&Value::Array(slice)),
            Some(&Value::Array(member.clone())),
        ) {
            errors.push(format!(
                "{place}.member is not the two glyphs at its witness's gap"
            ));
        }
    }
}

fn check_pairs(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, pair) in lists.of("pairs").iter().enumerate() {
        let place = format!("pairs[{number}]");
        if !pair.is_object() {
            errors.push(format!("{place} is not an object"));
            continue;
        }
        let pair = Some(pair);
        let side_facing = |key: &str, facing: &str| {
            lists
                .index(get(pair, key), "sides")
                .is_some_and(|side| faces(lists.entry("sides", side), facing))
        };
        if !side_facing("lead", "leading") {
            errors.push(format!("{place}.lead names no leading side"));
        }
        if !side_facing("follow", "following") {
            errors.push(format!("{place}.follow names no following side"));
        }
        let configs = get(pair, "configs");
        // A pair only combinations of the stylistic sets reach names the one its witness settles under, and with no witness it has none to name.
        let unwitnessed = get(pair, "witness").is_some_and(Value::is_null);
        let configs_ok = configs.and_then(items).is_some_and(|configs| {
            (unwitnessed || !configs.is_empty())
                && configs
                    .iter()
                    .all(|config| lists.index(Some(config), "configs").is_some())
        });
        if !configs_ok {
            errors.push(format!("{place}.configs must name configurations"));
        }
        let reach = get(pair, "reach");
        let reach_ok = truthy(reach)
            && list(reach).is_some_and(|reach| {
                reach
                    .iter()
                    .all(|item| item.as_str().is_some_and(|name| REACHES.contains(&name)))
            });
        if !reach_ok {
            errors.push(format!(
                "{place}.reach must be some of {}",
                REACHES.join(", ")
            ));
        }
        if integer(get(pair, "members")).is_none_or(|members| members < 1) {
            errors.push(format!("{place}.members must count at least one member"));
        }
        check_witness(lists, errors, &place, pair, false, number);
        if let Some(drawings) = get(pair, "drawings") {
            let mixed = ["lead", "follow"].iter().any(|key| {
                lists
                    .index(get(pair, key), "sides")
                    .is_some_and(|side| truthy(get(lists.entry("sides", side), "mixed")))
            });
            if !mixed {
                errors.push(format!("{place} carries drawings but no mixed side"));
            }
            let drawn = drawings.as_array().is_some_and(|drawings| {
                !drawings.is_empty()
                    && drawings.iter().all(|drawing| {
                        drawing.as_array().is_some_and(|drawing| {
                            drawing.len() == 2
                                && drawing
                                    .iter()
                                    .all(|glyph| lists.index(Some(glyph), "glyphs").is_some())
                        })
                    })
            });
            if !drawn {
                errors.push(format!(
                    "{place}.drawings must list members, two glyphs each"
                ));
            }
        }
    }
}

fn check_joined(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, group) in lists.of("joined").iter().enumerate() {
        let place = format!("joined[{number}]");
        if !group.is_object() {
            errors.push(format!("{place} is not an object"));
            continue;
        }
        let group = Some(group);
        if lists.index(get(group, "lead"), "runes").is_none()
            || lists.index(get(group, "follow"), "runes").is_none()
        {
            errors.push(format!("{place} must name two runes"));
        }
        if !is_str(get(group, "height")) {
            errors.push(format!("{place}.height must name a height"));
        }
        check_witness(lists, errors, &place, group, true, number);
    }
}

fn check_texts(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, text) in lists.of("texts").iter().enumerate() {
        let place = format!("texts[{number}]");
        if !text.is_object() {
            errors.push(format!("{place} is not an object"));
            continue;
        }
        let text = Some(text);
        let Some(glyphs) = list(get(text, "glyphs")).filter(|glyphs| {
            !glyphs.is_empty()
                && glyphs
                    .iter()
                    .all(|glyph| lists.index(Some(glyph), "glyphs").is_some())
        }) else {
            errors.push(format!("{place}.glyphs must name glyphs"));
            continue;
        };
        if !list(get(text, "x")).is_some_and(|xs| {
            xs.len() == glyphs.len() && xs.iter().all(|x| is_int(Some(x)) && !x.is_boolean())
        }) {
            errors.push(format!(
                "{place}.x must give one integer position per glyph"
            ));
        }
        let gaps = list(get(text, "gaps"));
        match gaps {
            Some(gaps) if gaps.len() + 1 == glyphs.len() => {
                if !gaps.iter().all(|gap| {
                    equals_int(Some(gap), -1) || lists.index(Some(gap), "pairs").is_some()
                }) {
                    errors.push(format!("{place}.gaps must name facing pairs or -1"));
                } else {
                    let joins_ok = list(get(text, "joins")).is_some_and(|joins| {
                        joins.len() == gaps.len()
                            && gaps.iter().zip(joins).all(|(gap, group)| {
                                if equals_int(Some(gap), -1) {
                                    lists.index(Some(group), "joined").is_some()
                                } else {
                                    group.is_null()
                                }
                            })
                    });
                    if !joins_ok {
                        errors.push(format!(
                            "{place}.joins must name a joined group at each join and null at each break"
                        ));
                    }
                }
            }
            _ => errors.push(format!("{place}.gaps must give one entry per gap")),
        }
        if !list(get(text, "zwnj")).is_some_and(|gaps| {
            gaps.iter()
                .all(|gap| index_of(Some(gap), glyphs.len() - 1).is_some())
        }) {
            errors.push(format!("{place}.zwnj must name gaps"));
        }
        if lists.index(get(text, "config"), "configs").is_none() {
            errors.push(format!("{place}.config names no configuration"));
        }
        if !list(get(text, "cp")).is_some_and(|points| points.iter().all(is_code_point))
            || !is_str(get(text, "notation"))
        {
            errors.push(format!(
                "{place} must have its code points and its notation"
            ));
        }
    }
}

fn check_rune_pairs(lists: &Lists<'_>, errors: &mut Vec<String>) {
    for (number, found) in lists.of("rune_pairs").iter().enumerate() {
        let place = format!("rune_pairs[{number}]");
        let found = Some(found);
        if !found.is_some_and(Value::is_object)
            || lists.index(get(found, "lead"), "runes").is_none()
            || lists.index(get(found, "follow"), "runes").is_none()
        {
            errors.push(format!("{place} must name two runes"));
            continue;
        }
        let pair_ids: Vec<usize> = match get(found, "pairs") {
            None => Vec::new(),
            Some(Value::Array(ids)) => {
                let named: Vec<Option<usize>> = ids
                    .iter()
                    .map(|id| lists.index(Some(id), "pairs"))
                    .collect();
                if named.iter().any(Option::is_none) {
                    errors.push(format!("{place}.pairs must name facing pairs"));
                    continue;
                }
                named.into_iter().flatten().collect()
            }
            Some(_) => {
                errors.push(format!("{place}.pairs must name facing pairs"));
                continue;
            }
        };
        let runes = [get(found, "lead"), get(found, "follow")];
        for index in &pair_ids {
            let pair = lists.entry("pairs", *index);
            let (Some(lead), Some(follow)) = (
                lists.index(get(pair, "lead"), "sides"),
                lists.index(get(pair, "follow"), "sides"),
            ) else {
                continue;
            };
            let faced = [
                get(lists.entry("sides", lead), "rune"),
                get(lists.entry("sides", follow), "rune"),
            ];
            if !(py_eq(faced[0], runes[0]) && py_eq(faced[1], runes[1])) {
                errors.push(format!(
                    "{place} lists pairs[{index}], which faces other runes"
                ));
            }
        }
        let rep = get(found, "rep").filter(|rep| !rep.is_null());
        let rep_listed = rep.is_some_and(|rep| {
            pair_ids
                .iter()
                .any(|index| py_eq(Some(rep), Some(&Value::from(*index))))
        });
        if rep.is_none() != pair_ids.is_empty() || (rep.is_some() && !rep_listed) {
            errors.push(format!(
                "{place}.rep must be one of its pairs, and null only when it has none"
            ));
        }
        let member = get(found, "rep_member").filter(|member| !member.is_null());
        if rep.is_none() {
            if member.is_some() {
                errors.push(format!(
                    "{place}.rep_member must be null with no representative"
                ));
            }
        } else {
            let glyphs: Option<Vec<usize>> = list(member)
                .filter(|member| member.len() == 2)
                .and_then(|member| {
                    member
                        .iter()
                        .map(|glyph| lists.index(Some(glyph), "glyphs"))
                        .collect()
                });
            match glyphs {
                None => errors.push(format!("{place}.rep_member must name two glyphs")),
                Some(glyphs) => {
                    let drawn = [
                        get(lists.entry("glyphs", glyphs[0]), "rune"),
                        get(lists.entry("glyphs", glyphs[1]), "rune"),
                    ];
                    if !(py_eq(drawn[0], runes[0]) && py_eq(drawn[1], runes[1])) {
                        errors.push(format!(
                            "{place}.rep_member must be two glyphs of its runes"
                        ));
                    }
                }
            }
        }
        let joined_ok = match get(found, "joined") {
            None => true,
            Some(joined) => items(joined).is_some_and(|joined| {
                joined
                    .iter()
                    .all(|index| lists.index(Some(index), "joined").is_some())
            }),
        };
        if !joined_ok {
            errors.push(format!("{place}.joined must name joined groups"));
        }
        let manual_ok = match get(found, "manual") {
            None => true,
            Some(manual) => items(manual).is_some_and(|manual| {
                manual.iter().all(|index| {
                    lists
                        .index(Some(index), "texts")
                        .is_some_and(|text| truthy(get(lists.entry("texts", text), "manual")))
                })
            }),
        };
        if !manual_ok {
            errors.push(format!("{place}.manual must name the Manual's texts"));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(path: &str) -> String {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(path);
        std::fs::read_to_string(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
    }

    /// The document `change` makes of `document`, as each shape case records it: `["set", path, value]`, `["remove", path]` or `["replace", value]`, a path a list of keys and list indexes.
    fn apply(document: &Value, change: &Value) -> Value {
        let step = change.as_array().expect("a change is a list");
        if step[0] == "replace" {
            return step[1].clone();
        }
        let mut changed = document.clone();
        let path = step[1].as_array().expect("a path");
        let (last, within) = path.split_last().expect("a path has a key");
        let mut target = &mut changed;
        for key in within {
            target = match key {
                Value::String(key) => &mut target[key.as_str()],
                other => &mut target[other.as_u64().expect("an index") as usize],
            };
        }
        match (step[0].as_str(), last) {
            (Some("set"), Value::String(key)) => target[key.as_str()] = step[2].clone(),
            (Some("set"), index) => {
                target[index.as_u64().expect("an index") as usize] = step[2].clone();
            }
            (Some("remove"), Value::String(key)) => {
                target
                    .as_object_mut()
                    .expect("an object")
                    .shift_remove(key.as_str());
            }
            _ => panic!("no such change: {change}"),
        }
        changed
    }

    /// Each shape case of `tests/fixtures/kern-inventory/shapes.json`, a document the crate wrote with one part broken, gives the errors recorded beside it.
    #[test]
    fn each_broken_document_gives_its_recorded_errors() {
        let shapes: Value =
            serde_json::from_str(&read("tests/fixtures/kern-inventory/shapes.json"))
                .expect("the shape cases parse");
        assert_eq!(check_document(&shapes["document"]), Vec::<String>::new());
        let cases = shapes["cases"].as_array().expect("a list of cases");
        assert!(cases.len() > 40, "{}", cases.len());
        for case in cases {
            let name = case["name"].as_str().expect("a name");
            let expected: Vec<String> = case["errors"]
                .as_array()
                .expect("errors")
                .iter()
                .map(|error| error.as_str().expect("an error").to_owned())
                .collect();
            let changed = apply(&shapes["document"], &case["change"]);
            assert_eq!(check_document(&changed), expected, "{name}");
        }
    }

    /// A pair may list no configuration when it has no witness text, as one that only combinations of the stylistic sets reach, and must list one when it has a witness.
    #[test]
    fn a_pair_with_no_witness_may_list_no_configuration() {
        let mut fixture: Value =
            serde_json::from_str(&read("../review/fixtures/kern-inventory.json"))
                .expect("the app's fixture parses");
        let pairs = fixture["pairs"].as_array().expect("pairs");
        let at = pairs
            .iter()
            .position(|pair| pair["witness"].is_u64())
            .expect("a pair with a witness");
        fixture["pairs"][at]["configs"] = serde_json::json!([]);
        assert_eq!(
            check_document(&fixture),
            [format!("pairs[{at}].configs must name configurations")]
        );
        fixture["pairs"][at]["witness"] = Value::Null;
        fixture["pairs"][at]["at"] = Value::Null;
        assert_eq!(check_document(&fixture), Vec::<String>::new());
    }

    /// `engine/review/fixtures/kern-inventory.json`, which the review app's node tests read, is a slice of a built inventory to ·No, ·Tea and ·It and what their witnesses need, and holds the inventory's shape.
    #[test]
    fn the_review_app_s_fixture_is_an_inventory() {
        let fixture: Value = serde_json::from_str(&read("../review/fixtures/kern-inventory.json"))
            .expect("the app's fixture parses");
        assert_eq!(check_document(&fixture), Vec::<String>::new());
    }

    /// A text's join slot names its joined group and a break's holds null, so a text that names none at a join breaks the shape; a facing pair with no mixed side breaks it by carrying drawings, and holds it again once one of its sides is mixed.
    #[test]
    fn a_text_s_joins_and_a_pair_s_drawings_hold_to_their_sides() {
        let shapes: Value =
            serde_json::from_str(&read("tests/fixtures/kern-inventory/shapes.json"))
                .expect("the shape cases parse");
        let mut document = shapes["document"].clone();
        let (at, join) = document["texts"]
            .as_array()
            .expect("texts")
            .iter()
            .enumerate()
            .find_map(|(at, text)| {
                text["gaps"]
                    .as_array()
                    .and_then(|gaps| gaps.iter().position(|gap| *gap == -1))
                    .map(|join| (at, join))
            })
            .expect("a text with a join");
        assert!(document["texts"][at]["joins"][join].is_u64());
        document["texts"][at]["joins"][join] = Value::Null;
        assert!(
            check_document(&document)
                .iter()
                .any(|error| error.contains("joins must name a joined group at each join"))
        );
        let mut document = shapes["document"].clone();
        let plain = document["pairs"]
            .as_array()
            .expect("pairs")
            .iter()
            .position(|pair| pair.get("drawings").is_none())
            .expect("a pair with no drawings");
        let member = document["pairs"][plain]["member"].clone();
        document["pairs"][plain]["drawings"] = Value::Array(vec![member.clone(), member]);
        assert!(
            check_document(&document)
                .iter()
                .any(|error| error.contains("carries drawings but no mixed side"))
        );
        let lead = document["pairs"][plain]["lead"].as_u64().expect("an index") as usize;
        document["sides"][lead]["mixed"] = Value::Bool(true);
        assert_eq!(check_document(&document), Vec::<String>::new());
    }

    #[test]
    fn values_compare_and_quote_as_pythons_do() {
        let parse = |text: &str| serde_json::from_str::<Value>(text).expect("JSON");
        assert!(py_eq(Some(&parse("1")), Some(&parse("1.0"))));
        assert!(py_eq(Some(&parse("true")), Some(&parse("1"))));
        assert!(py_eq(
            Some(&parse("[1, \"a\"]")),
            Some(&parse("[1.0, \"a\"]"))
        ));
        assert!(!py_eq(Some(&parse("\"1\"")), Some(&parse("1"))));
        assert!(py_eq(None, Some(&Value::Null)));
        assert_eq!(index_of(Some(&parse("true")), 3), None);
        assert_eq!(index_of(Some(&parse("2")), 3), Some(2));
        assert_eq!(index_of(Some(&parse("2.0")), 3), None);
        assert_eq!(
            repr_value(Some(&parse("{\"a\": [null, true, 1.0, \"it's\"]}"))),
            "{'a': [None, True, 1.0, \"it's\"]}"
        );
        assert_eq!(repr_value(None), "None");
    }
}
