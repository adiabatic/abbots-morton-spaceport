//! The contract check the review corpus build runs over the fragments it writes before it writes the manifest ([`crate::review_corpus`]): each fragment on its own ([`check_unit`]) and the fragments against the manifest's records of them ([`Check`]). It reads the fragments and the manifest as the JSON they are written as, not the units they came from, so it holds the writing to the contract the app reads: `engine/review/build.py`'s checker (`check_unit`, `check_shards`, `check_output_dir`) states the same predicates over a corpus on disk, and the tests hold the corpus the build writes to them. A predicate here reads a value of the type the build writes, where Python's would also take an integer for a boolean or a boolean for an integer.
//!
//! [`check_unit`] checks a fragment's identity (its id the first 64 bits of its content key, [`crate::review_fragment::unit_id_for`]), its machine flags (at most one true), its class, group, row key, text and its alignments, its junctions, its highlight, its configuration badge and render groups, and its cluster (a string exactly on a unit that takes a verdict). [`Check`] takes each class's record and fragments in turn, then the manifest: every id once, each class's unit, machine-approved and machine-check counts its record's, every gate clause's feature glossed, the totals, the machine-approval record, and the triage index, the human units in triage order with each class's batches the slices of it its units occupy.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use crate::pyform::Json;
use crate::review_fragment::{LETTERS, unit_id_for};

/// The table-diff classes, in the manifest's order within a section.
const CLASS_IDS: [&str; 5] = [
    "joins",
    "settlement",
    "glyphs",
    "kerning",
    "provenance-only",
];

/// The classes that take no verdict.
const NO_VERDICT_CLASS_IDS: [&str; 2] = ["kerning", "provenance-only"];

/// The machine checks, in the order the build tries them.
const MACHINE_CHECKS: [&str; 2] = ["ink_identical", "picture_identical"];

/// What a fragment's `kinds` name: the row buckets, the context kind and the glyph kinds.
const KINDS: [&str; 9] = [
    "added",
    "removed",
    "regrouped",
    "changed",
    "provenance-only",
    "context",
    "outline",
    "metrics",
    "anchors",
];

/// How many of a failing check's errors the build prints.
pub const ERRORS_SHOWN: usize = 20;

/// The symbols of a unit id after its `u-`, and their alphabet, base58's.
const ID_SYMBOLS: usize = 11;
const BASE58: &str = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";

fn is_true(value: Option<&Json>) -> bool {
    matches!(value, Some(Json::Bool(true)))
}

fn is_none(value: Option<&Json>) -> bool {
    matches!(value, None | Some(Json::Null))
}

fn nonempty_str(value: Option<&Json>) -> bool {
    value
        .and_then(Json::as_str)
        .is_some_and(|text| !text.is_empty())
}

fn nonempty_list(value: Option<&Json>) -> bool {
    value
        .and_then(Json::as_list)
        .is_some_and(|items| !items.is_empty())
}

/// A value as a diagnostic names it: a string as itself, anything else as Python's `repr` writes it, a missing value as `None`.
fn shown(value: Option<&Json>) -> String {
    match value {
        Some(Json::Str(text)) => text.clone(),
        other => repr(other),
    }
}

/// A value as Python's `repr` writes it, for a diagnostic.
fn repr(value: Option<&Json>) -> String {
    match value {
        None | Some(Json::Null) => "None".to_owned(),
        Some(Json::Bool(true)) => "True".to_owned(),
        Some(Json::Bool(false)) => "False".to_owned(),
        Some(Json::Int(value)) => value.to_string(),
        Some(Json::Tenths(tenths)) => format!("{}.{}", tenths / 10, tenths % 10),
        Some(Json::Float(value)) => crate::pyform::py_float(*value),
        Some(Json::Str(text)) => crate::pystr::repr(text),
        Some(Json::List(items)) => format!(
            "[{}]",
            items
                .iter()
                .map(|item| repr(Some(item)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        Some(Json::Map(items)) => format!(
            "{{{}}}",
            items
                .iter()
                .map(|(key, item)| format!("{}: {}", crate::pystr::repr(key), repr(Some(item))))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// A count map as Python's `repr` writes a `dict` of them.
fn repr_counts<'a>(counts: impl IntoIterator<Item = (&'a str, usize)>) -> String {
    format!(
        "{{{}}}",
        counts
            .into_iter()
            .map(|(key, count)| format!("{}: {count}", crate::pystr::repr(key)))
            .collect::<Vec<_>>()
            .join(", ")
    )
}

/// Whether a value is a unit id: `u-`, then exactly [`ID_SYMBOLS`] base58 symbols.
fn is_content_id(value: Option<&Json>) -> bool {
    value.and_then(Json::as_str).is_some_and(|text| {
        text.strip_prefix("u-").is_some_and(|symbols| {
            symbols.chars().count() == ID_SYMBOLS && symbols.chars().all(|ch| BASE58.contains(ch))
        })
    })
}

/// Whether a fragment has a machine check's flag set.
fn machine_approved(unit: &Json) -> bool {
    MACHINE_CHECKS.iter().any(|check| is_true(unit.get(check)))
}

/// Whether a fragment takes no verdict: a machine check approves it, or its class takes none.
fn needs_no_verdict(unit: &Json) -> bool {
    machine_approved(unit) || is_true(unit.get("no_verdict"))
}

/// Whether a junction is in the vocabulary: `break`, `lig`, `absent`, or `y` and a height in decimal digits.
fn is_junction_token(token: &Json) -> bool {
    token.as_str().is_some_and(|token| {
        ["break", "lig", "absent"].contains(&token)
            || token.strip_prefix('y').is_some_and(|height| {
                !height.is_empty() && height.bytes().all(|byte| byte.is_ascii_digit())
            })
    })
}

/// Whether a value equals the integer `count`.
fn equals_count(value: Option<&Json>, count: usize) -> bool {
    value
        .and_then(Json::as_int)
        .is_some_and(|value| usize::try_from(value).is_ok_and(|value| value == count))
}

/// The errors of one fragment on its own, each naming the fragment's id.
pub fn check_unit(unit: &Json) -> Vec<String> {
    let mut errors = Vec::new();
    let identifier = unit
        .get("id")
        .map_or_else(|| "<missing>".to_owned(), |id| shown(Some(id)));
    let mut need = |condition: bool, message: &str| {
        if !condition {
            errors.push(format!("unit {identifier}: {message}"));
        }
    };
    let approving = MACHINE_CHECKS
        .iter()
        .filter(|check| is_true(unit.get(check)))
        .count();
    let human = !needs_no_verdict(unit);
    let class = unit.get("class").and_then(Json::as_str);
    need(
        is_content_id(unit.get("id")),
        &format!("id must be u- and {ID_SYMBOLS} base58 symbols"),
    );
    for check in MACHINE_CHECKS {
        need(
            matches!(unit.get(check), Some(Json::Bool(_))),
            &format!("{check} must be a bool"),
        );
    }
    let stamp = unit.get("content_key").and_then(Json::as_str);
    need(
        stamp.is_some_and(|stamp| {
            stamp.len() == 64
                && stamp
                    .bytes()
                    .all(|byte| b"0123456789abcdef".contains(&byte))
        }),
        "content_key must be a sha256 hex stamp",
    );
    if let Some(stamp) = stamp.filter(|stamp| stamp.chars().count() == 64) {
        need(
            unit_id_for(stamp).is_ok_and(|id| unit.get("id").and_then(Json::as_str) == Some(&id)),
            "id must be the content key's own",
        );
    }
    need(
        matches!(unit.get("no_verdict"), Some(Json::Bool(_))),
        "no_verdict must be a bool",
    );
    need(
        unit.get("batch").is_none(),
        "a fragment carries no batch; the manifest's human_unit_ids is the index",
    );
    need(
        approving <= 1,
        "at most one machine check may approve a unit",
    );
    for key in [
        "class", "group", "notation", "summary", "row_key", "explain",
    ] {
        need(
            nonempty_str(unit.get(key)),
            &format!("{key} must be a nonempty string"),
        );
    }
    need(
        class.is_some_and(|class| CLASS_IDS.contains(&class)),
        &format!(
            "class must be a table-diff class ({})",
            CLASS_IDS.join(", ")
        ),
    );
    let no_verdict_class = class.is_some_and(|class| NO_VERDICT_CLASS_IDS.contains(&class));
    need(
        unit.get("no_verdict") == Some(&Json::Bool(no_verdict_class)),
        "no_verdict must be true exactly on a unit of a class that takes no verdict",
    );
    need(
        nonempty_list(unit.get("configs")),
        "configs must be a nonempty list",
    );
    need(
        unit.get("config_note").is_some(),
        "config_note must be present",
    );
    let note = unit.get("config_note");
    need(
        is_none(note) || nonempty_str(note),
        "config_note must be null or a nonempty string",
    );
    need(
        unit.get("config_gate").is_some(),
        "config_gate must be present",
    );
    let clauses = unit.get("config_gate");
    need(
        is_none(clauses) || nonempty_list(clauses),
        "config_gate must be null or a nonempty clause list",
    );
    let clause_list = clauses.and_then(Json::as_list).unwrap_or_default();
    for clause in clause_list {
        need(
            clause.is_map()
                && clause.get("feature").and_then(Json::as_str).is_some()
                && clause
                    .get("state")
                    .and_then(Json::as_str)
                    .is_some_and(|state| state == "on" || state == "off")
                && nonempty_str(clause.get("text")),
            "config_gate clauses must carry a feature, an on/off state, and nonempty text",
        );
    }
    if !clause_list.is_empty() {
        let joined = clause_list
            .iter()
            .map(|clause| {
                clause
                    .get("text")
                    .and_then(Json::as_str)
                    .unwrap_or_default()
            })
            .collect::<Vec<_>>()
            .join(" ");
        need(
            note.and_then(Json::as_str) == Some(joined.as_str()),
            "config_note must be the config_gate clause texts joined",
        );
    }
    let groups = unit.get("render_groups");
    need(
        nonempty_list(groups),
        "render_groups must be a nonempty list",
    );
    let mut grouped: Vec<&Json> = Vec::new();
    for group in groups.and_then(Json::as_list).unwrap_or_default() {
        let configs = group.get("configs").and_then(Json::as_list);
        need(
            configs.is_some_and(|configs| !configs.is_empty()),
            "render_groups entries must carry a nonempty configs list",
        );
        grouped.extend(configs.unwrap_or_default());
    }
    if let Some(configs) = unit.get("configs").and_then(Json::as_list)
        && !grouped.is_empty()
    {
        let names = |items: &mut dyn Iterator<Item = &Json>| -> Vec<String> {
            let mut names: Vec<String> = items.map(|item| repr(Some(item))).collect();
            names.sort();
            names
        };
        let distinct: HashSet<String> = grouped.iter().map(|item| repr(Some(item))).collect();
        need(
            distinct.len() == grouped.len()
                && names(&mut grouped.iter().copied()) == names(&mut configs.iter()),
            "render_groups must partition configs exactly",
        );
    }
    let kinds = unit.get("kinds").and_then(Json::as_list);
    let known = |kinds: &[Json]| {
        kinds
            .iter()
            .all(|kind| kind.as_str().is_some_and(|kind| KINDS.contains(&kind)))
    };
    need(
        kinds.is_some_and(|kinds| !kinds.is_empty() && known(kinds)),
        &format!(
            "kinds must be a nonempty list of the row buckets, context and the glyph kinds ({})",
            KINDS.join(", ")
        ),
    );
    need(
        unit.get("provenance").and_then(Json::as_list).is_some(),
        "provenance must be a list",
    );
    need(
        unit.get("boundary_marks").and_then(Json::as_list).is_some(),
        "boundary_marks must be a list",
    );
    for mark in unit
        .get("boundary_marks")
        .and_then(Json::as_list)
        .unwrap_or_default()
    {
        need(
            ["index", "kind", "x"]
                .iter()
                .all(|key| mark.get(key).is_some()),
            "boundary marks must carry index/kind/x",
        );
    }
    let codepoints = unit.get("codepoints").filter(|value| !is_none(Some(value)));
    if let Some(codepoints) = codepoints {
        need(
            codepoints.as_str().is_some_and(|codepoints| {
                codepoints.split(':').all(|part| {
                    !part.is_empty() && part.bytes().all(|byte| b"0123456789ABCDEF".contains(&byte))
                })
            }),
            "codepoints must be colon-joined uppercase hex",
        );
        need(
            unit.get("text_entities")
                .and_then(Json::as_str)
                .is_some_and(|entities| entities.starts_with("&#x") && entities.ends_with(';')),
            "text_entities must be numeric character references",
        );
    } else {
        need(
            [
                "text_entities",
                "notation_tokens",
                "pair",
                "pair_codepoints",
                "highlight",
            ]
            .iter()
            .all(|key| is_none(unit.get(key))),
            "a unit with no text carries no text_entities, notation_tokens, pair, pair_codepoints or highlight",
        );
    }
    let before = unit.get("before");
    let after = unit.get("after");
    fn side_list<'j>(record: Option<&'j Json>, key: &str) -> Option<&'j [Json]> {
        record
            .filter(|record| record.is_map())
            .and_then(|record| record.get(key))
            .and_then(Json::as_list)
    }
    need(
        side_list(before, "glyphs").is_some(),
        "before.glyphs must be a list",
    );
    need(
        side_list(before, "junctions").is_some(),
        "before.junctions must be a list",
    );
    need(
        side_list(after, "cells").is_some(),
        "after.cells must be a list",
    );
    need(
        side_list(after, "junctions").is_some(),
        "after.junctions must be a list",
    );
    need(
        side_list(after, "extensions").is_some(),
        "after.extensions must be a list",
    );
    for (side, record) in [("before", before), ("after", after)] {
        if let Some(junctions) = side_list(record, "junctions") {
            need(
                junctions.iter().all(is_junction_token),
                &format!("{side}.junctions must be break/lig/absent/yN tokens"),
            );
        }
    }
    need(
        unit.get("diff_positions").and_then(Json::as_list).is_some(),
        "diff_positions must be a list",
    );
    let pair = unit.get("pair").filter(|value| !is_none(Some(value)));
    if let Some(pair) = pair {
        let left = pair.get("left").and_then(Json::as_int);
        let right = pair.get("right").and_then(Json::as_int);
        need(
            matches!((left, right), (Some(left), Some(right)) if left < right),
            "pair must be {left, right} with left < right",
        );
    }
    let tokens = unit.get("notation_tokens").and_then(Json::as_list);
    if let (Some(codepoints), Some(tokens)) = (codepoints.and_then(Json::as_str), tokens) {
        need(
            tokens.len() == codepoints.split(':').count(),
            "notation_tokens must align one-to-one with codepoint positions",
        );
    }
    need(
        unit.get("pair_codepoints").is_some(),
        "pair_codepoints must be present",
    );
    let span = unit
        .get("pair_codepoints")
        .filter(|value| !is_none(Some(value)));
    if let Some(span) = span {
        let ends = span.as_list().filter(|ends| ends.len() == 2);
        let values = ends.map(|ends| (ends[0].as_int(), ends[1].as_int()));
        need(
            matches!(values, Some((Some(start), Some(end))) if 0 <= start && start <= end),
            "pair_codepoints must be [start, end] with 0 <= start <= end",
        );
        if let (Some(ends), Some(tokens)) = (ends, tokens) {
            need(
                ends[1].as_int().is_some_and(|end| {
                    usize::try_from(end).map_or(end < 0, |end| end < tokens.len())
                }),
                "pair_codepoints must stay within the codepoint positions",
            );
        }
    }
    let highlight = unit.get("highlight").filter(|value| !is_none(Some(value)));
    if let Some(highlight) = highlight {
        for side in ["before", "after"] {
            let record = highlight.get(side).filter(|record| record.is_map());
            let values = record.map(|record| {
                ["x_min", "x_max", "advance_total"]
                    .map(|key| record.get(key).and_then(Json::as_int))
            });
            need(
                values.is_some_and(|values| values.iter().all(Option::is_some)),
                &format!("highlight.{side} must carry integer x_min/x_max/advance_total"),
            );
            if let Some([Some(low), Some(high), Some(total)]) = values {
                need(
                    low <= high && high <= total,
                    &format!("highlight.{side} must satisfy x_min <= x_max <= advance_total"),
                );
            }
        }
    }
    if pair.is_some() {
        need(
            span.and_then(Json::as_list).is_some() && highlight.is_some_and(Json::is_map),
            "a unit with a pair carries its pair_codepoints and highlight",
        );
    }
    need(unit.get("cluster").is_some(), "cluster must be present");
    let cluster = unit.get("cluster");
    need(
        is_none(cluster)
            || cluster
                .and_then(Json::as_str)
                .is_some_and(|cluster| cluster.starts_with("c-")),
        "cluster must be null or a c-XXXXXXXX signature id",
    );
    if human {
        need(
            cluster.and_then(Json::as_str).is_some(),
            "human units must carry a cluster signature id",
        );
    } else {
        need(
            is_none(cluster),
            "machine-approved and no-verdict units must carry cluster null",
        );
    }
    need(
        kinds.is_some_and(known),
        &format!(
            "kinds must name the row buckets and context ({})",
            KINDS.join(", ")
        ),
    );
    let row_key = unit
        .get("row_key")
        .and_then(Json::as_str)
        .unwrap_or_default();
    let changes: Vec<&str> = row_key.split("; ").collect();
    if let Some(class @ ("joins" | "settlement")) = class {
        need(
            (class == "joins") == changes.iter().any(|change| change.starts_with("join ")),
            "a unit that shows a join row is in joins, and one that shows none is not",
        );
    }
    for (class_id, prefix) in [("glyphs", "glyph "), ("kerning", "kern ")] {
        if class == Some(class_id) {
            need(
                changes.iter().all(|change| change.starts_with(prefix)),
                &format!(
                    "a unit in {class_id} names only {} changes in its row key",
                    prefix.trim()
                ),
            );
        }
    }
    need(
        unit.get("kerning")
            == Some(&Json::Bool(
                class == Some("kerning") || row_key.starts_with("glyph pairs "),
            )),
        "kerning must be true exactly on a unit of the kerning class or of pairs outside Quikscript, which is drawn with kerning on",
    );
    errors
}

/// A human unit as the triage index orders it: its class, its group and its code points.
struct Human {
    class: String,
    group: String,
    codepoints: Option<String>,
}

/// The per-unit and cross-unit checks of a corpus, fed one class at a time: [`Check::class`] with the class's manifest record and its fragments in shard order, then [`Check::finish`] with the manifest. Per unit it keeps only what the cross-unit checks read: its id and, for a human unit, its class, group and code points.
pub struct Check<'a> {
    descriptions: &'a Json,
    batch_size: Option<&'a Json>,
    errors: Vec<String>,
    units: usize,
    rows: i64,
    ids: HashSet<String>,
    machine_by_class: BTreeMap<String, usize>,
    human: HashMap<String, Human>,
}

impl<'a> Check<'a> {
    /// A check against the manifest's `feature_descriptions` and `batch_size`.
    pub fn new(descriptions: &'a Json, batch_size: Option<&'a Json>) -> Self {
        Self {
            descriptions,
            batch_size,
            errors: Vec::new(),
            units: 0,
            rows: 0,
            ids: HashSet::new(),
            machine_by_class: BTreeMap::new(),
            human: HashMap::new(),
        }
    }

    /// Checks one class's fragments, in shard order, against its manifest record `meta`.
    pub fn class<'u>(&mut self, meta: &Json, units: impl IntoIterator<Item = &'u Json>) {
        let class_id = shown(meta.get("id"));
        let known = meta
            .get("id")
            .and_then(Json::as_str)
            .filter(|id| CLASS_IDS.contains(id));
        if known.is_none() {
            self.errors.push(format!(
                "class {class_id}: not a table-diff class ({})",
                CLASS_IDS.join(", ")
            ));
        }
        let takes_none = known.is_some_and(|id| NO_VERDICT_CLASS_IDS.contains(&id));
        if meta.get("no_verdict") != Some(&Json::Bool(takes_none)) {
            self.errors.push(format!(
                "class {class_id}: no_verdict must be {}",
                if takes_none { "true" } else { "false" }
            ));
        }
        let no_verdict = matches!(meta.get("no_verdict"), Some(Json::Bool(true)));
        if no_verdict && nonempty_list(meta.get("batches")) {
            self.errors.push(format!(
                "class {class_id}: a no-verdict class must carry no batches"
            ));
        }
        let mut count = 0;
        let mut machine = 0;
        let mut checks = [0usize; 2];
        for unit in units {
            count += 1;
            let unit_id = shown(unit.get("id"));
            self.errors.extend(check_unit(unit));
            for clause in unit
                .get("config_gate")
                .and_then(Json::as_list)
                .unwrap_or_default()
            {
                let glossed = clause
                    .get("feature")
                    .and_then(Json::as_str)
                    .and_then(|feature| self.descriptions.get(feature))
                    .is_some_and(|text| nonempty_str(Some(text)));
                if clause.is_map() && !glossed {
                    self.errors.push(format!(
                        "unit {unit_id}: config_gate names {}, which the manifest's feature_descriptions does not gloss",
                        repr(clause.get("feature"))
                    ));
                }
            }
            if unit.get("class") != meta.get("id") {
                self.errors.push(format!(
                    "unit {unit_id}: class {} in shard {class_id}",
                    shown(unit.get("class"))
                ));
            }
            if !self.ids.insert(unit_id.clone()) {
                self.errors.push(format!("duplicate unit id {unit_id}"));
            }
            if !needs_no_verdict(unit)
                && let Some(id) = unit.get("id").and_then(Json::as_str)
            {
                self.human.insert(
                    id.to_owned(),
                    Human {
                        class: shown(unit.get("class")),
                        group: unit
                            .get("group")
                            .and_then(Json::as_str)
                            .unwrap_or_default()
                            .to_owned(),
                        codepoints: unit
                            .get("codepoints")
                            .and_then(Json::as_str)
                            .map(str::to_owned),
                    },
                );
            }
            if unit.get("no_verdict") != Some(&Json::Bool(no_verdict)) {
                self.errors.push(format!(
                    "unit {unit_id}: no_verdict {} in a class whose no_verdict is {}",
                    shown(unit.get("no_verdict")),
                    shown(meta.get("no_verdict"))
                ));
            }
            if machine_approved(unit) {
                machine += 1;
                for (at, check) in MACHINE_CHECKS.iter().enumerate() {
                    if is_true(unit.get(check)) {
                        checks[at] += 1;
                    }
                }
            }
        }
        if !equals_count(meta.get("unit_count"), count) {
            self.errors.push(format!(
                "shard {class_id}: {count} units, manifest says {}",
                shown(meta.get("unit_count"))
            ));
        }
        if !equals_count(meta.get("machine_approved_count"), machine) {
            self.errors.push(format!(
                "class {class_id}: {machine} machine-approved units, manifest says {}",
                shown(meta.get("machine_approved_count"))
            ));
        }
        if let Some(Json::Map(declared)) = meta.get("machine_checks") {
            let same = declared.len() == MACHINE_CHECKS.len()
                && MACHINE_CHECKS.iter().zip(checks).all(|(check, count)| {
                    equals_count(
                        meta.get("machine_checks").and_then(|map| map.get(check)),
                        count,
                    )
                });
            if !same {
                self.errors.push(format!(
                    "class {class_id}: machine_checks {} != {} in the shards",
                    repr(meta.get("machine_checks")),
                    repr_counts(MACHINE_CHECKS.iter().copied().zip(checks))
                ));
            }
        }
        if machine > 0 {
            self.machine_by_class.insert(class_id, machine);
        }
        self.units += count;
        self.rows += meta.get("row_count").and_then(Json::as_int).unwrap_or(0);
    }

    /// The cross-unit checks against the manifest's totals, machine-approval record and triage index, and every error found, in the order found.
    pub fn finish(mut self, manifest: &Json) -> Vec<String> {
        let totals = manifest.get("totals");
        let total = |key: &str| totals.and_then(|totals| totals.get(key));
        if !equals_count(total("units"), self.units) {
            self.errors.push(format!(
                "totals.units {} != {} shard units",
                shown(total("units")),
                self.units
            ));
        }
        if total("rows").and_then(Json::as_int) != Some(self.rows) {
            self.errors.push(format!(
                "totals.rows {} != {} summed class rows",
                shown(total("rows")),
                self.rows
            ));
        }
        let recorded = manifest.get("human_unit_ids").and_then(Json::as_list);
        let index: Vec<&str> = recorded
            .unwrap_or_default()
            .iter()
            .filter_map(Json::as_str)
            .collect();
        let index_valid = recorded.is_some_and(|recorded| recorded.len() == index.len());
        let human_ids: BTreeSet<&str> = self.human.keys().map(String::as_str).collect();
        let index_set: BTreeSet<&str> = index.iter().copied().collect();
        if index_valid && index_set != human_ids {
            self.errors
                .push("human_unit_ids does not match the shards' human units".to_owned());
        }
        let machine = manifest.get("machine_approved");
        let machine_units: usize = self.machine_by_class.values().sum();
        if !equals_count(
            machine.and_then(|record| record.get("units")),
            machine_units,
        ) {
            self.errors.push(format!(
                "machine_approved.units {} != {machine_units} machine-approved shard units",
                shown(machine.and_then(|record| record.get("units")))
            ));
        }
        let by_class = machine.and_then(|record| record.get("by_class"));
        let by_class_same = match by_class {
            Some(Json::Map(items)) => {
                items.len() == self.machine_by_class.len()
                    && items.iter().all(|(class, count)| {
                        self.machine_by_class
                            .get(class)
                            .is_some_and(|seen| equals_count(Some(count), *seen))
                    })
            }
            None | Some(Json::Null) => self.machine_by_class.is_empty(),
            Some(_) => false,
        };
        if !by_class_same {
            self.errors.push(
                "machine_approved.by_class does not match the shards' machine-approved counts"
                    .to_owned(),
            );
        }
        let classes = manifest
            .get("classes")
            .and_then(Json::as_list)
            .unwrap_or_default();
        if index_valid && index_set == human_ids {
            let mut class_index: HashMap<String, usize> = HashMap::new();
            for (at, meta) in classes.iter().enumerate() {
                class_index.insert(shown(meta.get("id")), at);
            }
            let key = |id: &str| -> (usize, Vec<i64>, usize, Vec<u32>, String) {
                let human = &self.human[id];
                let ranks = human
                    .group
                    .split(':')
                    .map(|name| {
                        LETTERS
                            .iter()
                            .find(|(_, family)| *family == name)
                            .map_or(1_000_000, |(code, _)| i64::from(*code))
                    })
                    .collect();
                let codepoints: Vec<u32> = human
                    .codepoints
                    .as_deref()
                    .filter(|codepoints| !codepoints.is_empty())
                    .map(|codepoints| {
                        codepoints
                            .split(':')
                            .map(|part| u32::from_str_radix(part, 16).unwrap_or(u32::MAX))
                            .collect()
                    })
                    .unwrap_or_default();
                (
                    class_index
                        .get(&human.class)
                        .copied()
                        .unwrap_or(class_index.len()),
                    ranks,
                    codepoints.len(),
                    codepoints,
                    id.to_owned(),
                )
            };
            let mut ordered: Vec<&str> = human_ids.iter().copied().collect();
            ordered.sort_by_cached_key(|id| key(id));
            if index != ordered {
                self.errors.push(
                    "human_unit_ids is not the triage-ordered sequence of the shards' human units"
                        .to_owned(),
                );
            }
        }
        let batch_size = self
            .batch_size
            .and_then(Json::as_int)
            .and_then(|size| usize::try_from(size).ok())
            .filter(|size| *size > 0);
        if batch_size.is_none() {
            self.errors.push(format!(
                "batch_size {} is not a positive integer",
                shown(self.batch_size)
            ));
        }
        if let (true, Some(batch_size)) = (index_valid, batch_size) {
            let mut occupied: HashMap<&str, BTreeSet<usize>> = HashMap::new();
            for (position, id) in index.iter().enumerate() {
                if let Some(human) = self.human.get(*id) {
                    occupied
                        .entry(human.class.as_str())
                        .or_default()
                        .insert(position / batch_size);
                }
            }
            let mut wrong = Vec::new();
            for meta in classes {
                let class_id = shown(meta.get("id"));
                let expected: Vec<Json> = occupied
                    .get(class_id.as_str())
                    .map(|batches| batches.iter().map(|batch| Json::int(*batch)).collect())
                    .unwrap_or_default();
                if meta.get("batches").and_then(Json::as_list) != Some(expected.as_slice()) {
                    wrong.push(format!(
                        "class {class_id}: batches {} are not the slices of {batch_size} its units occupy in human_unit_ids",
                        repr(meta.get("batches"))
                    ));
                }
            }
            self.errors.extend(wrong);
            if !equals_count(total("batches"), index.len().div_ceil(batch_size)) {
                self.errors.push(
                    "totals.batches does not count the slices human_unit_ids partitions into"
                        .to_owned(),
                );
            }
        }
        self.errors
    }
}

/// The message a failing check ends the build with: its first [`ERRORS_SHOWN`] errors.
pub fn failure(errors: &[String]) -> String {
    let shown: Vec<&str> = errors
        .iter()
        .take(ERRORS_SHOWN)
        .map(String::as_str)
        .collect();
    format!("contract check failed:\n{}", shown.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A human join unit that passes every predicate, as the build writes one.
    fn unit() -> Json {
        let key = "0123456789abcdef".repeat(4);
        let id = unit_id_for(&key).expect("an id");
        let rect = |high: i64| {
            Json::Map(vec![
                ("x_min".into(), Json::Int(0)),
                ("x_max".into(), Json::Int(high)),
                ("advance_total".into(), Json::Int(400)),
            ])
        };
        Json::Map(vec![
            ("id".into(), Json::str(id)),
            ("content_key".into(), Json::str(key)),
            ("ink_identical".into(), Json::Bool(false)),
            ("picture_identical".into(), Json::Bool(false)),
            ("no_verdict".into(), Json::Bool(false)),
            ("class".into(), Json::str("joins")),
            ("group".into(), Json::str("qsUtter:qsTea")),
            (
                "notation".into(),
                Json::str("\u{b7}Day\u{b7}Utter\u{b7}Tea"),
            ),
            ("summary".into(), Json::str("a summary")),
            (
                "row_key".into(),
                Json::str("join qsDay_qsUtter.full.ex-y5 + qsTea.half.en-y5: none -> x-height+0"),
            ),
            ("explain".into(), Json::str("an explanation")),
            ("configs".into(), Json::strs(&["default", "ss04"])),
            ("config_note".into(), Json::str("only when ss03 is off")),
            (
                "config_gate".into(),
                Json::List(vec![Json::Map(vec![
                    ("feature".into(), Json::str("ss03")),
                    ("state".into(), Json::str("off")),
                    ("text".into(), Json::str("only when ss03 is off")),
                ])]),
            ),
            (
                "render_groups".into(),
                Json::List(vec![Json::Map(vec![(
                    "configs".into(),
                    Json::strs(&["ss04", "default"]),
                )])]),
            ),
            ("kinds".into(), Json::strs(&["added"])),
            ("provenance".into(), Json::List(Vec::new())),
            (
                "boundary_marks".into(),
                Json::List(vec![Json::Map(vec![
                    ("index".into(), Json::Int(0)),
                    ("kind".into(), Json::str("space")),
                    ("x".into(), Json::Int(0)),
                ])]),
            ),
            ("codepoints".into(), Json::str("E653:E67A:E652")),
            (
                "text_entities".into(),
                Json::str("&#xE653;&#xE67A;&#xE652;"),
            ),
            (
                "notation_tokens".into(),
                Json::strs(&["\u{b7}Day", "\u{b7}Utter", "\u{b7}Tea"]),
            ),
            (
                "pair".into(),
                Json::Map(vec![
                    ("left".into(), Json::Int(0)),
                    ("right".into(), Json::Int(1)),
                ]),
            ),
            (
                "pair_codepoints".into(),
                Json::List(vec![Json::Int(0), Json::Int(2)]),
            ),
            (
                "highlight".into(),
                Json::Map(vec![
                    ("before".into(), rect(300)),
                    ("after".into(), rect(250)),
                ]),
            ),
            (
                "before".into(),
                Json::Map(vec![
                    ("glyphs".into(), Json::strs(&["a", "b"])),
                    ("junctions".into(), Json::strs(&["y5"])),
                ]),
            ),
            (
                "after".into(),
                Json::Map(vec![
                    ("cells".into(), Json::strs(&["a", "c"])),
                    ("junctions".into(), Json::strs(&["break"])),
                    ("extensions".into(), Json::List(Vec::new())),
                ]),
            ),
            ("diff_positions".into(), Json::List(vec![Json::Int(1)])),
            ("cluster".into(), Json::str("c-0123abcd")),
            ("kerning".into(), Json::Bool(false)),
        ])
    }

    fn with(unit: &Json, key: &str, value: Option<Json>) -> Json {
        let Json::Map(items) = unit else {
            panic!("a fragment is a mapping")
        };
        let mut items: Vec<(String, Json)> = items
            .iter()
            .filter(|(name, _)| name != key)
            .cloned()
            .collect();
        if let Some(value) = value {
            items.push((key.to_owned(), value));
        }
        Json::Map(items)
    }

    fn fails(unit: &Json, phrase: &str) -> bool {
        check_unit(unit).iter().any(|error| error.contains(phrase))
    }

    /// The model fragment passes, and each field broken alone fails the predicate that reads it, the id's and the stamp's among them, the badge's, the band's and the class's agreement with the row key.
    #[test]
    fn each_unit_predicate_fails_on_its_own() {
        let good = unit();
        assert_eq!(check_unit(&good), Vec::<String>::new());
        let other_id = unit_id_for(&"f".repeat(64)).expect("an id");
        for (key, value, phrase) in [
            ("id", Some(Json::str(other_id)), "the content key's own"),
            ("id", Some(Json::str("u-0OIl")), "u- and 11 base58 symbols"),
            ("content_key", Some(Json::str("XYZ")), "sha256 hex stamp"),
            ("batch", Some(Json::Int(0)), "carries no batch"),
            (
                "ink_identical",
                Some(Json::Bool(true)),
                "must carry cluster null",
            ),
            (
                "ink_identical",
                Some(Json::str("no")),
                "ink_identical must be a bool",
            ),
            (
                "picture_identical",
                None,
                "picture_identical must be a bool",
            ),
            ("class", Some(Json::str("changed")), "table-diff class"),
            (
                "class",
                Some(Json::str("settlement")),
                "a unit that shows a join row is in joins",
            ),
            (
                "no_verdict",
                Some(Json::Bool(true)),
                "no_verdict must be true exactly",
            ),
            (
                "config_note",
                Some(Json::str("only when ss04 is on")),
                "the config_gate clause texts joined",
            ),
            (
                "config_gate",
                Some(Json::List(Vec::new())),
                "null or a nonempty clause list",
            ),
            ("config_note", None, "config_note must be present"),
            (
                "render_groups",
                Some(Json::List(vec![Json::Map(vec![(
                    "configs".into(),
                    Json::strs(&["default"]),
                )])])),
                "partition configs exactly",
            ),
            ("kinds", Some(Json::strs(&["moved"])), "kinds must name"),
            (
                "boundary_marks",
                Some(Json::List(vec![Json::Map(Vec::new())])),
                "index/kind/x",
            ),
            ("codepoints", Some(Json::str("e653")), "uppercase hex"),
            (
                "text_entities",
                Some(Json::str("E653")),
                "numeric character references",
            ),
            (
                "notation_tokens",
                Some(Json::strs(&["\u{b7}Day"])),
                "align one-to-one",
            ),
            (
                "pair",
                Some(Json::Map(vec![
                    ("left".into(), Json::Int(1)),
                    ("right".into(), Json::Int(1)),
                ])),
                "left < right",
            ),
            (
                "pair_codepoints",
                Some(Json::List(vec![Json::Int(2), Json::Int(1)])),
                "0 <= start <= end",
            ),
            (
                "pair_codepoints",
                Some(Json::List(vec![Json::Int(0), Json::Int(3)])),
                "stay within the codepoint positions",
            ),
            (
                "highlight",
                Some(Json::Null),
                "carries its pair_codepoints and highlight",
            ),
            (
                "highlight",
                Some(Json::Map(vec![("before".into(), Json::Map(Vec::new()))])),
                "highlight.before must carry integer",
            ),
            (
                "before",
                Some(Json::Map(vec![
                    ("glyphs".into(), Json::List(Vec::new())),
                    ("junctions".into(), Json::strs(&["y5+y0"])),
                ])),
                "before.junctions must be break/lig/absent/yN tokens",
            ),
            (
                "after",
                Some(Json::Map(Vec::new())),
                "after.cells must be a list",
            ),
            ("diff_positions", None, "diff_positions must be a list"),
            ("cluster", Some(Json::str("x")), "c-XXXXXXXX"),
            ("cluster", None, "cluster must be present"),
            (
                "kerning",
                Some(Json::Bool(true)),
                "kerning must be true exactly",
            ),
        ] {
            assert!(fails(&with(&good, key, value), phrase), "{key}: {phrase}");
        }
        let textless = [
            "codepoints",
            "text_entities",
            "notation_tokens",
            "pair_codepoints",
            "highlight",
        ]
        .iter()
        .fold(good.clone(), |unit, key| with(&unit, key, Some(Json::Null)));
        assert!(fails(&textless, "a unit with no text carries no"));
        assert!(!fails(
            &with(&textless, "pair", Some(Json::Null)),
            "a unit with no text"
        ));
    }

    /// The class record's counts, the gate's gloss, the totals, the machine-approval record and the triage index are each held to the fragments.
    #[test]
    fn each_corpus_predicate_fails_on_its_own() {
        let good = unit();
        let id = good
            .get("id")
            .and_then(Json::as_str)
            .expect("an id")
            .to_owned();
        let meta = |batches: Vec<Json>, units: i64| {
            Json::Map(vec![
                ("id".into(), Json::str("joins")),
                ("no_verdict".into(), Json::Bool(false)),
                ("unit_count".into(), Json::Int(units)),
                ("row_count".into(), Json::Int(2)),
                ("machine_approved_count".into(), Json::Int(0)),
                (
                    "machine_checks".into(),
                    Json::Map(vec![
                        ("ink_identical".into(), Json::Int(0)),
                        ("picture_identical".into(), Json::Int(0)),
                    ]),
                ),
                ("batches".into(), Json::List(batches)),
            ])
        };
        let manifest = |meta: Json, index: Vec<&str>, units: i64, batches: i64| {
            Json::Map(vec![
                ("classes".into(), Json::List(vec![meta])),
                ("human_unit_ids".into(), Json::strs(&index)),
                (
                    "totals".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(units)),
                        ("rows".into(), Json::Int(2)),
                        ("batches".into(), Json::Int(batches)),
                    ]),
                ),
                (
                    "machine_approved".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(0)),
                        ("by_class".into(), Json::Map(Vec::new())),
                    ]),
                ),
            ])
        };
        let glossed = Json::Map(vec![("ss03".into(), Json::str("a set"))]);
        let size = Json::Int(300);
        let run = |meta: &Json, manifest: &Json, glossary: &Json, units: &[Json]| {
            let mut check = Check::new(glossary, Some(&size));
            check.class(meta, units);
            check.finish(manifest)
        };
        let fine = meta(vec![Json::Int(0)], 1);
        assert_eq!(
            run(
                &fine,
                &manifest(fine.clone(), vec![&id], 1, 1),
                &glossed,
                std::slice::from_ref(&good)
            ),
            Vec::<String>::new()
        );
        let cases: [(Json, Json, Json, Vec<Json>, &str); 7] = [
            (
                fine.clone(),
                manifest(fine.clone(), vec![&id], 1, 1),
                Json::Map(Vec::new()),
                vec![good.clone()],
                "does not gloss",
            ),
            (
                meta(vec![Json::Int(0)], 2),
                manifest(fine.clone(), vec![&id], 1, 1),
                glossed.clone(),
                vec![good.clone()],
                "1 units, manifest says 2",
            ),
            (
                fine.clone(),
                manifest(fine.clone(), vec![&id], 2, 1),
                glossed.clone(),
                vec![good.clone()],
                "totals.units 2 != 1",
            ),
            (
                fine.clone(),
                manifest(fine.clone(), vec![], 1, 0),
                glossed.clone(),
                vec![good.clone()],
                "does not match the shards' human units",
            ),
            (
                meta(vec![Json::Int(1)], 1),
                manifest(meta(vec![Json::Int(1)], 1), vec![&id], 1, 1),
                glossed.clone(),
                vec![good.clone()],
                "are not the slices of 300",
            ),
            (
                fine.clone(),
                manifest(fine.clone(), vec![&id], 1, 2),
                glossed.clone(),
                vec![good.clone()],
                "totals.batches",
            ),
            (
                fine.clone(),
                manifest(fine.clone(), vec![&id, &id], 2, 1),
                glossed.clone(),
                vec![good.clone(), good.clone()],
                "duplicate unit id",
            ),
        ];
        for (meta, manifest, glossary, units, phrase) in cases {
            let errors = run(&meta, &manifest, &glossary, &units);
            assert!(
                errors.iter().any(|error| error.contains(phrase)),
                "{phrase}: {errors:?}"
            );
        }
        let approved = with(
            &with(&good, "ink_identical", Some(Json::Bool(true))),
            "cluster",
            Some(Json::Null),
        );
        let errors = run(
            &fine,
            &manifest(fine.clone(), vec![], 1, 0),
            &glossed,
            &[approved],
        );
        assert!(
            errors
                .iter()
                .any(|error| error.contains("1 machine-approved units, manifest says 0")),
            "{errors:?}"
        );
        assert!(
            errors
                .iter()
                .any(|error| error.contains("machine_approved.units 0 != 1")),
            "{errors:?}"
        );
        assert!(errors.iter().any(|error| error.contains("machine_checks {'ink_identical': 0, 'picture_identical': 0} != {'ink_identical': 1, 'picture_identical': 0}")), "{errors:?}");
        assert!(
            errors
                .iter()
                .any(|error| error.contains("by_class does not match")),
            "{errors:?}"
        );
    }

    /// Two human units out of triage order: the later family's group first.
    #[test]
    fn the_index_is_held_to_the_triage_order() {
        let first = unit();
        let key = "fedcba9876543210".repeat(4);
        let second = with(
            &with(
                &with(&first, "content_key", Some(Json::str(&key))),
                "id",
                Some(Json::str(unit_id_for(&key).expect("an id"))),
            ),
            "group",
            Some(Json::str("qsPea:qsPea")),
        );
        let ids: Vec<String> = [&first, &second]
            .iter()
            .map(|unit| {
                unit.get("id")
                    .and_then(Json::as_str)
                    .expect("an id")
                    .to_owned()
            })
            .collect();
        let meta = Json::Map(vec![
            ("id".into(), Json::str("joins")),
            ("no_verdict".into(), Json::Bool(false)),
            ("unit_count".into(), Json::Int(2)),
            ("row_count".into(), Json::Int(2)),
            ("machine_approved_count".into(), Json::Int(0)),
            ("batches".into(), Json::List(vec![Json::Int(0)])),
        ]);
        let manifest = |index: &[&String]| {
            Json::Map(vec![
                ("classes".into(), Json::List(vec![meta.clone()])),
                ("human_unit_ids".into(), Json::strs(index)),
                (
                    "totals".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(2)),
                        ("rows".into(), Json::Int(2)),
                        ("batches".into(), Json::Int(1)),
                    ]),
                ),
                (
                    "machine_approved".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(0)),
                        ("by_class".into(), Json::Map(Vec::new())),
                    ]),
                ),
            ])
        };
        let glossary = Json::Map(vec![("ss03".into(), Json::str("a set"))]);
        let size = Json::Int(300);
        let errors = |index: &[&String]| {
            let mut check = Check::new(&glossary, Some(&size));
            check.class(&meta, [&first, &second]);
            check.finish(&manifest(index))
        };
        assert_eq!(errors(&[&ids[1], &ids[0]]), Vec::<String>::new());
        assert!(
            errors(&[&ids[0], &ids[1]])
                .iter()
                .any(|error| error.contains("triage-ordered"))
        );
        assert!(failure(&vec!["x".to_owned(); 30]).lines().count() == ERRORS_SHOWN + 1);
    }

    /// Three hand edits of a corpus that Python's checker refuses are refused here too: a class record that says, with an integer, that a class taking verdicts takes none; a batch size written as a boolean; and code points with an empty part, which Python's reports as a contract error.
    #[test]
    fn hand_edits_the_python_checker_refuses_are_refused() {
        let good = unit();
        assert!(fails(
            &with(&good, "codepoints", Some(Json::str("E653::E652"))),
            "codepoints must be colon-joined uppercase hex"
        ));
        let id = good
            .get("id")
            .and_then(Json::as_str)
            .expect("an id")
            .to_owned();
        let meta = |no_verdict: Json| {
            Json::Map(vec![
                ("id".into(), Json::str("joins")),
                ("no_verdict".into(), no_verdict),
                ("unit_count".into(), Json::Int(1)),
                ("row_count".into(), Json::Int(2)),
                ("machine_approved_count".into(), Json::Int(0)),
                ("batches".into(), Json::List(vec![Json::Int(0)])),
            ])
        };
        let manifest = |meta: Json| {
            Json::Map(vec![
                ("classes".into(), Json::List(vec![meta])),
                ("human_unit_ids".into(), Json::strs(&[&id])),
                (
                    "totals".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(1)),
                        ("rows".into(), Json::Int(2)),
                        ("batches".into(), Json::Int(1)),
                    ]),
                ),
                (
                    "machine_approved".into(),
                    Json::Map(vec![
                        ("units".into(), Json::Int(0)),
                        ("by_class".into(), Json::Map(Vec::new())),
                    ]),
                ),
            ])
        };
        let glossary = Json::Map(vec![("ss03".into(), Json::str("a set"))]);
        let errors = |meta: Json, size: &Json| {
            let mut check = Check::new(&glossary, Some(size));
            check.class(&meta, std::slice::from_ref(&good));
            check.finish(&manifest(meta))
        };
        assert_eq!(
            errors(meta(Json::Bool(false)), &Json::Int(300)),
            Vec::<String>::new()
        );
        assert!(
            errors(meta(Json::Int(1)), &Json::Int(300))
                .iter()
                .any(|error| error.contains("no_verdict must be false"))
        );
        assert!(
            errors(meta(Json::Bool(false)), &Json::Bool(true))
                .iter()
                .any(|error| error.contains("batch_size True is not a positive integer"))
        );
    }
}
