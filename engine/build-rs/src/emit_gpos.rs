//! GPOS emission: the `curs` feature's cursive lookups, one for each height of [`CURS_HEIGHT_YS`] that has anchors, the registrations read-back checks them against, and the kern lookup's plan and text.
//!
//! **Cursive registrations.** Each glyph of the settled cells, the raw glyphs, the copies and the cosmetic copies, in that order, registers at each height of [`CURS_HEIGHT_YS`] where it has an entry (its coverage-only entry when it has no live one) or an exit, each anchor in font units, `((x + 1) × 50, y × 50)`, and a later glyph of one name replaces an earlier one's pair. Then every locked cell, one whose adjustments hold `locked`, registers `(None, None)` at each height where one of its rune's stances declares an entry row, unless it has a pair there already. The `curs` text lists each height's registrations by glyph name and leaves out a height with none. A registry that declares a height [`CURS_HEIGHT_YS`] does not list is refused, and so is a glyph whose entry, coverage-only entry or exit lies at one: the `curs` text would leave the registration out, and the font would never join there.
//!
//! **The kern lookup** is one chained-context lookup (GPOS type 8), not a pair lookup, and comes after the cursive lookups in the lookup list. HarfBuzz skips a ZWNJ when it matches GPOS input, so a pair lookup kerns across one; CoreText does not skip it, so the same pair lookup leaves a pair across a ZWNJ unkerned there. A chained-context lookup holds, for each kerned case, a rule for the adjacent pair and a rule with one explicit `uni200C` between the two glyphs, and a shaper applies the first rule of a lookup that matches: HarfBuzz matches the adjacent rule across a ZWNJ and never reaches the second, and CoreText matches the second. So a pair across one ZWNJ kerns once in both, which is the author's ruling that a break at a ZWNJ looks like any other break between the same two shapes. Each rule invokes a single-adjustment value lookup, one for each distinct value, which moves the first glyph's advance by that value. With no pair to kern, the rune feature text has no `kern` feature. The full font's `kern` feature also holds the Latin kern lookups the compile writes ahead of the rune features (engine/build-rs/src/latin_fea.rs), before every `curs` lookup, and read-back tells the two apart by that place (`kern_partition` in engine/build-rs/src/readback_gpos.rs).
//!
//! **The kern lookup's rules** are grouped to keep their count down. The leading sides whose rows (each following side with its value in font units, over the facing pairs whose value is not 0) are the same form one group; the groups come in the order of their leading sides' names, sorted, and each group's rules in the order of their values: for each value, one rule from the group's glyphs to the glyphs of the following sides that take it. A glyph's sides are the kern stage's (`kern.KernResolution.glyph_sides`, [`crate::kern_stage::KernSides`]). A rule would move a join, and the plan is refused, when a settled cell's glyph it adjusts has an exit anchor or one it reads after the adjusted glyph has an entry anchor, live or coverage-only. A pair's value past a kern value's 16 bits is refused too, naming its sides; the rune schema's bound on `by` keeps a rune file's record far inside it.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use ams_kernel::hash::HashMap;
use ams_kernel::kern_input::GlyphRecord;

use crate::kern_stage::KernSides;
use crate::view::{Cell, View};

/// Font units a pixel.
pub const PIXEL: i64 = 50;
/// The pixels an anchor's x is shifted by, the ink's offset in its glyph.
pub const INK_X_OFFSET: i64 = 1;
/// The heights, in pixels, of the `curs` lookups, in their order, which are the registry's `heights`. [`cursive_registrations`] refuses a registry with another, and an anchor at another.
pub const CURS_HEIGHT_YS: [i64; 4] = [0, 5, 6, 8];
const ZWNJ_GLYPH: &str = "uni200C";
/// The kern lookup's name, and the feature it is registered under.
const KERN_LOOKUP: &str = "qs_kern";
const KERN_FEATURE: &str = "kern";
/// The behavior-class tokens the kern lookup adds when it has a rule, its two rule shapes, which the conformance sweep's and the deep sweep's keys hash (`artifact_cycle.deep_sweep_skip_lines`).
pub const KERN_BEHAVIOR_CLASSES: [&str; 2] = ["kern:adjacent", "kern:one-zwnj"];

/// A group of leading sides with one row: the row, each following side's name with its value, sorted, and the leading sides.
type Group<'s> = (Vec<(&'s str, i64)>, Vec<usize>);

/// An anchor in font units.
pub type Anchor = Option<(i64, i64)>;

/// Per height, ascending, every glyph's `(entry, exit)` in name order. Every height of [`CURS_HEIGHT_YS`] is listed, with no glyph where none registers.
pub type Registrations = BTreeMap<i64, BTreeMap<String, (Anchor, Anchor)>>;

/// One rule pair of the kern lookup.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernRule {
    pub lead_class: String,
    pub lead: Vec<String>,
    pub follow_class: String,
    pub follow: Vec<String>,
    pub value: i64,
}

fn units(anchor: Option<(i64, i64)>) -> Anchor {
    anchor.map(|(x, y)| ((x + INK_X_OFFSET) * PIXEL, y * PIXEL))
}

fn pair_repr((x, y): (i64, i64)) -> String {
    format!("({x}, {y})")
}

/// The registrations of `glyphs`, in the order the module docstring gives, as the module docstring says, or the message of its refusal.
pub fn cursive_registrations(
    view: View<'_>,
    glyphs: &[(&Cell, &GlyphRecord)],
) -> Result<Registrations, String> {
    let listed = || {
        let heights: Vec<String> = CURS_HEIGHT_YS.iter().map(i64::to_string).collect();
        format!(
            "CURS_HEIGHT_YS lists {}, and no curs lookup is written for another",
            heights.join(", ")
        )
    };
    if let Some((name, y)) = view
        .heights()
        .into_iter()
        .find(|(_, y)| !CURS_HEIGHT_YS.contains(y))
    {
        return Err(format!(
            "the registry's height {name} is at y {y}: {}",
            listed()
        ));
    }
    let mut per_height: Registrations = CURS_HEIGHT_YS
        .iter()
        .map(|y| (*y, BTreeMap::new()))
        .collect();
    for (_, record) in glyphs {
        for (side, anchor) in [
            ("a cursive entry", record.entry),
            ("a coverage-only entry", record.entry_curs_only),
            ("a cursive exit", record.exit),
        ] {
            if let Some((x, y)) = anchor.filter(|(_, y)| !CURS_HEIGHT_YS.contains(y)) {
                return Err(format!(
                    "{} carries {side} at {}: {}",
                    record.name,
                    pair_repr((x, y)),
                    listed()
                ));
            }
        }
        for y in CURS_HEIGHT_YS {
            let entry = match (record.entry, record.entry_curs_only) {
                (Some(entry), _) if entry.1 == y => Some(entry),
                (_, Some(entry)) if entry.1 == y => Some(entry),
                _ => None,
            };
            let exit = record.exit.filter(|exit| exit.1 == y);
            if entry.is_none() && exit.is_none() {
                continue;
            }
            per_height
                .entry(y)
                .or_default()
                .insert(record.name.clone(), (units(entry), units(exit)));
        }
    }
    for (cell, record) in glyphs {
        if !cell.adjustments.iter().any(|token| token == "locked") {
            continue;
        }
        let Some(rune) = view.rune(&cell.rune) else {
            continue;
        };
        for (_, stance) in rune.stances.iter() {
            for (height, _) in stance.surface.entries.iter() {
                let Some(y) = view.height_y(view.text(*height)) else {
                    continue;
                };
                per_height
                    .entry(y)
                    .or_default()
                    .entry(record.name.clone())
                    .or_insert((None, None));
            }
        }
    }
    Ok(per_height)
}

fn anchor_text(anchor: Anchor) -> String {
    anchor.map_or_else(
        || "<anchor NULL>".to_owned(),
        |(x, y)| format!("<anchor {x} {y}>"),
    )
}

/// The `curs` feature over the registrations.
pub fn emit_curs(registrations: &Registrations) -> String {
    let mut blocks: Vec<String> = Vec::new();
    for y in CURS_HEIGHT_YS {
        let Some(glyphs) = registrations.get(&y).filter(|glyphs| !glyphs.is_empty()) else {
            continue;
        };
        let mut block = format!("    lookup qs_cursive_y{y} {{\n");
        for (position, (name, (entry, exit))) in glyphs.iter().enumerate() {
            if position > 0 {
                block.push('\n');
            }
            let _ = write!(
                block,
                "        pos cursive {name} {} {};",
                anchor_text(*entry),
                anchor_text(*exit)
            );
        }
        let _ = write!(block, "\n    }} qs_cursive_y{y};");
        blocks.push(block);
    }
    format!("feature curs {{\n{}\n}} curs;\n", blocks.join("\n"))
}

/// The name of the lookup that moves an advance by `value`.
pub fn value_lookup_name(value: i64) -> String {
    format!(
        "qs_kern_value_{}{}",
        if value < 0 { 'm' } else { 'p' },
        value.unsigned_abs()
    )
}

/// The anchors of a settled cell's glyph that decide whether the kern lookup may name it, in pixels.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Ends {
    /// The entry anchor, live or coverage-only.
    pub entry: Option<(i64, i64)>,
    pub exit: Option<(i64, i64)>,
}

/// Each glyph's [`Ends`] by its name.
pub fn ends(cells: &[(Cell, GlyphRecord)]) -> HashMap<&str, Ends> {
    cells
        .iter()
        .map(|(_, record)| {
            let ends = Ends {
                entry: record.entry.or(record.entry_curs_only),
                exit: record.exit,
            };
            (record.name.as_str(), ends)
        })
        .collect()
}

/// The kern lookup's rules, or `KernPlanError`'s message, as the module docstring says. `ends` holds the settled cells' glyphs, whose anchors are checked; a glyph it does not hold has none.
pub fn kern_plan(sides: &KernSides, ends: &HashMap<&str, Ends>) -> Result<Vec<KernRule>, String> {
    // `kern.Side` compares by its keys, which its name spells, so two sides of one face and one name are one side.
    let mut canonical: Vec<usize> = Vec::with_capacity(sides.names.len());
    let mut first: HashMap<(bool, &str), usize> = HashMap::default();
    for (at, name) in sides.names.iter().enumerate() {
        canonical.push(*first.entry((sides.leading_face[at], name)).or_insert(at));
    }
    let mut rows: Vec<(usize, Vec<(usize, i64)>)> = Vec::new();
    let mut row_at: HashMap<usize, usize> = HashMap::default();
    for &(leading, following, by) in &sides.pairs {
        if by == 0 {
            continue;
        }
        let (leading, following) = (canonical[leading], canonical[following]);
        let value = by
            .checked_mul(PIXEL)
            .filter(|value| i16::try_from(*value).is_ok())
            .ok_or_else(|| {
                format!(
                    "the kern of {} before {} is {by} pixels of {PIXEL} units, past the 16-bit field a kern value goes in",
                    sides.names[leading], sides.names[following]
                )
            })?;
        let slot = *row_at.entry(leading).or_insert_with(|| {
            rows.push((leading, Vec::new()));
            rows.len() - 1
        });
        let row = &mut rows[slot].1;
        match row.iter_mut().find(|(held, _)| *held == following) {
            Some(entry) => entry.1 = value,
            None => row.push((following, value)),
        }
    }
    let mut lead_glyphs: HashMap<usize, Vec<&str>> = HashMap::default();
    for (glyph, side) in &sides.leading {
        lead_glyphs.entry(canonical[*side]).or_default().push(glyph);
    }
    let mut follow_glyphs: HashMap<usize, Vec<&str>> = HashMap::default();
    let mut following_side: HashMap<&str, usize> = HashMap::default();
    for (glyph, side) in &sides.following {
        follow_glyphs
            .entry(canonical[*side])
            .or_default()
            .push(glyph);
        following_side.insert(glyph, *side);
    }
    let mut groups: Vec<Group<'_>> = Vec::new();
    for (side, row) in &rows {
        let mut key: Vec<(&str, i64)> = row
            .iter()
            .map(|(follow, value)| (sides.names[*follow].as_str(), *value))
            .collect();
        key.sort_unstable();
        match groups.iter_mut().find(|(held, _)| *held == key) {
            Some(group) => group.1.push(*side),
            None => groups.push((key, vec![*side])),
        }
    }
    let group_names = |members: &[usize]| -> Vec<&str> {
        let mut names: Vec<&str> = members
            .iter()
            .map(|side| sides.names[*side].as_str())
            .collect();
        names.sort_unstable();
        names
    };
    groups.sort_by_cached_key(|(_, members)| group_names(members));
    let mut rules = Vec::new();
    for (group_index, (_, members)) in groups.iter().enumerate() {
        let mut lead: Vec<&str> = members
            .iter()
            .flat_map(|side| lead_glyphs.get(side).into_iter().flatten().copied())
            .collect();
        lead.sort_unstable();
        for name in &lead {
            if let Some(exit) = ends.get(name).and_then(|ends| ends.exit) {
                return Err(format!(
                    "{name} exits at {} but a kern record adjusts it as the first glyph of a break; a glyph with a live exit is on no leading side",
                    pair_repr(exit)
                ));
            }
        }
        let row = &rows[row_at[&members[0]]].1;
        let mut values: Vec<i64> = row.iter().map(|(_, value)| *value).collect();
        values.sort_unstable();
        values.dedup();
        for (value_index, value) in values.into_iter().enumerate() {
            let mut follow: Vec<&str> = row
                .iter()
                .filter(|(_, taken)| *taken == value)
                .flat_map(|(side, _)| follow_glyphs.get(side).into_iter().flatten().copied())
                .collect();
            follow.sort_unstable();
            for name in &follow {
                if let Some(anchor) = ends.get(name).and_then(|ends| ends.entry) {
                    return Err(format!(
                        "{name} carries a cursive entry anchor at {} but follows a kerned break, so the kern lookup would read it after a glyph it adjusts; a `selectable: false` entry row gives every cell of its stance that anchor (`surface.resolve_cell`). Remove the kern records that reach its following side ({}), or give the stance's entry row `selectable: true`",
                        pair_repr(anchor),
                        sides.names[following_side[name]]
                    ));
                }
            }
            if lead.is_empty() || follow.is_empty() {
                continue;
            }
            rules.push(KernRule {
                lead_class: format!("@qs_kern_lead_{group_index}"),
                lead: lead.iter().map(|name| (*name).to_owned()).collect(),
                follow_class: format!("@qs_kern_follow_{group_index}_{value_index}"),
                follow: follow.iter().map(|name| (*name).to_owned()).collect(),
                value,
            });
        }
    }
    Ok(rules)
}

/// The kern lookup's text: one value lookup per distinct value, the rules' classes, and the `kern` feature with each rule's adjacent and one-ZWNJ rows; empty with no rule.
pub fn emit_kern(rules: &[KernRule]) -> String {
    if rules.is_empty() {
        return String::new();
    }
    let mut values: Vec<i64> = rules.iter().map(|rule| rule.value).collect();
    values.sort_unstable();
    values.dedup();
    let mut parts: Vec<String> = Vec::new();
    for value in values {
        let mut adjusted: Vec<&str> = rules
            .iter()
            .filter(|rule| rule.value == value)
            .flat_map(|rule| rule.lead.iter().map(String::as_str))
            .collect();
        adjusted.sort_unstable();
        adjusted.dedup();
        let name = value_lookup_name(value);
        parts.push(format!(
            "lookup {name} {{\n    pos [{}] <0 0 {value} 0>;\n}} {name};",
            adjusted.join(" ")
        ));
    }
    let mut declared: Vec<&str> = Vec::new();
    for rule in rules {
        for (class, members) in [
            (&rule.lead_class, &rule.lead),
            (&rule.follow_class, &rule.follow),
        ] {
            if !declared.contains(&class.as_str()) {
                declared.push(class);
                parts.push(format!("{class} = [{}];", members.join(" ")));
            }
        }
    }
    let mut statements: Vec<String> = Vec::new();
    for rule in rules {
        let name = value_lookup_name(rule.value);
        statements.push(format!(
            "        pos {}' lookup {name} {};",
            rule.lead_class, rule.follow_class
        ));
        statements.push(format!(
            "        pos {}' lookup {name} {ZWNJ_GLYPH} {};",
            rule.lead_class, rule.follow_class
        ));
    }
    parts.push(format!(
        "feature {KERN_FEATURE} {{\n    lookup {KERN_LOOKUP} {{\n{}\n    }} {KERN_LOOKUP};\n}} {KERN_FEATURE};",
        statements.join("\n")
    ));
    let mut text = parts.join("\n");
    text.push('\n');
    text
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::view::cell;

    fn record(name: &str) -> GlyphRecord {
        GlyphRecord {
            name: name.to_owned(),
            bitmap: vec!["#".to_owned()],
            y_offset: 0,
            entry: None,
            exit: None,
            entry_curs_only: None,
            advance_width: None,
            exit_ink_y: None,
            convention_exempt: Vec::new(),
            safety_checks: Vec::new(),
            provenance: String::new(),
        }
    }

    /// Two leading sides with one row form one group; a value of 0 kerns nothing; each value of a row is its own rule; a copy kerns as its cell does.
    fn sides() -> KernSides {
        KernSides {
            names: ["qsTea", "qsIt", "qsMay", "qsNo"]
                .iter()
                .map(|name| (*name).to_owned())
                .collect(),
            leading_face: vec![true, true, false, false],
            leading: vec![
                ("qsIt.sole".to_owned(), 1),
                ("qsTea.full".to_owned(), 0),
                ("qsTea.ss10".to_owned(), 0),
            ],
            following: vec![("qsMay.loop".to_owned(), 2), ("qsNo.bare".to_owned(), 3)],
            pairs: vec![(0, 2, -1), (0, 3, -2), (1, 2, -1), (1, 3, -2), (0, 3, -2)],
        }
    }

    #[test]
    fn leading_sides_with_one_row_share_a_class() {
        let cells = vec![(cell("qsMay", "loop", None, None), record("qsMay.loop"))];
        let rules = kern_plan(&sides(), &ends(&cells)).expect("planned");
        assert_eq!(
            rules,
            [
                KernRule {
                    lead_class: "@qs_kern_lead_0".to_owned(),
                    lead: vec![
                        "qsIt.sole".to_owned(),
                        "qsTea.full".to_owned(),
                        "qsTea.ss10".to_owned()
                    ],
                    follow_class: "@qs_kern_follow_0_0".to_owned(),
                    follow: vec!["qsNo.bare".to_owned()],
                    value: -100,
                },
                KernRule {
                    lead_class: "@qs_kern_lead_0".to_owned(),
                    lead: vec![
                        "qsIt.sole".to_owned(),
                        "qsTea.full".to_owned(),
                        "qsTea.ss10".to_owned()
                    ],
                    follow_class: "@qs_kern_follow_0_1".to_owned(),
                    follow: vec!["qsMay.loop".to_owned()],
                    value: -50,
                },
            ]
        );
        assert_eq!(
            emit_kern(&rules),
            "lookup qs_kern_value_m100 {\n    pos [qsIt.sole qsTea.full qsTea.ss10] <0 0 -100 0>;\n} qs_kern_value_m100;\nlookup qs_kern_value_m50 {\n    pos [qsIt.sole qsTea.full qsTea.ss10] <0 0 -50 0>;\n} qs_kern_value_m50;\n@qs_kern_lead_0 = [qsIt.sole qsTea.full qsTea.ss10];\n@qs_kern_follow_0_0 = [qsNo.bare];\n@qs_kern_follow_0_1 = [qsMay.loop];\nfeature kern {\n    lookup qs_kern {\n        pos @qs_kern_lead_0' lookup qs_kern_value_m100 @qs_kern_follow_0_0;\n        pos @qs_kern_lead_0' lookup qs_kern_value_m100 uni200C @qs_kern_follow_0_0;\n        pos @qs_kern_lead_0' lookup qs_kern_value_m50 @qs_kern_follow_0_1;\n        pos @qs_kern_lead_0' lookup qs_kern_value_m50 uni200C @qs_kern_follow_0_1;\n    } qs_kern;\n} kern;\n"
        );
        assert_eq!(emit_kern(&[]), "");
        assert_eq!(value_lookup_name(150), "qs_kern_value_p150");
    }

    /// A pair's value past 16 bits in font units is refused, naming its sides.
    #[test]
    fn a_value_past_its_field_is_refused() {
        let mut wide = sides();
        let (leading, following, _) = wide.pairs[0];
        let names = [&wide.names[leading], &wide.names[following]].map(String::clone);
        wide.pairs[0].2 = -656;
        assert_eq!(
            kern_plan(&wide, &HashMap::default()).expect_err("refused"),
            format!(
                "the kern of {} before {} is -656 pixels of 50 units, past the 16-bit field a kern value goes in",
                names[0], names[1]
            )
        );
    }

    /// A glyph the lookup adjusts with an exit, and one it reads after the adjusted glyph with an entry, are refused with `KernPlanError`'s messages.
    #[test]
    fn a_lookup_that_could_move_a_join_is_refused() {
        let mut exiting = record("qsTea.full");
        exiting.exit = Some((3, 5));
        let refusal = kern_plan(
            &sides(),
            &ends(&[(cell("qsTea", "full", None, None), exiting)]),
        )
        .expect_err("refused");
        assert_eq!(
            refusal,
            "qsTea.full exits at (3, 5) but a kern record adjusts it as the first glyph of a break; a glyph with a live exit is on no leading side"
        );
        let mut entering = record("qsMay.loop");
        entering.entry_curs_only = Some((0, 8));
        let refusal = kern_plan(
            &sides(),
            &ends(&[(cell("qsMay", "loop", None, None), entering)]),
        )
        .expect_err("refused");
        assert!(
            refusal.starts_with(
                "qsMay.loop carries a cursive entry anchor at (0, 8) but follows a kerned break"
            ) && refusal.contains("reach its following side (qsMay), or give"),
            "{refusal}"
        );
    }

    /// Over the pipeline's mini fixture, a cell that enters and exits at two heights registers a NULL on its other side at each, a coverage-only entry registers as an entry, and a locked cell and a locked copy register NULL on both sides at every height their rune's stances enter at.
    #[test]
    fn registrations_cover_cross_heights_coverage_only_entries_and_locked_cells() {
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        let index = ams_kernel::index::SpecIndex::new(
            ams_kernel::parse::parse_spec(&text).expect("parses"),
        );
        let mut crossing = record("qsIt.sole.en-y5.ex-y0");
        crossing.entry = Some((0, 5));
        crossing.exit = Some((1, 0));
        let mut half = record("qsTea.half.ex-y5");
        half.exit = Some((3, 5));
        half.entry_curs_only = Some((0, 8));
        let mut locked_cell = cell("qsTea", "full", None, None);
        locked_cell.adjustments = vec!["locked".to_owned()];
        let mut locked_copy = cell("qsTea", "cmap", None, None);
        locked_copy.adjustments = vec!["locked".to_owned(), "qsTea.ss03".to_owned()];
        let cells = [
            (
                cell("qsIt", "sole", Some("x-height"), Some("baseline")),
                crossing,
            ),
            (cell("qsTea", "half", None, Some("x-height")), half),
            (locked_cell, record("qsTea.full.locked")),
            (locked_copy, record("qsTea.ss03.noentry")),
        ];
        let glyphs: Vec<(&Cell, &GlyphRecord)> =
            cells.iter().map(|(cell, record)| (cell, record)).collect();
        let registrations =
            cursive_registrations(View::new(&index), &glyphs).expect("listed heights");
        assert_eq!(
            registrations.keys().copied().collect::<Vec<_>>(),
            [0, 5, 6, 8]
        );
        assert!(registrations[&6].is_empty());
        assert_eq!(
            registrations[&0]["qsIt.sole.en-y5.ex-y0"],
            (None, Some((100, 0)))
        );
        assert_eq!(
            registrations[&5]["qsIt.sole.en-y5.ex-y0"],
            (Some((50, 250)), None)
        );
        assert_eq!(
            registrations[&8]["qsTea.half.ex-y5"],
            (Some((50, 400)), None)
        );
        for y in [0, 5, 8] {
            assert_eq!(registrations[&y]["qsTea.full.locked"], (None, None));
            assert_eq!(registrations[&y]["qsTea.ss03.noentry"], (None, None));
        }
        assert_eq!(
            emit_curs(&registrations),
            "feature curs {\n    lookup qs_cursive_y0 {\n        pos cursive qsIt.sole.en-y5.ex-y0 <anchor NULL> <anchor 100 0>;\n        pos cursive qsTea.full.locked <anchor NULL> <anchor NULL>;\n        pos cursive qsTea.ss03.noentry <anchor NULL> <anchor NULL>;\n    } qs_cursive_y0;\n    lookup qs_cursive_y5 {\n        pos cursive qsIt.sole.en-y5.ex-y0 <anchor 50 250> <anchor NULL>;\n        pos cursive qsTea.full.locked <anchor NULL> <anchor NULL>;\n        pos cursive qsTea.half.ex-y5 <anchor NULL> <anchor 200 250>;\n        pos cursive qsTea.ss03.noentry <anchor NULL> <anchor NULL>;\n    } qs_cursive_y5;\n    lookup qs_cursive_y8 {\n        pos cursive qsTea.full.locked <anchor NULL> <anchor NULL>;\n        pos cursive qsTea.half.ex-y5 <anchor 50 400> <anchor NULL>;\n        pos cursive qsTea.ss03.noentry <anchor NULL> <anchor NULL>;\n    } qs_cursive_y8;\n} curs;\n"
        );
    }

    /// An anchor at a height no `curs` lookup is written for is refused, whichever side it is on, and so is a registry that declares such a height, so no registration is left out of the font.
    #[test]
    fn a_height_with_no_curs_lookup_is_refused() {
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        let index = |text: &str| {
            ams_kernel::index::SpecIndex::new(ams_kernel::parse::parse_spec(text).expect("parses"))
        };
        let mini = index(&text);
        let it = cell("qsIt", "sole", None, None);
        let mut records = [record("qsIt.a"), record("qsIt.b"), record("qsIt.c")];
        records[0].entry = Some((0, 7));
        records[1].entry_curs_only = Some((0, 7));
        records[2].exit = Some((1, 7));
        for (held, side) in records.iter().zip([
            "qsIt.a carries a cursive entry at (0, 7)",
            "qsIt.b carries a coverage-only entry at (0, 7)",
            "qsIt.c carries a cursive exit at (1, 7)",
        ]) {
            assert_eq!(
                cursive_registrations(View::new(&mini), &[(&it, held)]),
                Err(format!(
                    "{side}: CURS_HEIGHT_YS lists 0, 5, 6, 8, and no curs lookup is written for another"
                ))
            );
        }
        let mut raised: serde_json::Value = serde_json::from_str(&text).expect("JSON");
        raised["registry"]["heights"]["baseline"] = serde_json::json!(1);
        let raised = index(&raised.to_string());
        let refusal = cursive_registrations(View::new(&raised), &[]).expect_err("refused");
        assert!(
            refusal.starts_with("the registry's height baseline is at y 1: "),
            "{refusal}"
        );
    }

    #[test]
    fn the_curs_feature_lists_each_height_s_registrations() {
        let mut per_height: Registrations = CURS_HEIGHT_YS
            .iter()
            .map(|y| (*y, BTreeMap::new()))
            .collect();
        per_height
            .get_mut(&5)
            .expect("listed")
            .insert("qsTea.half".to_owned(), (None, units(Some((2, 5)))));
        per_height
            .get_mut(&5)
            .expect("listed")
            .insert("qsIt.sole".to_owned(), (units(Some((0, 5))), None));
        assert_eq!(
            emit_curs(&per_height),
            "feature curs {\n    lookup qs_cursive_y5 {\n        pos cursive qsIt.sole <anchor 50 250> <anchor NULL>;\n        pos cursive qsTea.half <anchor NULL> <anchor 150 250>;\n    } qs_cursive_y5;\n} curs;\n"
        );
    }
}
