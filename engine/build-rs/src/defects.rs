//! The defect gates over the alphabet (`defects.run_gates`), which check the tables and the settled cells' glyph records before any font exists, so a drawing that cannot render what settlement decided is caught at its cell rather than in a shaped text. A gate's finding is a defect: a code, a signature and a message. A defect whose signature the reviewed allow-list (`engine/contact-allow.yaml`) holds is blessed; any other is an error, which fails the build, or a flag, which is only reported. The gates run in the order below, each with why it exists and what it reports. A height's row is read where the registry places it, as [`crate::geometry`] reads it.
//!
//! **E-DANGLE.** A side the cell declines keeps its base drawing's ink unless an `unjoined:` binding redraws it, and an exit declared `unjoined: safe` claims that ink is part of a stroke, not a connector left hanging toward a neighbor that is not there. For each settled cell's glyph in minting order, each of its safety checks, an exit height whose `unjoined:` is unset or `safe`: the exit row at that height must hold no connector ink reaching toward the missing neighbor ([`crate::geometry::verify_unjoined_safe`]). Signature `dangle:<glyph>:exit:<height>`; message `<cell>: declined exit at <height> has reaching ink and no unjoined binding`, where `<cell>` is the cell's `repr`. An error.
//!
//! **E-ANCHOR.** A cursive join puts the left glyph's exit anchor on the right glyph's entry anchor, so an anchor that is not on the edge of its row's ink opens a gap or an overlap at every join through it. For each settled cell's glyph, its entry anchor unless the entry is exempt from the convention must sit on the leftmost ink of its row (`anchor:<glyph>:entry`; `<cell>: entry anchor x=<x> but leftmost ink at y=<y> is <x'|absent>`), and its exit anchor unless exempt one past the rightmost ink of its row, read at the exit's `exit_ink_y` when it has one (`anchor:<glyph>:exit`; `<cell>: exit anchor x=<x> but rightmost ink + 1 at y=<y> is <x'|absent>`). A coverage-only entry (`selectable: false`) is never settled into a cell, but its anchor still reaches the font, so for each rune, stance and declared entry row that is not selectable and not exempt, the row's x must be the leftmost ink of the stance's base drawing at its height (`anchor:<rune>.<stance>.en-<height>:coverage-only`; `<rune>.<stance> entry <height> (selectable: false) anchor x=<x> but leftmost ink at y=<y> is <x'|absent>`); a row at a height the registry does not declare is an error of the run. Errors.
//!
//! **The join rows** are what settlement decided two cells do at their junction, so the drawings must realize each one. They are read configuration by configuration in table order and row by row, each row's two cells found among the settled cells by glyph name, by their label with heights named, or by their label with heights as y values, the last cell to carry a spelling taking it. A row is skipped when its two cells, its junction (none for `break`) and its extension repeat an earlier row's, or when either cell is not a settled cell. For a join:
//!
//! - **E-UNREALIZED**: a join must close, its two strokes meeting with no blank pixel between them and no overlap. The junction gap ([`crate::geometry::junction_gap`]) at the junction's height must be 0. Signature `unrealized:<left glyph>:<right glyph>:<height>`; message `<left cell> -> <right cell> at <height>: gap <gap>, want 0`, or `<left cell> -> <right cell>: <why>` when the gap cannot be read. An error.
//! - **E-EXTENSION-BAND**, for a positive extension: the pixels a junction carries come from extend records, each authored with the band of lengths it allows, and a join row does not say which record applied, so the check is against every band that could have. Every extend record of the left rune whose `exit` is the height and of the right rune whose `entry` is, gives a band, its `ok` or `(by, by)`. With no band the finding is `band:<left cell>:<right cell>:<height>`, `<left cell> -> <right cell>: junction carries extension <n> but neither rune declares an extend at that side and height`, an error; with an extension outside every band it is `band:<left cell>:<right cell>:<height>:<n>`, `<left cell> -> <right cell>: extension <n> outside every authored band <bands>`, an error below every band's low end and otherwise a flag. `<bands>` is every band, a repeated one included, sorted ascending and written `[(low, high), …]`, as `[(1, 1), (2, 3)]`.
//!
//! **E-CONTACT**: two glyphs the font sets side by side must not share ink, which would merge them, and two joined glyphs must touch only at their junction row. It overlays the row's two glyphs ([`crate::geometry::ink_cells`]). A join places the right glyph's entry anchor on the left's exit anchor; a break places it at the left glyph's compiled advance (its `advance_width`, or its drawing's width plus 2 less the Senior tightening's pixel) plus the kern stage's value for the pair. Shared ink is `contact:<left glyph>:<right glyph>:overlap`, with `:kern<value>` (signed) after it for a kerned break, message `<left glyph> + <right glyph>: ink overlap at <the first four shared pixels>`. On a join, each row other than the junction's where the left glyph's ink sits directly left of the right glyph's is `contact:<left glyph>:<right glyph>:y<row>`, `<left glyph> + <right glyph>: off-anchor ink contact at y=<row> (junction is y=<junction>)`, in ascending row order. Errors. After the rows, every break the kern stage moves that no join row checked, in the order of the two cells' `repr`s, is overlaid the same way, its records from the settled cells or else from the kern stage's realized overlay sources and kern glyphs.
//!
//! **Dead policy** reports no defect: it lists the records and unlocks no settlement fired, so a stale one is found, telling apart those that only wait for a letter the alphabet lacks. A record is exercised when its provenance (`file:path`) is cited: by a table's cited provenance or by one of its rules' provenance. For each rune in order, its refuse, prefer, extend, contract and resolve records, then for each stance its scoped entry rows, its scoped exit rows and its unlocks: an unexercised record or unlock whose `when:` has a family-constrained condition (left, right and each `then:` hop; a condition's families are its `family` and the members of each `class` it names, a registry predicate class or else the rune's own group) naming no modeled rune waits on an absent family, `<label> (partners: <the unmodeled families of those conditions, sorted, joined by ", ">)`; any other is unused, `<label>`. A record's label is its provenance, or `<rune>.policy.<kind>` without one; an unlock's its provenance or `<rune>.<stance>.unlocks.<feature>`. A scoped row whose provenance is not cited, labeled `<rune>.<stance>.<entries|exits>.<height>.scope`, waits on an absent family when every one of its conditions names families and none a modeled one, and is otherwise unused unless its label is cited.
//!
//! **The summary's fields**, the `pipeline_summary.json` fields the gates own, which a `--gates-only` pass rewrites alone (`run_build_gates.run_gates_only`): the errors and the flags each as `<code> <signature>: <message>` in report order, the unused records and the records waiting on an absent family sorted, and one note, `gates ran over <glyphs> glyphs and <configurations> configurations; <errors> errors, <flags> flags, <blessed> blessed`.

use std::collections::BTreeSet;

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::kern_input::GlyphRecord;
use ams_kernel::model::{Condition, Provenance, Rune, When};

use crate::geometry::{ink_cells, ink_span, junction_gap, verify_unjoined_safe};
use crate::mint::Records;
use crate::pyjson::repr_pairs;
use crate::tables::Table;
use crate::view::{Cell, View, repr_cell};

/// One finding.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Defect {
    pub code: &'static str,
    pub signature: String,
    pub message: String,
}

/// Every gate's findings, `defects.DefectReport`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub errors: Vec<Defect>,
    pub flags: Vec<Defect>,
    pub blessed: Vec<Defect>,
    pub waiting_on_absent_family: Vec<String>,
    pub unused_records: Vec<String>,
    pub notes: Vec<String>,
}

impl Report {
    fn report(&mut self, allow: &HashSet<String>, defect: Defect, error: bool) {
        if allow.contains(&defect.signature) {
            self.blessed.push(defect);
        } else if error {
            self.errors.push(defect);
        } else {
            self.flags.push(defect);
        }
    }
}

/// What the gates read beside the spec: the tables and their join tables, the settled cells' glyphs, the allow-list, the kern stage's member values over `kern_cells` (`(left, right)` as indexes into it) and the records of the cells such a break names that are not settled cells.
pub struct Inputs<'a> {
    pub tables: &'a [Table],
    pub joins: &'a [JoinTable],
    pub glyphs: &'a Records,
    pub allow: &'a HashSet<String>,
    pub kern_cells: &'a [Cell],
    pub member_values: &'a [((usize, usize), i64)],
    pub extra_records: &'a [(Cell, GlyphRecord)],
}

/// Runs every gate, as the module docstring says.
pub fn run_gates(view: View<'_>, inputs: &Inputs<'_>) -> Result<Report, String> {
    let mut report = Report::default();
    check_dangle(view, &mut report, inputs)?;
    check_anchors(&mut report, inputs);
    check_coverage_only_anchors(view, &mut report, inputs.allow)?;
    check_joins(view, &mut report, inputs)?;
    check_dead_policy(view, &mut report, inputs.tables);
    report.notes.push(format!(
        "gates ran over {} glyphs and {} configurations; {} errors, {} flags, {} blessed",
        inputs.glyphs.len(),
        inputs.tables.len(),
        report.errors.len(),
        report.flags.len(),
        report.blessed.len()
    ));
    Ok(report)
}

fn height_y(view: View<'_>, height: &str) -> Result<i64, String> {
    view.height_y(height)
        .ok_or_else(|| format!("unknown height '{height}'"))
}

fn shown(span: Option<i64>) -> String {
    span.map_or_else(|| "absent".to_owned(), |x| x.to_string())
}

fn check_dangle(view: View<'_>, report: &mut Report, inputs: &Inputs<'_>) -> Result<(), String> {
    for (cell, record) in inputs.glyphs {
        for (side, height) in &record.safety_checks {
            let y = height_y(view, height)?;
            if !verify_unjoined_safe(record, side == "exit", y) {
                report.report(
                    inputs.allow,
                    Defect {
                        code: "E-DANGLE",
                        signature: format!("dangle:{}:{side}:{height}", record.name),
                        message: format!(
                            "{}: declined {side} at {height} has reaching ink and no unjoined binding",
                            repr_cell(cell)
                        ),
                    },
                    true,
                );
            }
        }
    }
    Ok(())
}

fn check_anchors(report: &mut Report, inputs: &Inputs<'_>) {
    for (cell, record) in inputs.glyphs {
        let exempt = |side: &str| record.convention_exempt.iter().any(|held| held == side);
        if let Some((x, y)) = record.entry
            && !exempt("entry")
        {
            let span = ink_span(&record.bitmap, record.y_offset, y);
            if span.is_none_or(|(left, _)| left != x) {
                report.report(
                    inputs.allow,
                    Defect {
                        code: "E-ANCHOR",
                        signature: format!("anchor:{}:entry", record.name),
                        message: format!(
                            "{}: entry anchor x={x} but leftmost ink at y={y} is {}",
                            repr_cell(cell),
                            shown(span.map(|(left, _)| left))
                        ),
                    },
                    true,
                );
            }
        }
        if let Some((x, anchor_y)) = record.exit
            && !exempt("exit")
        {
            let y = record.exit_ink_y.unwrap_or(anchor_y);
            let span = ink_span(&record.bitmap, record.y_offset, y);
            if span.is_none_or(|(_, right)| right + 1 != x) {
                report.report(
                    inputs.allow,
                    Defect {
                        code: "E-ANCHOR",
                        signature: format!("anchor:{}:exit", record.name),
                        message: format!(
                            "{}: exit anchor x={x} but rightmost ink + 1 at y={y} is {}",
                            repr_cell(cell),
                            shown(span.map(|(_, right)| right + 1))
                        ),
                    },
                    true,
                );
            }
        }
    }
}

fn check_coverage_only_anchors(
    view: View<'_>,
    report: &mut Report,
    allow: &HashSet<String>,
) -> Result<(), String> {
    for (rune_name, rune) in view.runes() {
        for (_, stance) in rune.stances.iter() {
            let stance_name = view.text(stance.name);
            let rows: Vec<String> = view
                .rows(&stance.bitmap)
                .into_iter()
                .map(str::to_owned)
                .collect();
            for (height, row) in stance.surface.entries.iter() {
                if row.selectable || row.x_off_convention {
                    continue;
                }
                let height = view.text(*height);
                let Some(y) = view.height_y(height) else {
                    return Err(format!(
                        "{rune_name}.{stance_name} entry {height} (selectable: false) names a height the registry does not declare"
                    ));
                };
                let span = ink_span(&rows, stance.bitmap.y_offset, y);
                if span.is_none_or(|(left, _)| left != row.x) {
                    report.report(
                        allow,
                        Defect {
                            code: "E-ANCHOR",
                            signature: format!(
                                "anchor:{rune_name}.{stance_name}.en-{height}:coverage-only"
                            ),
                            message: format!(
                                "{rune_name}.{stance_name} entry {height} (selectable: false) anchor x={} but leftmost ink at y={y} is {}",
                                row.x,
                                shown(span.map(|(left, _)| left))
                            ),
                        },
                        true,
                    );
                }
            }
        }
    }
    Ok(())
}

/// The label `defects._cell_label` gives a cell: its heights by name.
fn named_label(cell: &Cell) -> String {
    let mut parts = vec![cell.rune.clone(), cell.stance.clone()];
    if let Some(entry) = &cell.entry {
        parts.push(format!("en-{entry}"));
    }
    if let Some(exit) = &cell.exit {
        parts.push(format!("ex-{exit}"));
    }
    parts.extend(cell.adjustments.iter().cloned());
    parts.join(".")
}

/// A join row as the joins gate tells two apart: its two settled cells, if found, its junction, none for a break, and its extension.
type RowKey<'r> = (Option<usize>, Option<usize>, Option<&'r str>, i64);

fn check_joins(view: View<'_>, report: &mut Report, inputs: &Inputs<'_>) -> Result<(), String> {
    let glyphs = inputs.glyphs;
    let mut index: HashMap<String, usize> = HashMap::default();
    for (at, (cell, record)) in glyphs.iter().enumerate() {
        index.insert(record.name.clone(), at);
        index.insert(named_label(cell), at);
        if let Ok(label) = view.label(cell) {
            index.insert(label, at);
        }
    }
    let mut position: HashMap<&Cell, usize> = HashMap::default();
    for (at, cell) in inputs.kern_cells.iter().enumerate() {
        position.entry(cell).or_insert(at);
    }
    let mut kern: HashMap<(usize, usize), i64> = HashMap::default();
    for ((left, right), value) in inputs.member_values {
        kern.insert((*left, *right), *value);
    }
    let kerned = |left: usize, right: usize| -> i64 {
        match (
            position.get(&glyphs[left].0),
            position.get(&glyphs[right].0),
        ) {
            (Some(left), Some(right)) => kern.get(&(*left, *right)).copied().unwrap_or(0),
            _ => 0,
        }
    };
    let mut seen: HashSet<RowKey<'_>> = HashSet::default();
    let mut checked: HashSet<(usize, usize)> = HashSet::default();
    for joins in inputs.joins {
        for row in &joins.rows {
            let left = index.get(&*row.left).copied();
            let right = index.get(&*row.right).copied();
            let join = (row.junction != "break").then_some(row.junction.as_str());
            if !seen.insert((left, right, join, row.extension)) {
                continue;
            }
            let (Some(left), Some(right)) = (left, right) else {
                continue;
            };
            let (left_cell, left_record) = &glyphs[left];
            let (right_cell, right_record) = &glyphs[right];
            if let Some(height) = join {
                let signature = format!(
                    "unrealized:{}:{}:{height}",
                    left_record.name, right_record.name
                );
                let gap =
                    height_y(view, height).and_then(|y| junction_gap(left_record, right_record, y));
                match gap {
                    Err(error) => report.report(
                        inputs.allow,
                        Defect {
                            code: "E-UNREALIZED",
                            signature,
                            message: format!(
                                "{} -> {}: {error}",
                                repr_cell(left_cell),
                                repr_cell(right_cell)
                            ),
                        },
                        true,
                    ),
                    Ok(gap) if gap != 0 => report.report(
                        inputs.allow,
                        Defect {
                            code: "E-UNREALIZED",
                            signature,
                            message: format!(
                                "{} -> {} at {height}: gap {gap}, want 0",
                                repr_cell(left_cell),
                                repr_cell(right_cell)
                            ),
                        },
                        true,
                    ),
                    Ok(_) => {}
                }
                check_band(
                    view,
                    report,
                    inputs.allow,
                    left_cell,
                    right_cell,
                    height,
                    row.extension,
                )?;
            } else {
                checked.insert((left, right));
            }
            let value = if join.is_some() {
                0
            } else {
                kerned(left, right)
            };
            check_contact(report, inputs.allow, left_record, right_record, join, value);
        }
    }
    let settled: HashMap<&Cell, usize> = glyphs
        .iter()
        .enumerate()
        .map(|(at, (cell, _))| (cell, at))
        .collect();
    let mut records: HashMap<&Cell, &GlyphRecord> = HashMap::default();
    for (cell, record) in inputs.extra_records {
        records.insert(cell, record);
    }
    for (cell, record) in glyphs {
        records.insert(cell, record);
    }
    let mut pending: Vec<(String, String, &Cell, &Cell, i64)> = Vec::new();
    for ((left, right), value) in &kern {
        let (left, right) = (&inputs.kern_cells[*left], &inputs.kern_cells[*right]);
        if let (Some(left_at), Some(right_at)) = (settled.get(left), settled.get(right))
            && checked.contains(&(*left_at, *right_at))
        {
            continue;
        }
        pending.push((repr_cell(left), repr_cell(right), left, right, *value));
    }
    pending.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
    for (_, _, left, right, value) in pending {
        if let (Some(left), Some(right)) = (records.get(left), records.get(right)) {
            check_contact(report, inputs.allow, left, right, None, value);
        }
    }
    Ok(())
}

fn check_band(
    view: View<'_>,
    report: &mut Report,
    allow: &HashSet<String>,
    left: &Cell,
    right: &Cell,
    height: &str,
    extension: i64,
) -> Result<(), String> {
    if extension <= 0 {
        return Ok(());
    }
    let mut bands: Vec<(i64, i64)> = Vec::new();
    for (rune_name, exit_side) in [(&left.rune, true), (&right.rune, false)] {
        let Some(rune) = view.rune(rune_name) else {
            continue;
        };
        for record in &rune.policy.extend {
            let side = if exit_side { record.exit } else { record.entry };
            if side.map(|height| view.text(height)) != Some(height) {
                continue;
            }
            let band = match (record.ok, record.by) {
                (Some(band), _) => band,
                (None, Some(by)) => (by, by),
                (None, None) => {
                    return Err(format!(
                        "an extend record of {rune_name} has neither an ok band nor a by"
                    ));
                }
            };
            bands.push(band);
        }
    }
    let (shown_left, shown_right) = (repr_cell(left), repr_cell(right));
    if bands.is_empty() {
        report.report(
            allow,
            Defect {
                code: "E-EXTENSION-BAND",
                signature: format!("band:{shown_left}:{shown_right}:{height}"),
                message: format!(
                    "{shown_left} -> {shown_right}: junction carries extension {extension} but neither rune declares an extend at that side and height"
                ),
            },
            true,
        );
        return Ok(());
    }
    if bands
        .iter()
        .any(|(low, high)| *low <= extension && extension <= *high)
    {
        return Ok(());
    }
    let too_short = bands.iter().all(|(low, _)| extension < *low);
    let mut sorted = bands.clone();
    sorted.sort_unstable();
    report.report(
        allow,
        Defect {
            code: "E-EXTENSION-BAND",
            signature: format!("band:{shown_left}:{shown_right}:{height}:{extension}"),
            message: format!(
                "{shown_left} -> {shown_right}: extension {extension} outside every authored band {}",
                repr_pairs(&sorted)
            ),
        },
        too_short,
    );
    Ok(())
}

/// The advance a break places the right glyph at: the record's `advance_width`, or its drawing's width plus 2 less the Senior tightening's pixel, as `engine/pipeline/font_assembly.py` compiles a Senior Quikscript letter.
fn advance(record: &GlyphRecord) -> i64 {
    record.advance_width.unwrap_or_else(|| {
        let width = record
            .bitmap
            .iter()
            .map(|row| row.chars().count())
            .max()
            .unwrap_or(0);
        i64::try_from(width).expect("a width fits an i64") + 2 - 1
    })
}

fn check_contact(
    report: &mut Report,
    allow: &HashSet<String>,
    left: &GlyphRecord,
    right: &GlyphRecord,
    join: Option<&str>,
    kern: i64,
) {
    let (offset, junction_y) = match join {
        Some(_) => {
            let (Some(exit), Some(entry)) = (left.exit, right.entry) else {
                return;
            };
            (exit.0 - entry.0, Some(exit.1))
        }
        None => (advance(left) + kern, None),
    };
    let left_ink = ink_cells(left, 0);
    let right_ink = ink_cells(right, offset);
    let overlap: Vec<(i64, i64)> = left_ink.intersection(&right_ink).copied().collect();
    if !overlap.is_empty() {
        let kerned = if join.is_none() && kern != 0 {
            format!(":kern{kern:+}")
        } else {
            String::new()
        };
        report.report(
            allow,
            Defect {
                code: "E-CONTACT",
                signature: format!("contact:{}:{}:overlap{kerned}", left.name, right.name),
                message: format!(
                    "{} + {}: ink overlap at {}",
                    left.name,
                    right.name,
                    repr_pairs(&overlap[..overlap.len().min(4)])
                ),
            },
            true,
        );
    }
    let Some(junction_y) = junction_y else {
        return;
    };
    let rows: BTreeSet<i64> = left_ink
        .iter()
        .filter(|(x, y)| *y != junction_y && right_ink.contains(&(x + 1, *y)))
        .map(|(_, y)| *y)
        .collect();
    for y in rows {
        report.report(
            allow,
            Defect {
                code: "E-CONTACT",
                signature: format!("contact:{}:{}:y{y}", left.name, right.name),
                message: format!(
                    "{} + {}: off-anchor ink contact at y={y} (junction is y={junction_y})",
                    left.name, right.name
                ),
            },
            true,
        );
    }
}

fn provenance_text(view: View<'_>, provenance: &Provenance) -> String {
    format!(
        "{}:{}",
        view.text(provenance.file),
        view.text(provenance.path)
    )
}

/// The families a condition requires, `defects._condition_positive_families`: its family literals and the members of each class it names, a registry predicate class or else the rune's own group.
fn positive_families<'s>(
    view: View<'s>,
    rune: &'s Rune,
    condition: &Condition,
) -> BTreeSet<&'s str> {
    let mut families: BTreeSet<&'s str> = condition
        .family
        .iter()
        .map(|family| view.text(*family))
        .collect();
    for klass in &condition.klass {
        let members = view
            .index
            .registry()
            .predicate_classes
            .iter()
            .find(|(name, _)| name == klass)
            .map(|(_, members)| members)
            .or_else(|| {
                rune.policy
                    .groups
                    .iter()
                    .find(|(name, _)| name == klass)
                    .map(|(_, members)| members)
            });
        if let Some(members) = members {
            families.extend(members.iter().map(|member| view.text(*member)));
        }
    }
    families
}

/// One family set for each family-constrained condition of a `when:`, `defects._when_axes`.
fn when_axes<'s>(view: View<'s>, rune: &'s Rune, when: Option<&When>) -> Vec<BTreeSet<&'s str>> {
    let mut axes = Vec::new();
    let Some(when) = when else {
        return axes;
    };
    for side in [&when.left, &when.right] {
        let mut condition = side.as_ref();
        while let Some(current) = condition {
            let positive = positive_families(view, rune, current);
            if !positive.is_empty() {
                axes.push(positive);
            }
            condition = current.then.as_deref();
        }
    }
    axes
}

/// How an unexercised record is filed.
enum Unexercised {
    Unused(String),
    Waiting(String),
}

fn check_dead_policy(view: View<'_>, report: &mut Report, tables: &[Table]) {
    let cited: HashSet<&str> = tables
        .iter()
        .flat_map(|table| table.cited.iter().map(String::as_str))
        .collect();
    let modeled: HashSet<&str> = view.runes().map(|(name, _)| name).collect();
    let partners = |sets: &[&BTreeSet<&str>]| -> String {
        let union: BTreeSet<&str> = sets
            .iter()
            .flat_map(|set| set.iter().copied())
            .filter(|family| !modeled.contains(family))
            .collect();
        union.into_iter().collect::<Vec<_>>().join(", ")
    };
    let classify = |rune: &Rune,
                    label: String,
                    when: Option<&When>,
                    provenance: Option<&Provenance>|
     -> Option<Unexercised> {
        if provenance
            .is_some_and(|provenance| cited.contains(provenance_text(view, provenance).as_str()))
        {
            return None;
        }
        let axes = when_axes(view, rune, when);
        let empty: Vec<&BTreeSet<&str>> = axes
            .iter()
            .filter(|axis| !axis.iter().any(|family| modeled.contains(family)))
            .collect();
        Some(if empty.is_empty() {
            Unexercised::Unused(label)
        } else {
            Unexercised::Waiting(format!("{label} (partners: {})", partners(&empty)))
        })
    };
    let file = |report: &mut Report, found: Option<Unexercised>| match found {
        Some(Unexercised::Unused(label)) => report.unused_records.push(label),
        Some(Unexercised::Waiting(label)) => report.waiting_on_absent_family.push(label),
        None => {}
    };
    for (rune_name, rune) in view.runes() {
        let policy = &rune.policy;
        for (kind, records) in [
            ("refuse", &policy.refuse),
            ("prefer", &policy.prefer),
            ("extend", &policy.extend),
            ("contract", &policy.contract),
            ("resolve", &policy.resolve),
        ] {
            for record in records {
                let label = record.provenance.as_ref().map_or_else(
                    || format!("{rune_name}.policy.{kind}"),
                    |provenance| provenance_text(view, provenance),
                );
                file(
                    report,
                    classify(rune, label, Some(&record.when), record.provenance.as_ref()),
                );
            }
        }
        for (_, stance) in rune.stances.iter() {
            let stance_name = view.text(stance.name);
            for (side_name, rows) in [
                ("entries", &stance.surface.entries),
                ("exits", &stance.surface.exits),
            ] {
                for (height, row) in rows.iter() {
                    if row.scope.is_empty() {
                        continue;
                    }
                    let label = format!(
                        "{rune_name}.{stance_name}.{side_name}.{}.scope",
                        view.text(*height)
                    );
                    if row.provenance.as_ref().is_some_and(|provenance| {
                        cited.contains(provenance_text(view, provenance).as_str())
                    }) {
                        continue;
                    }
                    let positives: Vec<BTreeSet<&str>> = row
                        .scope
                        .iter()
                        .map(|condition| positive_families(view, rune, condition))
                        .collect();
                    if positives.iter().all(|positive| {
                        !positive.is_empty()
                            && !positive.iter().any(|family| modeled.contains(family))
                    }) {
                        let sets: Vec<&BTreeSet<&str>> = positives.iter().collect();
                        report
                            .waiting_on_absent_family
                            .push(format!("{label} (partners: {})", partners(&sets)));
                    } else if !cited.contains(label.as_str()) {
                        report.unused_records.push(label);
                    }
                }
            }
            for unlock in &stance.surface.unlocks {
                let label = unlock.provenance.as_ref().map_or_else(
                    || {
                        format!(
                            "{rune_name}.{stance_name}.unlocks.{}",
                            view.text(unlock.feature)
                        )
                    },
                    |provenance| provenance_text(view, provenance),
                );
                file(
                    report,
                    classify(
                        rune,
                        label,
                        unlock.when.as_ref(),
                        unlock.provenance.as_ref(),
                    ),
                );
            }
        }
    }
}

/// The summary's defect fields, as the module docstring says: the errors, the flags, the unused records, the records waiting on an absent family, and the notes.
pub fn summary_lines(report: &Report) -> [Vec<String>; 5] {
    let line =
        |defect: &Defect| format!("{} {}: {}", defect.code, defect.signature, defect.message);
    let mut unused = report.unused_records.clone();
    unused.sort();
    let mut waiting = report.waiting_on_absent_family.clone();
    waiting.sort();
    [
        report.errors.iter().map(line).collect(),
        report.flags.iter().map(line).collect(),
        unused,
        waiting,
        report.notes.clone(),
    ]
}

#[cfg(test)]
mod tests {
    use std::rc::Rc;

    use ams_kernel::fold::JoinRow;

    use super::*;
    use crate::fixture;
    use crate::view::cell;

    fn record(
        name: &str,
        rows: &[&str],
        entry: Option<(i64, i64)>,
        exit: Option<(i64, i64)>,
    ) -> GlyphRecord {
        GlyphRecord {
            name: name.to_owned(),
            bitmap: rows.iter().map(|row| (*row).to_owned()).collect(),
            y_offset: 0,
            entry,
            exit,
            entry_curs_only: None,
            advance_width: None,
            exit_ink_y: None,
            convention_exempt: Vec::new(),
            safety_checks: Vec::new(),
            provenance: String::new(),
        }
    }

    fn table(cited: &[&str]) -> Table {
        Table {
            config: "default".to_owned(),
            cells: Vec::new(),
            beside: Default::default(),
            cited: cited.iter().map(|text| (*text).to_owned()).collect(),
            rules: 0,
        }
    }

    fn joins(rows: &[(&str, &str, &str, i64)]) -> JoinTable {
        JoinTable {
            config: "default".to_owned(),
            rows: rows
                .iter()
                .map(|(left, right, junction, extension)| JoinRow {
                    left: Rc::from(*left),
                    right: Rc::from(*right),
                    junction: (*junction).to_owned(),
                    extension: *extension,
                })
                .collect(),
        }
    }

    const LEFT: &str = "qsMay.loop.en-y0.ex-y5";
    const RIGHT: &str = "qsMay.loop.en-y5";
    const BOX: [&str; 6] = ["###", "# #", "# #", "# #", "# #", "###"];
    const OPEN: [&str; 6] = [" ##", "# #", "# #", "# #", "# #", "###"];

    /// ·May exiting at the x-height beside ·May entering there, the second drawn open: the two glyphs and their cells, and a third glyph whose declined baseline exit reaches out and whose entry anchor is off its ink.
    fn glyphs() -> Records {
        let mut dangling = record(
            "qsMay.flat.en-y0",
            &["   ", "   ", "   ", "   ", "   ", "## "],
            Some((1, 0)),
            None,
        );
        dangling.safety_checks = vec![("exit".to_owned(), "baseline".to_owned())];
        vec![
            (
                cell("qsMay", "loop", Some("baseline"), Some("x-height")),
                record(LEFT, &BOX, Some((0, 0)), Some((3, 5))),
            ),
            (
                cell("qsMay", "loop", Some("x-height"), None),
                record(RIGHT, &OPEN, Some((1, 5)), None),
            ),
            (cell("qsMay", "flat", Some("baseline"), None), dangling),
        ]
    }

    fn lines(defects: &[Defect]) -> Vec<String> {
        defects
            .iter()
            .map(|defect| format!("{} {}: {}", defect.code, defect.signature, defect.message))
            .collect()
    }

    /// Every gate's finding over the fixture's glyphs, with the signature and the message `defects.py` gives it, in report order; the allow-list blesses one, and the unexercised unlocks are unused.
    #[test]
    fn each_gate_reports_its_findings_in_order() {
        let index = fixture::index();
        let view = View::new(&index);
        let glyphs = glyphs();
        let left = "CellId(rune='qsMay', stance='loop', entry='baseline', exit='x-height', adjustments=())";
        let right =
            "CellId(rune='qsMay', stance='loop', entry='x-height', exit=None, adjustments=())";
        let allow: HashSet<String> = [format!("contact:{LEFT}:{RIGHT}:y0")].into_iter().collect();
        let kern_cells: Vec<Cell> = glyphs.iter().map(|(cell, _)| cell.clone()).collect();
        let tables = [table(&[])];
        let report = run_gates(
            view,
            &Inputs {
                tables: &tables,
                joins: &[joins(&[
                    (LEFT, RIGHT, "x-height", 1),
                    (RIGHT, LEFT, "break", 0),
                    ("#EDGE", LEFT, "break", 0),
                ])],
                glyphs: &glyphs,
                allow: &allow,
                kern_cells: &kern_cells,
                member_values: &[((1, 0), -2), ((2, 1), -3)],
                extra_records: &[],
            },
        )
        .expect("the gates run");
        assert_eq!(
            lines(&report.errors),
            [
                "E-DANGLE dangle:qsMay.flat.en-y0:exit:baseline: CellId(rune='qsMay', stance='flat', entry='baseline', exit=None, adjustments=()): declined exit at baseline has reaching ink and no unjoined binding".to_owned(),
                "E-ANCHOR anchor:qsMay.flat.en-y0:entry: CellId(rune='qsMay', stance='flat', entry='baseline', exit=None, adjustments=()): entry anchor x=1 but leftmost ink at y=0 is 0".to_owned(),
                "E-ANCHOR anchor:qsNo.bare.en-baseline:coverage-only: qsNo.bare entry baseline (selectable: false) anchor x=1 but leftmost ink at y=0 is 0".to_owned(),
                format!("E-EXTENSION-BAND band:{left}:{right}:x-height: {left} -> {right}: junction carries extension 1 but neither rune declares an extend at that side and height"),
                format!("E-CONTACT contact:{LEFT}:{RIGHT}:overlap: {LEFT} + {RIGHT}: ink overlap at [(2, 0), (2, 1), (2, 2), (2, 3)]"),
                format!("E-CONTACT contact:{RIGHT}:{LEFT}:overlap:kern-2: {RIGHT} + {LEFT}: ink overlap at [(2, 0), (2, 1), (2, 2), (2, 3)]"),
                format!("E-CONTACT contact:qsMay.flat.en-y0:{RIGHT}:overlap:kern-3: qsMay.flat.en-y0 + {RIGHT}: ink overlap at [(1, 0)]"),
            ]
        );
        assert_eq!(
            lines(&report.blessed),
            [format!(
                "E-CONTACT contact:{LEFT}:{RIGHT}:y0: {LEFT} + {RIGHT}: off-anchor ink contact at y=0 (junction is y=5)"
            )]
        );
        assert!(report.flags.is_empty());
        assert_eq!(report.unused_records, ["unit-fixture.yaml:unlocks[0]"; 3]);
        assert_eq!(
            report.notes,
            ["gates ran over 3 glyphs and 1 configurations; 7 errors, 0 flags, 1 blessed"]
        );
    }

    /// A join's gap is read at its height, an exercised unlock is no unused record, and the summary's fields sort the lists the report keeps in order.
    #[test]
    fn a_gap_a_cited_record_and_the_summary() {
        let index = fixture::index();
        let view = View::new(&index);
        let mut glyphs = glyphs();
        glyphs[0].1.exit = Some((4, 5));
        glyphs.truncate(2);
        let shown = |cell: &Cell| repr_cell(cell);
        let (left, right) = (shown(&glyphs[0].0), shown(&glyphs[1].0));
        let tables = [table(&["unit-fixture.yaml:unlocks[0]"])];
        let report = run_gates(
            view,
            &Inputs {
                tables: &tables,
                joins: &[joins(&[
                    (LEFT, RIGHT, "x-height", 0),
                    (RIGHT, LEFT, "x-height", 0),
                ])],
                glyphs: &glyphs,
                allow: &HashSet::default(),
                kern_cells: &[],
                member_values: &[],
                extra_records: &[],
            },
        )
        .expect("the gates run");
        let unrealized: Vec<&Defect> = report
            .errors
            .iter()
            .filter(|defect| defect.code == "E-UNREALIZED")
            .collect();
        assert_eq!(
            unrealized
                .iter()
                .map(|defect| (defect.signature.as_str(), defect.message.as_str()))
                .collect::<Vec<_>>(),
            [
                (
                    format!("unrealized:{LEFT}:{RIGHT}:x-height").as_str(),
                    format!("{left} -> {right} at x-height: gap 1, want 0").as_str()
                ),
                (
                    format!("unrealized:{RIGHT}:{LEFT}:x-height").as_str(),
                    format!("{right} -> {left}: junction_gap needs a live exit on the left and a live entry on the right").as_str()
                ),
            ]
        );
        let exit_anchor = report
            .errors
            .iter()
            .find(|defect| defect.signature == format!("anchor:{LEFT}:exit"))
            .expect("the exit anchor is off its ink");
        assert_eq!(
            exit_anchor.message,
            format!("{left}: exit anchor x=4 but rightmost ink + 1 at y=5 is 3")
        );
        assert!(report.unused_records.is_empty());
        let [errors, flags, unused, waiting, notes] = summary_lines(&report);
        assert_eq!(errors.len(), report.errors.len());
        assert!(errors[0].starts_with("E-"));
        assert!(flags.is_empty() && unused.is_empty() && waiting.is_empty());
        assert_eq!(notes, report.notes);
    }

    /// The band gate reads every extend record of the two runes at the junction's height: an extension short of every band is an error, one past them a flag, each message listing the bands sorted.
    #[test]
    fn an_extension_outside_every_band_is_an_error_short_of_them_and_a_flag_past_them() {
        let index = ams_kernel::index::fixtures::index_of(&fixture::spec_dump_with(
            fixture::BANDS,
            "baseline",
        ));
        let view = View::new(&index);
        let glyphs = glyphs();
        let tables = [table(&[])];
        let report = run_gates(
            view,
            &Inputs {
                tables: &tables,
                joins: &[joins(&[
                    (LEFT, RIGHT, "x-height", 1),
                    (LEFT, RIGHT, "x-height", 3),
                    (LEFT, RIGHT, "x-height", 5),
                ])],
                glyphs: &glyphs,
                allow: &HashSet::default(),
                kern_cells: &[],
                member_values: &[],
                extra_records: &[],
            },
        )
        .expect("the gates run");
        let left = repr_cell(&glyphs[0].0);
        let right = repr_cell(&glyphs[1].0);
        let bands = |defects: &[Defect]| -> Vec<String> {
            lines(defects)
                .into_iter()
                .filter(|line| line.starts_with("E-EXTENSION-BAND"))
                .collect()
        };
        assert_eq!(
            bands(&report.errors),
            [format!(
                "E-EXTENSION-BAND band:{left}:{right}:x-height:1: {left} -> {right}: extension 1 outside every authored band [(2, 3), (3, 4)]"
            )]
        );
        assert_eq!(
            bands(&report.flags),
            [format!(
                "E-EXTENSION-BAND band:{left}:{right}:x-height:5: {left} -> {right}: extension 5 outside every authored band [(2, 3), (3, 4)]"
            )]
        );
    }

    /// A coverage-only entry at a height the registry does not declare cannot be checked, and the run is refused rather than the row passed over.
    #[test]
    fn a_coverage_only_entry_at_an_undeclared_height_is_refused() {
        let index = ams_kernel::index::fixtures::index_of(&fixture::spec_dump_with("[]", "top"));
        let refusal = run_gates(
            View::new(&index),
            &Inputs {
                tables: &[],
                joins: &[],
                glyphs: &Vec::new(),
                allow: &HashSet::default(),
                kern_cells: &[],
                member_values: &[],
                extra_records: &[],
            },
        )
        .expect_err("refused");
        assert_eq!(
            refusal,
            "qsNo.bare entry top (selectable: false) names a height the registry does not declare"
        );
    }
}
