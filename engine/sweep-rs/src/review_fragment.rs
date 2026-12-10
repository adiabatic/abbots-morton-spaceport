//! A review unit written as its shard fragment ([`fragment`]), and the vocabulary the fragment is written in: each Quikscript code point's family ([`LETTERS`], `enrich.LETTERS`), a text's letter-name notation ([`notation`], [`notation_tokens`]) and numeric character references ([`text_entities`]), a unit's id ([`unit_id_for`], `unit_ids.unit_id_for`), and its configuration badge ([`config_badge`], `build.config_badge`). This restates `engine/review/diff_units.py`'s `fragment` and the helpers it calls (`_focus`, `_pair_of`, `_glyph_span`, `_rect`, `_junctions`, `_adjustment`, `_group`, `_label`, `_summary`, `_explain`, `_provenance`, `unit_identity`, `cluster_id`, `structural_cluster`), and is their specification in the crate; `diff_units.py`'s module docstring says what a fragment shows and why.
//!
//! **The fragment.** A JSON object with exactly the keys `diff_units.fragment` writes, in its order. A unit with a text is shaped in both fonts under each of its configurations, kern-neutral, or with kerning on for a kern unit ([`crate::review_ink::Fonts::runs`]); its `before` and `after` records, its pair band and highlight, its changed positions and boundary marks are read from the runs under its first configuration, its render groups gather the configurations whose runs are the same in both fonts, and its machine checks and cluster come from the ink readings of [`crate::review_ink::Fonts`]. A unit with no text is written by its row key, and takes a cluster of what it is ([`structural_cluster`]) unless it takes no verdict.
//!
//! **Identity.** A unit's content key is the SHA-256 of the compact JSON (`json.dumps` with `separators=(",", ":")`) of `table-diff/1`, its members' kinds, what each member is ([`crate::review_units::Subject::key`]), its configurations, its code points and its two runs' glyph names; its id is `u-` and the key's first 64 bits in base58. A cluster is `c-` and the first eight hexadecimal digits of the SHA-1 of the `repr` of the sorted distinct delta digests, or of what a textless unit is.

use std::collections::{BTreeSet, HashSet};
use std::fmt::Write as _;

use crate::pyform::{Json, Py, sha1_hex, sha256_hex};
use crate::review_ink::{Fonts, Run};
use crate::review_units::{
    CellChange, EDGE, Entry, Kind, SettlementEntry, SettlementKey, Subject, Text, Unit, base_label,
    cluster_starts, join_value_py, spelling_text, substitutions,
};

/// Each Quikscript letter's code point and family (`enrich.LETTERS`), in code point order.
pub const LETTERS: [(u32, &str); 44] = [
    (0xE650, "qsPea"),
    (0xE651, "qsBay"),
    (0xE652, "qsTea"),
    (0xE653, "qsDay"),
    (0xE654, "qsKey"),
    (0xE655, "qsGay"),
    (0xE656, "qsThaw"),
    (0xE657, "qsThey"),
    (0xE658, "qsFee"),
    (0xE659, "qsVie"),
    (0xE65A, "qsSee"),
    (0xE65B, "qsZoo"),
    (0xE65C, "qsShe"),
    (0xE65D, "qsJai"),
    (0xE65E, "qsCheer"),
    (0xE65F, "qsJay"),
    (0xE660, "qsYe"),
    (0xE661, "qsWay"),
    (0xE662, "qsHe"),
    (0xE663, "qsWhy"),
    (0xE664, "qsIng"),
    (0xE665, "qsMay"),
    (0xE666, "qsNo"),
    (0xE667, "qsLow"),
    (0xE668, "qsRoe"),
    (0xE669, "qsLoch"),
    (0xE66A, "qsLlan"),
    (0xE66B, "qsExcite"),
    (0xE66C, "qsExam"),
    (0xE670, "qsIt"),
    (0xE671, "qsEat"),
    (0xE672, "qsEt"),
    (0xE673, "qsEight"),
    (0xE674, "qsAt"),
    (0xE675, "qsI"),
    (0xE676, "qsAh"),
    (0xE677, "qsAwe"),
    (0xE678, "qsOx"),
    (0xE679, "qsOy"),
    (0xE67A, "qsUtter"),
    (0xE67B, "qsOut"),
    (0xE67C, "qsOwe"),
    (0xE67D, "qsFoot"),
    (0xE67E, "qsOoze"),
];

/// The family of a code point, or none for a code point no letter has.
pub fn family_of(point: u32) -> Option<&'static str> {
    LETTERS
        .binary_search_by_key(&point, |(code, _)| *code)
        .ok()
        .map(|at| LETTERS[at].1)
}

/// The code point of a family, or none for a name no letter has.
pub fn code_of(family: &str) -> Option<u32> {
    LETTERS
        .iter()
        .find(|(_, name)| *name == family)
        .map(|(code, _)| *code)
}

/// A family's letter name as the corpus writes it (`enrich.letter_display`): `·` and the name without its `qs`, but `·-ing` and `·J’ai`.
pub fn letter_display(family: &str) -> String {
    match family {
        "qsIng" => "·-ing".to_owned(),
        "qsJai" => "·J\u{2019}ai".to_owned(),
        _ => format!("·{}", family.get(2..).unwrap_or("")),
    }
}

fn boundary_notation(point: u32) -> Option<&'static str> {
    match point {
        0x0020 => Some("\u{2423}"),
        0x00B7 => Some("·"),
        0x200C => Some("\u{25CA}ZWNJ"),
        _ => None,
    }
}

/// A code point's display token (`enrich.notation_tokens`): its letter's name, a boundary token's sign, or `U+` and its hexadecimal.
fn token(point: u32) -> String {
    match family_of(point) {
        Some(family) => letter_display(family),
        None => boundary_notation(point).map_or_else(|| format!("U+{point:04X}"), str::to_owned),
    }
}

/// A text's caption (`enrich.notation`): letters run together, and a boundary token or other code point stands apart with a space before it and before the letter after it.
pub fn notation(text: &[u32]) -> String {
    let mut out = String::new();
    let mut previous_was_letter = false;
    for &point in text {
        let letter = family_of(point).is_some();
        if !out.is_empty() && !(letter && previous_was_letter) {
            out.push(' ');
        }
        out.push_str(&token(point));
        previous_was_letter = letter;
    }
    out
}

/// A text's display tokens, one a code point (`enrich.notation_tokens`).
pub fn notation_tokens(text: &[u32]) -> Vec<String> {
    text.iter().map(|&point| token(point)).collect()
}

/// A text's numeric character references (`enrich.text_entities`).
pub fn text_entities(text: &[u32]) -> String {
    let mut out = String::new();
    for point in text {
        let _ = write!(out, "&#x{point:04X};");
    }
    out
}

/// A text's code points as a unit's `codepoints` writes them: colon-separated uppercase hexadecimal of at least four digits.
pub fn codepoints(text: &[u32]) -> String {
    let parts: Vec<String> = text.iter().map(|point| format!("{point:04X}")).collect();
    parts.join(":")
}

/// Bitcoin's base58 alphabet (`unit_ids.BASE58_ALPHABET`).
const BASE58: &[u8; 58] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

/// The first 64 bits of a hexadecimal digest as eleven base58 symbols, most significant first (`unit_ids.base58_64`).
pub fn base58_64(digest_hex: &str) -> Result<String, String> {
    let mut value = digest_hex
        .get(..16)
        .and_then(|head| u64::from_str_radix(head, 16).ok())
        .ok_or_else(|| format!("{digest_hex:?} is not a hexadecimal digest"))?;
    let mut symbols = [b'1'; 11];
    for symbol in symbols.iter_mut().rev() {
        *symbol = BASE58[(value % 58) as usize];
        value /= 58;
    }
    Ok(String::from_utf8(symbols.to_vec()).expect("base58 symbols are ASCII"))
}

/// A unit's id: `u-` and the first 64 bits of its content key in base58 (`unit_ids.unit_id_for`).
pub fn unit_id_for(content_key: &str) -> Result<String, String> {
    base58_64(content_key).map(|symbols| format!("u-{symbols}"))
}

// ---------------------------------------------------------------- the configuration badge

/// The most constraints a badge's gate holds (`build.GATE_CONSTRAINT_CAP`).
const GATE_CONSTRAINT_CAP: usize = 3;

/// A configuration's features (`build._config_features`).
fn config_features(config: &str) -> BTreeSet<&str> {
    if config == "default" {
        BTreeSet::new()
    } else {
        config.split('+').collect()
    }
}

/// Every `size`-subset of `0..count`, in `itertools.combinations` order.
fn combinations(count: usize, size: usize) -> Vec<Vec<usize>> {
    let mut found = Vec::new();
    let mut chosen: Vec<usize> = (0..size).collect();
    if size > count {
        return found;
    }
    loop {
        found.push(chosen.clone());
        let Some(at) = (0..size).rev().find(|&at| chosen[at] != at + count - size) else {
            return found;
        };
        chosen[at] += 1;
        for next in at + 1..size {
            chosen[next] = chosen[next - 1] + 1;
        }
    }
}

/// The badge's clauses for a constraint set (`build._gate_clauses`): on before off, each group in tag order.
fn gate_clauses(constraints: &[(&str, bool)]) -> Vec<(String, &'static str, String)> {
    let mut sorted: Vec<(&str, bool)> = constraints.to_vec();
    sorted.sort_unstable();
    let ordered: Vec<(&str, &'static str)> = [true, false]
        .iter()
        .flat_map(|&wanted| {
            sorted
                .iter()
                .filter(move |(_, on)| *on == wanted)
                .map(|&(tag, on)| (tag, if on { "on" } else { "off" }))
        })
        .collect();
    ordered
        .into_iter()
        .enumerate()
        .map(|(index, (tag, state))| {
            let lead = if index == 0 { "only when" } else { "and" };
            (tag.to_owned(), state, format!("{lead} {tag} is {state}"))
        })
        .collect()
}

/// A unit's configuration badge as (gate, note) (`build.config_badge`): none when the unit covers every configuration of the universe; else the smallest conjunction of at most three feature constraints, most-on first and then in tag order, that selects exactly its configurations, as clauses and their texts joined; else no gate and `only under:` its configurations.
pub fn config_badge(unit_configs: &[String], universe: &[String]) -> (Json, Json) {
    let covered: BTreeSet<&str> = unit_configs.iter().map(String::as_str).collect();
    if universe
        .iter()
        .all(|config| covered.contains(config.as_str()))
    {
        return (Json::Null, Json::Null);
    }
    let tags: Vec<&str> = universe
        .iter()
        .flat_map(|config| config_features(config))
        .collect::<BTreeSet<&str>>()
        .into_iter()
        .collect();
    for size in 1..=GATE_CONSTRAINT_CAP.min(tags.len()) {
        for on_count in (0..=size).rev() {
            for combination in combinations(tags.len(), size) {
                for on in combinations(size, on_count) {
                    let constraints: Vec<(&str, bool)> = combination
                        .iter()
                        .enumerate()
                        .map(|(at, &tag)| (tags[tag], on.contains(&at)))
                        .collect();
                    let selected: BTreeSet<&str> = universe
                        .iter()
                        .filter(|config| {
                            let features = config_features(config);
                            constraints
                                .iter()
                                .all(|(tag, on)| features.contains(tag) == *on)
                        })
                        .map(String::as_str)
                        .collect();
                    if selected == covered {
                        let clauses = gate_clauses(&constraints);
                        let note: Vec<&str> =
                            clauses.iter().map(|(_, _, text)| text.as_str()).collect();
                        let gate = Json::List(
                            clauses
                                .iter()
                                .map(|(feature, state, text)| {
                                    Json::Map(vec![
                                        ("feature".into(), Json::str(feature)),
                                        ("state".into(), Json::str(*state)),
                                        ("text".into(), Json::str(text)),
                                    ])
                                })
                                .collect(),
                        );
                        return (gate, Json::str(note.join(" ")));
                    }
                }
            }
        }
    }
    (
        Json::Null,
        Json::str(format!("only under: {}", unit_configs.join(", "))),
    )
}

// ---------------------------------------------------------------- what a unit is called

/// The glyphs a run's boundary tokens draw (`diff_units.BOUNDARY_GLYPHS`).
const BOUNDARY_GLYPHS: [&str; 3] = ["space", "uni200C", "periodcentered"];

/// The letter families a glyph or label names, a ligature's in order, none for a boundary glyph or the run edge (`diff_units.label_families`).
pub fn label_families(name: &str) -> Vec<&str> {
    let base = base_label(name);
    if BOUNDARY_GLYPHS.contains(&base) || base.starts_with('#') {
        return Vec::new();
    }
    base.split('_')
        .filter(|part| code_of(part).is_some())
        .collect()
}

/// A join value as a sentence writes it (`diff_units.join_value_text`).
fn join_value_text(value: Option<&(String, i64)>) -> String {
    match value {
        None => "no such pair".to_owned(),
        Some((junction, _)) if junction == "break" => "a break".to_owned(),
        Some((junction, extension)) => {
            let extended = if *extension == 0 {
                String::new()
            } else {
                format!(", extended {extension}")
            };
            format!("a join at the {junction}{extended}")
        }
    }
}

/// A join value as the row key writes it (`diff_units.join_value_label`).
fn join_value_label(value: Option<&(String, i64)>) -> String {
    value.map_or_else(
        || "none".to_owned(),
        |(junction, extension)| format!("{junction}{extension:+}"),
    )
}

/// A kern value as a sentence writes it (`diff_units.kern_value_text`).
fn kern_value_text(value: Option<i64>) -> String {
    match value {
        None => "no such pair".to_owned(),
        Some(0) => "not kerned".to_owned(),
        Some(value) => format!("kerned {value:+}"),
    }
}

/// A kern value as the row key writes it (`diff_units.kern_value_label`).
fn kern_value_label(value: Option<i64>) -> String {
    value.map_or_else(|| "none".to_owned(), |value| format!("{value:+}"))
}

/// One member's part of the row key (`diff_units._part_label`).
fn part_label(unit: &Unit) -> String {
    match &unit.subject {
        Subject::Cell(cell) => format!("settlement {}: {} -> {}", cell.rune, cell.old, cell.new),
        Subject::Join(join) => format!(
            "join {} + {}: {} -> {}",
            join.left,
            join.right,
            join_value_label(join.old.as_ref()),
            join_value_label(join.new.as_ref())
        ),
        Subject::Glyph(glyph) => format!("glyph {}: {}", glyph.name, glyph.differs.join(", ")),
        Subject::Kern(kern) => format!(
            "kern {} + {}: {} -> {}",
            kern.leading_side,
            kern.following_side,
            kern_value_label(kern.old),
            kern_value_label(kern.new)
        ),
        Subject::Letter(rune) => format!("{} {rune}", unit.kind.name()),
    }
}

/// The unit's row key (`diff_units._label`): each member's part, joined by `; `.
pub fn label(unit: &Unit) -> String {
    let parts: Vec<String> = unit.parts().into_iter().map(part_label).collect();
    parts.join("; ")
}

/// A glyph or label as a sentence names it (`diff_units._display`).
fn display(name: &str) -> String {
    let families = label_families(name);
    if families.is_empty() {
        return match base_label(name) {
            "#EDGE" => "the start of the text".to_owned(),
            "space" => "a space".to_owned(),
            "uni200C" => "a ZWNJ".to_owned(),
            "periodcentered" => "a namer dot".to_owned(),
            _ => name.to_owned(),
        };
    }
    let parts: Vec<String> = families
        .iter()
        .enumerate()
        .map(|(index, family)| {
            let shown = letter_display(family);
            if index == 0 {
                shown
            } else {
                shown.chars().skip(1).collect()
            }
        })
        .collect();
    parts.join("+")
}

/// What a glyph kind says in a sentence (`diff_units.GLYPH_KIND_TEXT`).
fn glyph_kind_text(kind: &str) -> &str {
    match kind {
        "outline" => "outline",
        "metrics" => "advance or sidebearing",
        "anchors" => "cursive anchors",
        other => other,
    }
}

/// The first member's sentence (`diff_units._part_summary`).
fn part_summary(unit: &Unit) -> String {
    match &unit.subject {
        Subject::Cell(cell) => {
            let names: BTreeSet<&str> = unit.lefts.iter().map(|(_, left)| left.as_str()).collect();
            let plural = if names.len() == 1 { "" } else { "s" };
            format!(
                "{} settles to {}, where the accepted build settles it to {}, after {} left glyph{plural}",
                display(&cell.new),
                cell.new,
                cell.old,
                names.len()
            )
        }
        Subject::Join(join) => format!(
            "{} meets {} ({} + {}) in {}, where the accepted build has {}",
            display(&join.left),
            display(&join.right),
            join.left,
            join.right,
            join_value_text(join.new.as_ref()),
            join_value_text(join.old.as_ref())
        ),
        Subject::Glyph(glyph) => {
            let changed: Vec<&str> = glyph
                .differs
                .iter()
                .map(|kind| glyph_kind_text(kind))
                .collect();
            let shown = display(&glyph.name);
            let named = if shown == glyph.name {
                String::new()
            } else {
                format!(" ({})", glyph.name)
            };
            format!(
                "{shown}{named} is drawn differently than in the accepted build: its {} changed",
                changed.join(" and ")
            )
        }
        Subject::Kern(kern) => format!(
            "{} before {} ({} | {}) is {}, where the accepted build has it {}",
            display(&kern.leading),
            display(&kern.following),
            kern.leading_side,
            kern.following_side,
            kern_value_text(kern.new),
            kern_value_text(kern.old)
        ),
        Subject::Letter(rune) if unit.kind == Kind::Provenance => {
            format!(
                "{}'s rules credit other records and settle as before",
                display(rune)
            )
        }
        Subject::Letter(rune) if unit.unattributed => format!(
            "{}'s rules changed, and this text draws differently with every glyph name alike",
            display(rune)
        ),
        Subject::Letter(rune) => format!(
            "{}'s rules changed, and no candidate text shows it settled differently",
            display(rune)
        ),
    }
}

/// What a merged unit's summary calls each kind of member it counts, in its order (`diff_units.PART_NOUNS`).
const PART_NOUNS: [(Kind, &str); 4] = [
    (Kind::Join, "join row"),
    (Kind::Settlement, "cell change"),
    (Kind::Glyph, "redrawn glyph"),
    (Kind::Kern, "kern pair"),
];

/// The unit's one line (`diff_units._summary`).
pub fn summary(unit: &Unit) -> String {
    let mut line = part_summary(unit);
    let parts = unit.parts();
    if parts.len() > 1 {
        let counted: Vec<String> = PART_NOUNS
            .iter()
            .filter_map(|&(kind, noun)| {
                let count = parts.iter().filter(|part| part.kind == kind).count();
                (count > 0).then(|| format!("{count} {noun}{}", if count == 1 { "" } else { "s" }))
            })
            .collect();
        let _ = write!(line, " (one picture for {})", counted.join(" and "));
    }
    line
}

// ---------------------------------------------------------------- the explain panel

/// How many changed rows of one configuration list the explain panel writes (`diff_units.EXPLAIN_ROWS`), how many labels of a slot (`EXPLAIN_SLOT_LABELS`), and how many left glyphs (`EXPLAIN_LEFTS`).
const EXPLAIN_ROWS: usize = 12;
const EXPLAIN_SLOT_LABELS: usize = 6;
const EXPLAIN_LEFTS: usize = 12;

/// One context slot as the explain panel writes it (`diff_units._slot`).
fn slot(values: Option<&Vec<String>>) -> String {
    let Some(values) = values else {
        return "-".to_owned();
    };
    let mut labels: Vec<&str> = values.iter().map(String::as_str).collect();
    labels.sort_unstable();
    labels.dedup();
    let shown = labels[..labels.len().min(EXPLAIN_SLOT_LABELS)].join(" ");
    if labels.len() <= EXPLAIN_SLOT_LABELS {
        shown
    } else {
        format!("{shown} \u{2026} ({} in all)", labels.len())
    }
}

/// A settlement key as the explain panel writes it (`diff_units._row_label`).
fn row_label(key: &SettlementKey) -> String {
    let mut parts = vec![key.input.clone()];
    for (at, value) in key.slots.iter().enumerate() {
        if at < 3 || value.is_some() {
            parts.push(slot(value.as_ref()));
        }
    }
    parts.join(" / ")
}

/// Whether a settlement row is one a cell change can come from (`diff_units._shows_cell_change`).
fn shows_cell_change(member: &SettlementEntry, cell: &CellChange, lefts: &HashSet<&str>) -> bool {
    let settles = [&member.old, &member.new]
        .into_iter()
        .flatten()
        .any(|value| value.outcome == cell.old || value.outcome == cell.new);
    let backtrack = member.key.slots[0].as_ref();
    settles
        && backtrack.is_none_or(|members| members.iter().any(|name| lefts.contains(name.as_str())))
}

/// A bucket padded to ten characters, as `f"{bucket:<10}"` writes it.
fn padded(bucket: &str) -> String {
    format!("{bucket:<10}")
}

/// The explain panel's lines for one changed row (`diff_units._entry_lines`).
fn entry_lines(entry: &Entry, cell: Option<&CellChange>, lefts: &HashSet<&str>) -> Vec<String> {
    match entry {
        Entry::Join(join) => vec![format!(
            "    {} {}: {} -> {}",
            padded(join.bucket.name()),
            join.label(),
            join_value_text(join.old.as_ref()),
            join_value_text(join.new.as_ref())
        )],
        Entry::Settlement(settlement) => {
            let members: Vec<&SettlementEntry> = if settlement.paired.is_empty() {
                vec![settlement]
            } else {
                settlement.paired.iter().collect()
            };
            let value = |value: Option<&crate::review_units::SettlementValue>| {
                value.map_or_else(
                    || "-".to_owned(),
                    |value| {
                        format!(
                            "{}{}",
                            value.outcome,
                            if value.joint { " [joint]" } else { "" }
                        )
                    },
                )
            };
            members
                .into_iter()
                .filter(|member| cell.is_none_or(|cell| shows_cell_change(member, cell, lefts)))
                .map(|member| {
                    format!(
                        "    {} {}: {} -> {}",
                        padded(settlement.bucket.name()),
                        row_label(&member.key),
                        value(member.old.as_ref()),
                        value(member.new.as_ref())
                    )
                })
                .collect()
        }
    }
}

/// The explain panel's text (`diff_units._explain`).
pub fn explain(unit: &Unit) -> String {
    let mut lines = vec![
        format!(
            "{} ({}): {}.",
            unit.kind.class_id(),
            unit.kinds.join(", "),
            summary(unit)
        ),
        format!("  configurations: {}", unit.configs.join(", ")),
        format!(
            "  text: {} ({})",
            unit.text
                .as_deref()
                .filter(|text| !text.is_empty())
                .map_or_else(|| "none".to_owned(), notation),
            unit.found_by
        ),
    ];
    for part in unit.parts() {
        lines.push(format!("{}:", part_label(part)));
        let mut cell: Option<&CellChange> = None;
        let mut lefts: HashSet<&str> = HashSet::new();
        match &part.subject {
            Subject::Cell(subject) => {
                cell = Some(subject);
                for (before, after) in &part.lefts {
                    lefts.insert(before);
                    lefts.insert(after);
                }
                let names: Vec<&str> = part
                    .lefts
                    .iter()
                    .map(|(_, left)| left.as_str())
                    .collect::<BTreeSet<&str>>()
                    .into_iter()
                    .collect();
                let shown = names[..names.len().min(EXPLAIN_LEFTS)].join(", ");
                let more = if names.len() > EXPLAIN_LEFTS {
                    format!(" \u{2026} ({} in all)", names.len())
                } else {
                    String::new()
                };
                lines.push(format!("  seen after: {shown}{more}"));
            }
            Subject::Join(join) => {
                lines.push(format!("  before: {}", join_value_text(join.old.as_ref())));
                lines.push(format!("  after:  {}", join_value_text(join.new.as_ref())));
            }
            Subject::Glyph(glyph) => {
                let changed: Vec<&str> = glyph
                    .differs
                    .iter()
                    .map(|kind| glyph_kind_text(kind))
                    .collect();
                lines.push(format!("  changed: {}", changed.join(", ")));
                lines.push(format!(
                    "  facts:   {} -> {}",
                    glyph.old.get(..12).unwrap_or(&glyph.old),
                    glyph.new.get(..12).unwrap_or(&glyph.new)
                ));
            }
            Subject::Kern(kern) => {
                lines.push(format!("  before: {}", kern_value_text(kern.old)));
                lines.push(format!("  after:  {}", kern_value_text(kern.new)));
                if !part.records.is_empty() {
                    lines.push(format!("  set by: {}", part.records.join(", ")));
                }
            }
            Subject::Letter(_) => {}
        }
        let mut listed: Vec<(Vec<String>, Vec<&str>)> = Vec::new();
        for (config, entries) in &part.rows {
            let mut rows: Vec<String> = entries
                .iter()
                .flat_map(|entry| entry_lines(entry, cell, &lefts))
                .collect();
            if cell.is_some() && rows.is_empty() {
                rows = entries
                    .iter()
                    .flat_map(|entry| entry_lines(entry, None, &lefts))
                    .collect();
            }
            match listed.iter_mut().find(|(known, _)| *known == rows) {
                Some((_, configs)) => configs.push(config),
                None => listed.push((rows, vec![config])),
            }
        }
        if !listed.is_empty() {
            lines.push("  changed rows:".to_owned());
            for (rows, configs) in listed {
                lines.push(format!("  {}:", configs.join(", ")));
                lines.extend(rows.iter().take(EXPLAIN_ROWS).cloned());
                if rows.len() > EXPLAIN_ROWS {
                    lines.push(format!(
                        "    \u{2026} and {} more",
                        rows.len() - EXPLAIN_ROWS
                    ));
                }
            }
        }
    }
    lines.join("\n")
}

/// Whether `ch` is whitespace as Python's `str.isspace` reads it.
fn python_space(ch: char) -> bool {
    matches!(
        ch,
        '\t' | '\n'
            | '\u{b}'
            | '\u{c}'
            | '\r'
            | '\u{1c}'..='\u{1f}'
            | ' '
            | '\u{85}'
            | '\u{a0}'
            | '\u{1680}'
            | '\u{2000}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{202f}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

/// The records the unit's rows credit (`diff_units._provenance`), sorted.
pub fn provenance(unit: &Unit) -> Vec<String> {
    let mut pointers: BTreeSet<String> = BTreeSet::new();
    for part in unit.parts() {
        pointers.extend(part.records.iter().cloned());
        let wanted = match &part.subject {
            Subject::Cell(cell) => Some([cell.old.as_str(), cell.new.as_str()]),
            _ => None,
        };
        for (_, entries) in &part.rows {
            for entry in entries {
                let Entry::Settlement(settlement) = entry else {
                    continue;
                };
                let members: Vec<&SettlementEntry> = if settlement.paired.is_empty() {
                    vec![settlement]
                } else {
                    settlement.paired.iter().collect()
                };
                for member in members {
                    for value in [&member.old, &member.new].into_iter().flatten() {
                        if wanted.is_some_and(|wanted| !wanted.contains(&value.outcome.as_str())) {
                            continue;
                        }
                        pointers.extend(
                            value
                                .provenance
                                .split(';')
                                .map(|pointer| pointer.trim_matches(python_space))
                                .filter(|pointer| !pointer.is_empty())
                                .map(str::to_owned),
                        );
                    }
                }
            }
        }
    }
    pointers.into_iter().collect()
}

// ---------------------------------------------------------------- the group and the clusters

/// The group of a glyph unit whose glyph is in no Quikscript family (`diff_units.NON_QUIKSCRIPT_GROUP`).
const NON_QUIKSCRIPT_GROUP: &str = "non-quikscript";

/// The unit's family pair (`diff_units._group`).
pub fn group(unit: &Unit) -> Result<String, String> {
    let pair = |left: Vec<&str>, right: Vec<&str>| -> Vec<String> {
        left.last()
            .into_iter()
            .chain(right.first())
            .map(|family| (*family).to_owned())
            .collect()
    };
    let parts: Vec<String> = match &unit.subject {
        Subject::Glyph(glyph) => {
            return Ok(label_families(&glyph.name).first().map_or_else(
                || NON_QUIKSCRIPT_GROUP.to_owned(),
                |family| (*family).to_owned(),
            ));
        }
        Subject::Join(join) => pair(label_families(&join.left), label_families(&join.right)),
        Subject::Kern(kern) => pair(
            label_families(&kern.leading),
            label_families(&kern.following),
        ),
        Subject::Cell(cell) => {
            let right = label_families(&cell.new);
            let right = if right.is_empty() {
                label_families(&cell.old)
            } else {
                right
            };
            pair(label_families(unit.left.as_deref().unwrap_or(EDGE)), right)
        }
        Subject::Letter(rune) => label_families(rune)
            .first()
            .map(|family| (*family).to_owned())
            .into_iter()
            .collect(),
    };
    if !parts.is_empty() {
        return Ok(parts.join(":"));
    }
    let named = match &unit.subject {
        Subject::Cell(cell) => cell.rune.clone(),
        Subject::Letter(rune) => rune.clone(),
        Subject::Join(join) => format!(
            "JoinChange(left={}, right={}, old={}, new={})",
            Py::str(&join.left).repr()?,
            Py::str(&join.right).repr()?,
            join_value_py(&join.old).repr()?,
            join_value_py(&join.new).repr()?
        ),
        Subject::Kern(kern) => {
            let value = |value: Option<i64>| value.map_or(Py::None, Py::Int).repr();
            format!(
                "KernChange(leading_side={}, following_side={}, leading={}, following={}, old={}, new={})",
                Py::str(&kern.leading_side).repr()?,
                Py::str(&kern.following_side).repr()?,
                Py::str(&kern.leading).repr()?,
                Py::str(&kern.following).repr()?,
                value(kern.old)?,
                value(kern.new)?
            )
        }
        Subject::Glyph(_) => unreachable!("a glyph unit's group is returned above"),
    };
    Ok(base_label(&named).to_owned())
}

/// A Queue card's id over delta digests (`diff_units.cluster_id`).
pub fn cluster_id(digests: &[String]) -> Result<String, String> {
    let distinct: BTreeSet<&String> = digests.iter().collect();
    let value = Py::Tuple(distinct.into_iter().map(Py::str).collect());
    Ok(format!("c-{}", &sha1_hex(value.repr()?.as_bytes())[..8]))
}

/// The cluster of a unit with no text (`diff_units.structural_cluster`).
pub fn structural_cluster(unit: &Unit) -> Result<String, String> {
    let kind = Py::str(unit.kind.name());
    let shape = match &unit.subject {
        Subject::Glyph(_) => Py::Tuple(vec![kind, Py::str(group(unit)?), Py::str("no text")]),
        Subject::Cell(cell) => Py::Tuple(vec![kind, Py::str(&cell.old), Py::str(&cell.new)]),
        Subject::Join(join) => Py::Tuple(vec![
            kind,
            join_value_py(&join.old),
            join_value_py(&join.new),
        ]),
        Subject::Kern(kern) => Py::Tuple(vec![
            kind,
            kern.old.map_or(Py::None, Py::Int),
            kern.new.map_or(Py::None, Py::Int),
        ]),
        Subject::Letter(rune) => Py::Tuple(vec![kind, Py::str(rune)]),
    };
    Ok(format!("c-{}", &sha1_hex(shape.repr()?.as_bytes())[..8]))
}

/// The identity format of a table-diff unit (`diff_units.IDENTITY_FORMAT`).
const IDENTITY_FORMAT: &str = "table-diff/1";

/// The SHA-256 a unit's id is made from (`diff_units.unit_identity`).
pub fn unit_identity(
    unit: &Unit,
    codepoints: Option<&str>,
    before_names: &[&str],
    after_names: &[&str],
) -> String {
    let parts = unit.parts();
    let kinds: BTreeSet<&str> = parts.iter().map(|part| part.kind.name()).collect();
    let mut subjects: Vec<Py> = parts.iter().map(|part| part.subject.key()).collect();
    subjects.sort();
    let content = Json::List(vec![
        Json::str(IDENTITY_FORMAT),
        Json::List(kinds.into_iter().map(Json::str).collect()),
        Json::List(subjects.iter().map(Json::from_py).collect()),
        Json::strs(&unit.configs),
        Json::opt_str(codepoints),
        Json::strs(before_names),
        Json::strs(after_names),
    ]);
    sha256_hex(content.compact().as_bytes())
}

// ---------------------------------------------------------------- the spans

/// The last glyph whose cluster is at or before `position` (`shaping.last_glyph_covering`).
fn last_glyph_covering(clusters: &[u32], position: usize) -> Result<usize, String> {
    let mut covering = None;
    for (at, &cluster) in clusters.iter().enumerate() {
        if cluster as usize <= position {
            covering = Some(at);
        } else {
            break;
        }
    }
    covering
        .ok_or_else(|| format!("no glyph covers input position {position} (clusters={clusters:?})"))
}

/// The first glyph of the cluster that covers `position` (`shaping.first_glyph_covering`).
fn first_glyph_covering(clusters: &[u32], position: usize) -> Result<usize, String> {
    let last = last_glyph_covering(clusters, position)?;
    let value = clusters[last];
    let mut first = last;
    while first > 0 && clusters[first - 1] == value {
        first -= 1;
    }
    Ok(first)
}

/// The code point positions, first and last, of the cluster `glyph` belongs to (`diff_units._glyph_span`).
fn glyph_span(run: &Run, glyph: usize, length: usize) -> (usize, usize) {
    let cluster = run.clusters[glyph];
    let following = run.clusters[glyph + 1..]
        .iter()
        .find(|&&value| value != cluster)
        .map_or(length, |&value| value as usize);
    (cluster as usize, following.saturating_sub(1))
}

/// The pen position before each glyph of a run and after its last (`diff_units._pens`).
fn pens(run: &Run) -> Vec<i64> {
    let mut pens = vec![0i64];
    for &(_, _, advance) in &run.positions {
        let last = *pens.last().expect("the list starts with the origin");
        pens.push(last + i64::from(advance));
    }
    pens
}

/// The band one run gives the code points `start..=end` (`diff_units._rect`).
fn rect(run: &Run, start: usize, end: usize) -> Result<Json, String> {
    let pens = pens(run);
    let first = first_glyph_covering(&run.clusters, start)?;
    let last = last_glyph_covering(&run.clusters, end)?;
    Ok(Json::Map(vec![
        ("x_min".into(), Json::Int(pens[first])),
        ("x_max".into(), Json::Int(pens[last + 1])),
        (
            "advance_total".into(),
            Json::Int(*pens.last().expect("the origin")),
        ),
    ]))
}

/// The code point span of the change a unit shows in its text (`diff_units._focus`).
fn focus(
    fonts: &Fonts,
    unit: &Unit,
    text: &[u32],
    before: &Run,
    after: &Run,
) -> Option<(usize, usize)> {
    let length = text.len();
    let adjacent = |run: &Run, matches: &dyn Fn(&str, &str) -> bool| {
        run.names
            .windows(2)
            .position(|pair| matches(fonts.name(pair[0]), fonts.name(pair[1])))
            .map(|index| {
                (
                    glyph_span(run, index, length).0,
                    glyph_span(run, index + 1, length).1,
                )
            })
    };
    match &unit.subject {
        Subject::Cell(cell) => {
            let starts = cluster_starts(after, length);
            substitutions(fonts, length, before, after)
                .into_iter()
                .find(|(_, substitution)| cell.shown_by(substitution))
                .map(|(position, _)| glyph_span(after, starts[&position].0, length))
        }
        Subject::Join(join) => {
            let run = if join.new.is_some() { after } else { before };
            adjacent(run, &|left, right| left == join.left && right == join.right)
        }
        Subject::Glyph(glyph) => [after, before].into_iter().find_map(|run| {
            run.names
                .iter()
                .position(|&name| fonts.name(name) == glyph.name)
                .map(|index| glyph_span(run, index, length))
        }),
        Subject::Kern(kern) => {
            let run = if kern.new.is_some() { after } else { before };
            adjacent(run, &|left, right| {
                (kern.leading == left || kern.leading == base_label(left))
                    && (kern.following == right || kern.following == base_label(right))
            })
        }
        Subject::Letter(rune) => {
            let spelled = spelling_text(rune);
            if spelled.is_empty() {
                return None;
            }
            text.windows(spelled.len())
                .position(|window| window == spelled.as_slice())
                .map(|start| (start, start + spelled.len() - 1))
        }
    }
}

/// The after run's glyph indices the pair band covers (`diff_units._pair_of`).
fn pair_of(
    after: &Run,
    focus: (usize, usize),
    kind: Kind,
) -> Result<Option<(usize, usize)>, String> {
    let left = first_glyph_covering(&after.clusters, focus.0)?;
    let right = last_glyph_covering(&after.clusters, focus.1)?;
    if right > left {
        return Ok(Some((left, right)));
    }
    if matches!(kind, Kind::Join | Kind::Kern) {
        return Ok(None);
    }
    if left > 0 {
        return Ok(Some((left - 1, left)));
    }
    if left + 1 < after.names.len() {
        return Ok(Some((left, left + 1)));
    }
    Ok(None)
}

/// The signed total of a glyph name's `.en-` or `.ex-` adjustments (`diff_units._adjustment`): each `.<side>-ext-N` adds N and each `.<side>-con-N` takes it away. Python's `\d` matches every decimal digit Unicode knows, and this matches the ASCII ones: a glyph name comes from the CFF charset, read a byte to a character, which holds no other decimal digit.
fn adjustment(name: &str, side: &str) -> Result<i64, String> {
    let bytes = name.as_bytes();
    let mut total: i64 = 0;
    let mut at = 0;
    while at < bytes.len() {
        let rest = &name[at..];
        let matched = (|| {
            let after_dot = rest.strip_prefix('.')?;
            let (found_side, after_side) = if let Some(tail) = after_dot.strip_prefix("en") {
                ("en", tail)
            } else {
                ("ex", after_dot.strip_prefix("ex")?)
            };
            let after_dash = after_side.strip_prefix('-')?;
            let (sign, after_kind) = if let Some(tail) = after_dash.strip_prefix("ext") {
                (1, tail)
            } else {
                (-1, after_dash.strip_prefix("con")?)
            };
            let digits_at = after_kind.strip_prefix('-')?;
            let digits = digits_at.len()
                - digits_at
                    .trim_start_matches(|ch: char| ch.is_ascii_digit())
                    .len();
            (digits > 0).then(|| {
                let consumed = rest.len() - digits_at.len() + digits;
                (found_side, sign, &digits_at[..digits], consumed)
            })
        })();
        match matched {
            Some((found_side, sign, digits, consumed)) => {
                if found_side == side {
                    let value: i64 = digits
                        .parse()
                        .map_err(|_| format!("the adjustment in {name} is too large to read"))?;
                    total += sign * value;
                }
                at += consumed;
            }
            None => {
                at += rest.chars().next().map_or(1, char::len_utf8);
            }
        }
    }
    Ok(total)
}

/// A boundary token's kind, for a boundary mark (`diff_units.BOUNDARY_KINDS`).
fn boundary_kind(point: u32) -> Option<&'static str> {
    match point {
        0x0020 => Some("space"),
        0x00B7 => Some("namer-dot"),
        0x200C => Some("zwnj"),
        _ => None,
    }
}

/// What the corpus build reads of a fragment beside its JSON: its id, class, group and code points, and whether it takes no verdict or a machine check approves it.
pub struct FragmentMeta {
    pub id: String,
    pub row_key: String,
    pub class: &'static str,
    pub group: String,
    pub codepoints: Option<Text>,
    pub no_verdict: bool,
    pub ink_identical: bool,
    pub picture_identical: bool,
}

impl FragmentMeta {
    /// Whether a machine check approves the unit (`audit.machine_approved`).
    pub fn machine_approved(&self) -> bool {
        self.ink_identical || self.picture_identical
    }

    /// Whether the unit takes no verdict (`audit.needs_no_verdict`).
    pub fn needs_no_verdict(&self) -> bool {
        self.machine_approved() || self.no_verdict
    }
}

fn names_of<'f>(fonts: &'f Fonts, run: &Run) -> Vec<&'f str> {
    run.names.iter().map(|&name| fonts.name(name)).collect()
}

/// One unit as its shard fragment (`diff_units.fragment`), as the module docstring says.
pub fn fragment(
    unit: &Unit,
    fonts: &Fonts,
    universe: &[String],
) -> Result<(Json, FragmentMeta), String> {
    let (gate, note) = config_badge(&unit.configs, universe);
    let no_verdict = unit.kind.no_verdict();
    let kerning = unit.kerning();
    let mut before_names: Vec<&str> = Vec::new();
    let mut after_names: Vec<&str> = Vec::new();
    let mut before_record = Json::Map(vec![
        ("glyphs".into(), Json::List(Vec::new())),
        ("junctions".into(), Json::List(Vec::new())),
    ]);
    let mut after_record = Json::Map(vec![
        ("cells".into(), Json::List(Vec::new())),
        ("junctions".into(), Json::List(Vec::new())),
        ("extensions".into(), Json::List(Vec::new())),
    ]);
    let mut codepoint_text: Option<String> = None;
    let (mut pair, mut pair_codepoints, mut highlight) = (Json::Null, Json::Null, Json::Null);
    let mut boundary_marks: Vec<Json> = Vec::new();
    let mut diff_positions: Vec<usize> = Vec::new();
    let mut render_groups = vec![Json::Map(vec![(
        "configs".into(),
        Json::strs(&unit.configs),
    )])];
    let (mut ink_identical, mut picture_identical) = (false, false);
    let mut cluster: Option<String> = None;
    if let Some(text) = unit.text.as_deref().filter(|text| !text.is_empty()) {
        codepoint_text = Some(codepoints(text));
        let mut runs = Vec::with_capacity(unit.configs.len());
        for config in &unit.configs {
            runs.push(fonts.runs(text, config, kerning)?);
        }
        let first = runs.first().ok_or("a unit with no configuration")?;
        let (before, after) = (&first[0], &first[1]);
        before_names = names_of(fonts, before);
        after_names = names_of(fonts, after);
        let junction_list = |junctions: &[String]| Json::strs(junctions);
        before_record = Json::Map(vec![
            ("glyphs".into(), Json::strs(&before_names)),
            (
                "junctions".into(),
                junction_list(&fonts.junctions(0, before)),
            ),
        ]);
        let after_junctions = fonts.junctions(1, after);
        let mut extensions = Vec::with_capacity(after_junctions.len());
        for (at, junction) in after_junctions.iter().enumerate() {
            extensions.push(Json::Int(if junction == "break" {
                0
            } else {
                adjustment(after_names[at], "ex")? + adjustment(after_names[at + 1], "en")?
            }));
        }
        after_record = Json::Map(vec![
            ("cells".into(), Json::strs(&after_names)),
            ("junctions".into(), junction_list(&after_junctions)),
            ("extensions".into(), Json::List(extensions)),
        ]);
        let mut groups: Vec<(&[crate::review_ink::Run; 2], Vec<&String>)> = Vec::new();
        for (config, run) in unit.configs.iter().zip(&runs) {
            let same = |known: &[crate::review_ink::Run; 2]| {
                known[0].names == run[0].names
                    && known[0].positions == run[0].positions
                    && known[1].names == run[1].names
                    && known[1].positions == run[1].positions
            };
            match groups.iter_mut().find(|(known, _)| same(known)) {
                Some((_, configs)) => configs.push(config),
                None => groups.push((run, vec![config])),
            }
        }
        render_groups = groups
            .into_iter()
            .map(|(_, configs)| Json::Map(vec![("configs".into(), Json::strs(&configs))]))
            .collect();
        let length = text.len();
        if let Some(span) = focus(fonts, unit, text, before, after)
            && let Some((left, right)) = pair_of(after, span, unit.kind)?
        {
            pair = Json::Map(vec![
                ("left".into(), Json::int(left)),
                ("right".into(), Json::int(right)),
            ]);
            let start = glyph_span(after, left, length).0;
            let end = glyph_span(after, right, length).1;
            pair_codepoints = Json::List(vec![Json::int(start), Json::int(end)]);
            highlight = Json::Map(vec![
                ("before".into(), rect(before, start, end)?),
                ("after".into(), rect(after, start, end)?),
            ]);
            diff_positions = vec![left, right];
        }
        let starts = cluster_starts(after, length);
        let found: BTreeSet<usize> = substitutions(fonts, length, before, after)
            .into_iter()
            .map(|(position, _)| starts[&position].0)
            .collect();
        if !found.is_empty() {
            diff_positions = found.into_iter().collect();
        }
        let pens = pens(after);
        let mut seen: HashSet<u32> = HashSet::new();
        for (index, &cluster_value) in after.clusters.iter().enumerate() {
            if !seen.insert(cluster_value) {
                continue;
            }
            let point = *text
                .get(cluster_value as usize)
                .ok_or_else(|| format!("a cluster of {} is past its text", codepoints(text)))?;
            if let Some(kind) = boundary_kind(point) {
                boundary_marks.push(Json::Map(vec![
                    ("index".into(), Json::int(index)),
                    ("kind".into(), Json::str(kind)),
                    ("x".into(), Json::Int(pens[index])),
                ]));
            }
        }
        if unit.kind != Kind::Provenance {
            ink_identical = fonts.ink_identical(text, &unit.configs, kerning)?;
            picture_identical =
                !ink_identical && fonts.picture_identical(text, &unit.configs, kerning)?;
            if unit.unattributed {
                (ink_identical, picture_identical) = (false, false);
            }
        }
        if !(ink_identical || picture_identical || no_verdict) {
            let mut digests = Vec::with_capacity(unit.configs.len());
            for config in &unit.configs {
                digests.push(fonts.config_diff(text, config, kerning)?.digest()?);
            }
            cluster = Some(cluster_id(&digests)?);
        }
    } else if !no_verdict {
        cluster = Some(structural_cluster(unit)?);
    }
    let content_key = unit_identity(unit, codepoint_text.as_deref(), &before_names, &after_names);
    let id = unit_id_for(&content_key)?;
    let row_key = label(unit);
    let group = group(unit)?;
    let text = unit.text.as_deref().filter(|text| !text.is_empty());
    let json = Json::Map(vec![
        ("id".into(), Json::str(&id)),
        ("content_key".into(), Json::str(&content_key)),
        ("ink_identical".into(), Json::Bool(ink_identical)),
        ("picture_identical".into(), Json::Bool(picture_identical)),
        ("no_verdict".into(), Json::Bool(no_verdict)),
        ("kerning".into(), Json::Bool(kerning)),
        ("cluster".into(), Json::opt_str(cluster)),
        ("class".into(), Json::str(unit.kind.class_id())),
        ("group".into(), Json::str(&group)),
        ("row_key".into(), Json::str(&row_key)),
        (
            "codepoints".into(),
            Json::opt_str(codepoint_text.as_deref()),
        ),
        (
            "text_entities".into(),
            Json::opt_str(text.map(text_entities)),
        ),
        (
            "notation".into(),
            Json::str(text.map_or_else(|| row_key.clone(), notation)),
        ),
        (
            "notation_tokens".into(),
            text.map_or(Json::Null, |text| Json::strs(&notation_tokens(text))),
        ),
        ("configs".into(), Json::strs(&unit.configs)),
        ("config_note".into(), note),
        ("config_gate".into(), gate),
        ("render_groups".into(), Json::List(render_groups)),
        ("kinds".into(), Json::strs(&unit.kinds)),
        ("before".into(), before_record),
        ("after".into(), after_record),
        (
            "diff_positions".into(),
            Json::List(diff_positions.into_iter().map(Json::int).collect()),
        ),
        ("pair".into(), pair),
        ("pair_codepoints".into(), pair_codepoints),
        ("highlight".into(), highlight),
        ("boundary_marks".into(), Json::List(boundary_marks)),
        ("summary".into(), Json::str(summary(unit))),
        ("explain".into(), Json::str(explain(unit))),
        ("provenance".into(), Json::strs(&provenance(unit))),
    ]);
    let meta = FragmentMeta {
        id,
        row_key: row_key.clone(),
        class: unit.kind.class_id(),
        group,
        codepoints: text.map(<[u32]>::to_vec),
        no_verdict,
        ink_identical,
        picture_identical,
    };
    Ok((json, meta))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Captions, tokens and references as `enrich` writes them: letters run together, a boundary token stands apart, and another code point is named by its hexadecimal.
    #[test]
    fn a_text_is_written_as_enrich_writes_it() {
        let text = [0x200C, 0xE652, 0xE679, 0x20, 0xB7, 0xE664, 0xE65D, 0x41];
        assert_eq!(
            notation(&text),
            "\u{25CA}ZWNJ ·Tea·Oy \u{2423} · ·-ing·J\u{2019}ai U+0041"
        );
        assert_eq!(notation_tokens(&text[..3]), ["\u{25CA}ZWNJ", "·Tea", "·Oy"]);
        assert_eq!(text_entities(&[0xE652, 0x20]), "&#xE652;&#x0020;");
        assert_eq!(codepoints(&[0xE652, 0x20, 0x1F600]), "E652:0020:1F600");
    }

    /// A unit id is the content key's first 64 bits in base58, padded to eleven symbols, as `unit_ids.base58_64` spells them.
    #[test]
    fn an_id_spells_the_first_64_bits_in_base58() {
        assert_eq!(base58_64(&"0".repeat(64)).expect("hex"), "11111111111");
        assert_eq!(base58_64(&"f".repeat(64)).expect("hex"), "jpXCZedGfVQ");
        assert_eq!(
            unit_id_for("0000000000000039ffff").expect("hex"),
            "u-1111111111z"
        );
    }

    /// The badge's gate is the smallest conjunction that selects exactly the unit's configurations, most-on first, and its note the clauses joined.
    #[test]
    fn a_badge_names_the_smallest_gate() {
        let universe: Vec<String> = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"]
            .iter()
            .map(|config| (*config).to_owned())
            .collect();
        let configs = |list: &[&str]| {
            list.iter()
                .map(|config| (*config).to_owned())
                .collect::<Vec<String>>()
        };
        assert_eq!(config_badge(&universe, &universe), (Json::Null, Json::Null));
        let (_, note) = config_badge(&configs(&["ss03", "ss03+ss05"]), &universe);
        assert_eq!(note, Json::str("only when ss03 is on"));
        let (_, note) = config_badge(&configs(&["default", "ss04", "ss05", "ss07"]), &universe);
        assert_eq!(note, Json::str("only when ss03 is off"));
        let (_, note) = config_badge(&configs(&["ss05"]), &universe);
        assert_eq!(note, Json::str("only when ss05 is on and ss03 is off"));
        let (gate, note) = config_badge(&configs(&["ss10"]), &universe);
        assert_eq!((gate, note), (Json::Null, Json::str("only under: ss10")));
    }

    /// An adjustment counts each `.en-` or `.ex-` extension and contraction on its side, and nothing else.
    #[test]
    fn adjustments_sum_their_side() {
        assert_eq!(
            adjustment("qsTea.half.en-ext-2.ex-con-1", "en").expect("reads"),
            2
        );
        assert_eq!(
            adjustment("qsTea.half.en-ext-2.ex-con-1", "ex").expect("reads"),
            -1
        );
        assert_eq!(
            adjustment("qsTea.en-ext-1.en-con-3.en-ext", "en").expect("reads"),
            -2
        );
        assert_eq!(adjustment("qsTea.full", "en").expect("reads"), 0);
    }

    /// The combinations come in `itertools.combinations` order.
    #[test]
    fn combinations_come_in_itertools_order() {
        assert_eq!(
            combinations(4, 2),
            [[0, 1], [0, 2], [0, 3], [1, 2], [1, 3], [2, 3]]
        );
        assert_eq!(combinations(3, 0), [Vec::<usize>::new()]);
        assert!(combinations(2, 3).is_empty());
    }
}
