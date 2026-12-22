//! The defect gates over the alphabet (`defects.run_gates`), which check the tables and the settled cells' glyph records before any font exists, so a drawing that cannot render what settlement decided is caught at its cell rather than in a shaped text. A gate's finding is a defect: a code, a signature and a message. A defect whose signature the reviewed allow-list (`engine/contact-allow.yaml`) holds is blessed; any other is an error, which fails the build, or a flag, which is only reported. The gates run in the order below, each with why it exists and what it reports. A height's row is read where the registry places it, as [`crate::geometry`] reads it.
//!
//! **A signature names its fault's size** where an edit to a drawing can make the same fault worse, so an allow-list entry blesses the fault as large as it was reviewed and a larger or a smaller one is asked about again: `reach<n>` and `apart<n>`, `off<±n>`, `gap<±n>`, a band's extension, `px<n>`, and `edges<n>`, each specified with its gate. A joined pair's contact at a row carries none: the row either touches or does not, one more row is a finding of its own, and ink that goes on into the neighbor's is an overlap.
//!
//! **E-DANGLE.** A side the cell declines keeps its base drawing's ink unless an `unjoined:` binding redraws it, and an exit declared `unjoined: safe` claims that ink is part of a stroke, not a connector left hanging toward a neighbor that is not there. For each settled cell's glyph in minting order, each of its safety checks, an exit height whose `unjoined:` is unset or `safe`: the exit row at that height must hold no connector ink reaching toward the missing neighbor ([`crate::geometry::verify_unjoined_safe`]). Signature `dangle:<glyph>:exit:<height>:reach<n>`, `n` the pixels that reach out ([`crate::geometry::reaching_ink`]), with `:apart<n>` after it when they stand clear of the rest of the letter, `n` the blank columns and rows between ([`crate::geometry::reach_apart`]); message `<cell>: declined exit at <height> has reaching ink and no unjoined binding`, where `<cell>` is the cell's `repr`. An error.
//!
//! **E-ANCHOR.** A cursive join puts the left glyph's exit anchor on the right glyph's entry anchor, so an anchor that is not on the edge of its row's ink opens a gap or an overlap at every join through it. For each settled cell's glyph, its entry anchor unless the entry is exempt from the convention must sit on the leftmost ink of its row (`anchor:<glyph>:entry:off<±n>`, `n` the anchor's x less the ink's, or `anchor:<glyph>:entry:no-ink` for a row with none; `<cell>: entry anchor x=<x> but leftmost ink at y=<y> is <x'|absent>`), and its exit anchor unless exempt one past the rightmost ink of its row, read at the exit's `exit_ink_y` when it has one (`anchor:<glyph>:exit:` with the same ending; `<cell>: exit anchor x=<x> but rightmost ink + 1 at y=<y> is <x'|absent>`). A coverage-only entry (`selectable: false`) is never settled into a cell, but its anchor still reaches the font, so for each rune, stance and declared entry row that is not selectable and not exempt, the row's x must be the leftmost ink of the stance's base drawing at its height (`anchor:<rune>.<stance>.en-<height>:coverage-only:` with the same ending; `<rune>.<stance> entry <height> (selectable: false) anchor x=<x> but leftmost ink at y=<y> is <x'|absent>`); a row at a height the registry does not declare is an error of the run. Errors.
//!
//! **E-ADJUSTMENT.** An adjustment token in a glyph's name says the drawing is so many pixels longer or shorter on one side, and a glyph that carries the name without the pixels closes its join all the same, since its ink and its anchor fall short together: no other gate, nor any check that compares names and anchors, sees that. So each settled cell that carries an `ext`, `con` or `trim` token is realized once with its `locked` and `bind` tokens alone, the others are applied to that drawing in the cell's own order ([`with_token`]), and the glyph must be the result: the same ink, the same width, which sets its advance, and the same anchors. An extension adds its pixels past the side's outermost ink on the anchor's row, widening the drawing where they pass its edge, and moves the anchor out by them; a contraction removes the side's outermost pixels and moves the anchor in; and a trim removes them and leaves the anchor. The tokens are applied together because the order matters: over a one-pixel stroke end, an extension and then a contraction on one side leave other ink than the two the other way around.
//!
//! The message names the token at fault where the glyph shows it ([`fault_of`]): `<glyph>: draws the same as <glyph without the token>, so '<token>' is lost`, or `<glyph>: draws '<token>' as <n> pixels`. Otherwise it is `<glyph>: is not <glyph without its tokens> with '<token>' and nothing else changed`, with every token listed when there are several. A cell whose tokens cannot be applied is reported as `<glyph>: cannot be held to its name: <why>`, and the run goes on. Signature `adjustment:<glyph>:<token>`, the tokens joined with `+` when the message names several. Always an error, which no allow-list signature blesses, since no drawing makes the name true.
//!
//! **The join rows** are what settlement decided two cells do at their junction, so the drawings must realize each one. They are read configuration by configuration in table order and row by row, each row's two cells found among the settled cells by glyph name, by their label with heights named, or by their label with heights as y values, the last cell to carry a spelling taking it. A row is skipped when its two cells, its junction (none for `break`) and its extension repeat an earlier row's, or when either cell is not a settled cell. The table for every combination of the stylistic sets comes after the configurations', so a row first met there is one no configuration has: a combination of the sets with no table of its own makes it, or only a window that mixes the states of the letters' sets does, which no text holds. The message of each finding over such a row ends by saying which, as far as texts of the two letters with one more on each side show ([`crate::combinations`]): `(in <letters> with <sets> on)`, or `(in a window no text holds, as far as texts with up to one letter before these two and one after show)`. Its signature is the same either way. For a join:
//!
//! - **E-UNREALIZED**: a join must close, its two strokes meeting with no blank pixel between them and no overlap. The junction gap ([`crate::geometry::junction_gap`]) at the junction's height must be 0. Signature `unrealized:<left glyph>:<right glyph>:<height>:gap<±gap>`, message `<left cell> -> <right cell> at <height>: gap <gap>, want 0`; or, when the gap cannot be read, `unrealized:<left glyph>:<right glyph>:<height>:unread:gap<±n>`, `n` the smallest gap of any row ([`crate::geometry::nearest_gap`]) and `:gap<±n>` left out when there is none, `<left cell> -> <right cell>: <why>`. An error.
//! - **E-EXTENSION-BAND**, for a positive extension: the pixels a junction carries come from extend records, each authored with the band of lengths it allows, and a join row does not say which record applied, so the check is against every band that could have. Every extend record of the left rune whose `exit` is the height and of the right rune whose `entry` is, gives a band, its `ok` or `(by, by)`. With no band the finding is `band:<left cell>:<right cell>:<height>:<n>`, `<left cell> -> <right cell>: junction carries extension <n> but neither rune declares an extend at that side and height`, an error; with an extension outside every band it is the same signature, `<left cell> -> <right cell>: extension <n> outside every authored band <bands>`, an error below every band's low end and otherwise a flag. `<bands>` is every band, a repeated one included, sorted ascending and written `[(low, high), …]`, as `[(1, 1), (2, 3)]`.
//!
//! **E-CONTACT**: two glyphs the font sets side by side must not share ink, which would merge them, two joined glyphs must touch only at their junction row, and a kern must not make two unjoined ones touch or carry one's stroke past the other's. It overlays the row's two glyphs ([`crate::geometry::ink_cells`]). A join places the right glyph's entry anchor on the left's exit anchor; a break places it at the left glyph's compiled advance (its `advance_width`, or its drawing's width plus 2 less the Senior tightening's pixel) plus the kern stage's value for the pair. Shared ink is `contact:<left glyph>:<right glyph>:overlap:px<n>`, `n` the shared pixels, with `:kern<value>` (signed) after it for a kerned break, message `<left glyph> + <right glyph>: ink overlap at <the first four shared pixels>`. At a kerned break two more findings read the ink the glyphs do not share. A pixel of one glyph that has a pixel of the other directly beside, above or below it touches it, and a meeting of corners does not: `contact:<left glyph>:<right glyph>:touch:edges<n>:kern<value>`, `n` the pixel edges where the glyphs touch, message `<left glyph> + <right glyph>: a kern of <value> makes the ink touch at rows [<y>, …], pixel edges shared: <n>`. A row where the right glyph's first ink stands left of the left glyph's last, and where the break would not place it so with no kern, is passed: `contact:<left glyph>:<right glyph>:past:px<n>:kern<value>`, `n` the pixels from the one to the other added over the passed rows, message `<left glyph> + <right glyph>: a kern of <value> carries the right glyph's ink past the left's at rows [<y>, …], pixels past: <n>`. The rows ascend. A break with no kern is checked for shared ink alone. On a join, each row other than the junction's where the left glyph's ink sits directly left of the right glyph's is `contact:<left glyph>:<right glyph>:y<row>`, `<left glyph> + <right glyph>: off-anchor ink contact at y=<row> (junction is y=<junction>)`, in ascending row order. Errors. After the rows, every break the kern stage moves that no join row checked, in the order of the two cells' `repr`s, is overlaid the same way, its records from the settled cells or else from the kern stage's realized overlay sources and kern glyphs. A cosmetic copy ([`crate::mint`]) takes its cell's place in the font under its set and kerns as its cell does, so last, for each break the kern stage moves whose left or right cell has a copy, in the same order, the copies are overlaid at the break's value: the left copy with the right glyph, the left glyph with the right copy, and the two copies, those of them there are, each under the copy's name.
//!
//! **Dead policy** reports no defect: it lists the records and unlocks no settlement fired, so a stale one is found, telling apart those that only wait for a letter the alphabet lacks. A record is exercised when its provenance (`file:path`) is cited: by a table's cited provenance or by one of its rules' provenance. For each rune in order, its refuse, prefer, extend, contract and resolve records, then for each stance its scoped entry rows, its scoped exit rows and its unlocks: an unexercised record or unlock whose `when:` has a family-constrained condition (left, right and each `then:` hop; a condition's families are its `family` and the members of each `class` it names, a registry predicate class or else the rune's own group) naming no modeled rune waits on an absent family, `<label> (partners: <the unmodeled families of those conditions, sorted, joined by ", ">)`; any other is unused, `<label>`. A record's label is its provenance, or `<rune>.policy.<kind>` without one; an unlock's its provenance or `<rune>.<stance>.unlocks.<feature>`. A scoped row whose provenance is not cited, labeled `<rune>.<stance>.<entries|exits>.<height>.scope`, waits on an absent family when every one of its conditions names families and none a modeled one, and is otherwise unused unless its label is cited.
//!
//! **The summary's fields**, the `pipeline_summary.json` fields the gates own, which a `--gates-only` pass rewrites alone (`run_build_gates.run_gates_only`): the errors and the flags each as `<code> <signature>: <message>` in report order, the unused records and the records waiting on an absent family sorted, the allow-list's signatures no finding matched sorted (`unmatched_allows`), and the notes: `gates ran over <glyphs> glyphs and <configurations> configurations; <errors> errors, <flags> flags, <blessed> blessed`, and, when any signature went unmatched, `<unmatched> of <signatures> allow-list signatures match no finding`. An unmatched signature is never an error: its finding may have gone with an edit to a drawing, or its letters may be outside a narrowed alphabet. It is listed because a later edit that draws the finding again would be blessed unread.

use std::collections::{BTreeMap, BTreeSet};

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::kern_input::GlyphRecord;
use ams_kernel::model::{Condition, Provenance, Rune, When};

use crate::combinations::{Row, holders};
use crate::geometry::{
    Adjustment, ink_cells, ink_span, junction_gap, nearest_gap, parse_adjustment, reach_apart,
    reaching_ink, realize, verify_unjoined_safe,
};
use crate::markers::EVERY_SET;
use crate::mint::Records;
use crate::pyjson::repr_pairs;
use crate::surface::resolve_cell;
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
    pub unmatched_allows: Vec<String>,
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

/// What the gates read beside the spec: the tables and their join tables, the settled cells' glyphs, the allow-list, the kern stage's member values over `kern_cells` (`(left, right)` as indexes into it), the records of the cells such a break names that are not settled cells, and each cosmetic copy beside the settled cell it redraws.
pub struct Inputs<'a> {
    pub tables: &'a [Table],
    pub joins: &'a [JoinTable],
    pub glyphs: &'a Records,
    pub allow: &'a HashSet<String>,
    pub kern_cells: &'a [Cell],
    pub member_values: &'a [((usize, usize), i64)],
    pub extra_records: &'a [(Cell, GlyphRecord)],
    pub cosmetic: &'a [(&'a Cell, &'a GlyphRecord)],
}

/// Runs every gate, as the module docstring says.
pub fn run_gates(view: View<'_>, inputs: &Inputs<'_>) -> Result<Report, String> {
    let mut report = Report::default();
    check_dangle(view, &mut report, inputs)?;
    check_anchors(&mut report, inputs);
    check_coverage_only_anchors(view, &mut report, inputs.allow)?;
    check_adjustments(view, &mut report, inputs.glyphs);
    check_joins(view, &mut report, inputs)?;
    check_dead_policy(view, &mut report, inputs.tables);
    let configs = inputs
        .tables
        .iter()
        .filter(|table| table.config != EVERY_SET);
    let configs = configs.count();
    let one = if configs < inputs.tables.len() {
        " and the table for every combination of the stylistic sets"
    } else {
        ""
    };
    report.notes.push(format!(
        "gates ran over {} glyphs and {configs} configurations{one}; {} errors, {} flags, {} blessed",
        inputs.glyphs.len(),
        report.errors.len(),
        report.flags.len(),
        report.blessed.len()
    ));
    let matched: HashSet<&str> = report
        .blessed
        .iter()
        .map(|defect| defect.signature.as_str())
        .collect();
    let mut unmatched: Vec<String> = inputs
        .allow
        .iter()
        .filter(|signature| !matched.contains(signature.as_str()))
        .cloned()
        .collect();
    unmatched.sort();
    if !unmatched.is_empty() {
        report.notes.push(format!(
            "{} of {} allow-list signatures match no finding",
            unmatched.len(),
            inputs.allow.len()
        ));
    }
    report.unmatched_allows = unmatched;
    Ok(report)
}

fn height_y(view: View<'_>, height: &str) -> Result<i64, String> {
    view.height_y(height)
        .ok_or_else(|| format!("unknown height '{height}'"))
}

fn shown(span: Option<i64>) -> String {
    span.map_or_else(|| "absent".to_owned(), |x| x.to_string())
}

/// An anchor's distance from the ink it is held to, as its signature names it: `off+1` for an anchor one pixel right of the ink, `no-ink` for a row with none.
fn offset(anchor: i64, ink: Option<i64>) -> String {
    ink.map_or_else(
        || "no-ink".to_owned(),
        |ink| format!("off{:+}", anchor - ink),
    )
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
                        signature: format!(
                            "dangle:{}:{side}:{height}:reach{}{}",
                            record.name,
                            reaching_ink(record, side == "exit", y),
                            match reach_apart(record, side == "exit", y) {
                                0 => String::new(),
                                apart => format!(":apart{apart}"),
                            }
                        ),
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
                        signature: format!(
                            "anchor:{}:entry:{}",
                            record.name,
                            offset(x, span.map(|(left, _)| left))
                        ),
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
                        signature: format!(
                            "anchor:{}:exit:{}",
                            record.name,
                            offset(x, span.map(|(_, right)| right + 1))
                        ),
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
                                "anchor:{rune_name}.{stance_name}.en-{height}:coverage-only:{}",
                                offset(row.x, span.map(|(left, _)| left))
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

/// What a glyph draws and where it joins: its ink pixels, its drawing's width, its entry and exit anchors, and its coverage-only entry anchor.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Drawing {
    ink: BTreeSet<(i64, i64)>,
    width: i64,
    entry: Option<(i64, i64)>,
    exit: Option<(i64, i64)>,
    entry_curs_only: Option<(i64, i64)>,
}

impl Drawing {
    fn of(record: &GlyphRecord) -> Self {
        let columns = record.bitmap.iter().map(|row| row.chars().count()).max();
        Self {
            ink: ink_cells(record, 0),
            width: i64::try_from(columns.unwrap_or(0)).expect("a width fits an i64"),
            entry: record.entry,
            exit: record.exit,
            entry_curs_only: record.entry_curs_only,
        }
    }
}

/// `plain` with one `ext`, `con` or `trim` token's change, drawn as `by` pixels, as the module docstring's **E-ADJUSTMENT** says, and `None` when the side has no anchor or its row too little ink. An entry extension keeps its anchor on the leftmost column, so the rest of the drawing moves right by the pixels.
fn with_token(plain: &Drawing, adjustment: &Adjustment<'_>, by: usize) -> Option<Drawing> {
    let (entry, gains, follows) = match *adjustment {
        Adjustment::Extend { entry, .. } => (entry, true, true),
        Adjustment::Contract { entry, .. } => (entry, false, true),
        Adjustment::Trim { entry, .. } => (entry, false, false),
        Adjustment::Locked | Adjustment::Bind { .. } => return None,
    };
    let pixels = i64::try_from(by).ok()?;
    let shift = if gains && entry { pixels } else { 0 };
    let moved = |point: Option<(i64, i64)>| point.map(|(x, y)| (x + shift, y));
    let mut drawing = Drawing {
        ink: plain.ink.iter().map(|(x, y)| (x + shift, *y)).collect(),
        width: plain.width + shift,
        entry: moved(plain.entry),
        exit: moved(plain.exit),
        entry_curs_only: moved(plain.entry_curs_only),
    };
    let anchor = if entry {
        &mut drawing.entry
    } else {
        &mut drawing.exit
    };
    let (x, y) = (*anchor)?;
    let mut row: Vec<i64> = drawing
        .ink
        .iter()
        .filter(|(_, at)| *at == y)
        .map(|(column, _)| *column)
        .collect();
    let outward = if entry { -1 } else { 1 };
    row.sort_unstable_by_key(|column| -outward * column);
    if gains {
        let edge = *row.first()?;
        drawing
            .ink
            .extend((1..=pixels).map(|step| (edge + outward * step, y)));
        if !entry {
            drawing.width = drawing.width.max(edge + pixels + 1);
        }
    } else {
        for column in row.get(..by)? {
            drawing.ink.remove(&(*column, y));
        }
    }
    if follows {
        let step = if gains { outward } else { -outward };
        *anchor = Some((x + step * pixels, y));
    }
    Some(drawing)
}

/// How many pixels an `ext`, `con` or `trim` token names, and `None` for a `locked` or `bind` token.
fn pixels_of(adjustment: &Adjustment<'_>) -> Option<usize> {
    match *adjustment {
        Adjustment::Extend { by, .. }
        | Adjustment::Contract { by, .. }
        | Adjustment::Trim { by, .. } => Some(by),
        Adjustment::Locked | Adjustment::Bind { .. } => None,
    }
}

/// What is wrong with a glyph under its cell's tokens: the tokens at fault, and what the message says after the glyph's name. `None` for a glyph that draws what its name says, and an error when the cell's tokens cannot be applied.
///
/// A glyph that draws none of its tokens has lost them all. Failing that, a token is known to be at fault when drawing it as some other count of pixels, 0 for a lost one, gives the glyph, and drawing no other token so does. Any other glyph is held against all its tokens.
fn fault_of<'c>(
    view: View<'_>,
    cell: &'c Cell,
    record: &GlyphRecord,
) -> Result<Option<(Vec<&'c str>, String)>, String> {
    let mut held = cell.clone();
    held.adjustments.clear();
    let mut tokens: Vec<(&str, Adjustment<'_>, usize)> = Vec::new();
    for token in &cell.adjustments {
        let adjustment = parse_adjustment(token)?;
        match pixels_of(&adjustment) {
            Some(by) => tokens.push((token, adjustment, by)),
            None => held.adjustments.push(token.clone()),
        }
    }
    if tokens.is_empty() {
        return Ok(None);
    }
    let plain = realize(
        view,
        &held,
        &resolve_cell(view, &held)?,
        &view.label(&held)?,
    )?;
    let (drawn, bare) = (Drawing::of(record), Drawing::of(&plain));
    let mut wanted = bare.clone();
    for (token, adjustment, by) in &tokens {
        wanted = with_token(&wanted, adjustment, *by).ok_or_else(|| {
            format!("'{token}' finds no anchor on its side or too little ink on the anchor's row")
        })?;
    }
    if drawn == wanted {
        return Ok(None);
    }
    let all: Vec<&str> = tokens.iter().map(|(token, ..)| *token).collect();
    let listed = all
        .iter()
        .map(|token| format!("'{token}'"))
        .collect::<Vec<_>>()
        .join(" and ");
    if drawn == bare {
        let verb = if all.len() == 1 { "is" } else { "are" };
        return Ok(Some((
            all,
            format!("draws the same as {}, so {listed} {verb} lost", plain.name),
        )));
    }
    let drawn_with = |at: usize, count: usize| {
        let mut drawing = bare.clone();
        for (index, (_, adjustment, by)) in tokens.iter().enumerate() {
            drawing = with_token(&drawing, adjustment, if index == at { count } else { *by })?;
        }
        Some(drawing)
    };
    let most = usize::try_from(drawn.width).unwrap_or(0);
    let found: Vec<(usize, usize)> = (0..tokens.len())
        .flat_map(|at| (0..=most).map(move |count| (at, count)))
        .filter(|(at, count)| drawn_with(*at, *count).as_ref() == Some(&drawn))
        .collect();
    if let Some(&(at, count)) = found.first()
        && found.iter().all(|(other, _)| *other == at)
    {
        let token = tokens[at].0;
        let mut without = cell.clone();
        without.adjustments.retain(|other| other != token);
        let message = match count {
            0 => format!(
                "draws the same as {}, so '{token}' is lost",
                view.label(&without)?
            ),
            1 => format!("draws '{token}' as 1 pixel"),
            _ => format!("draws '{token}' as {count} pixels"),
        };
        return Ok(Some((vec![token], message)));
    }
    Ok(Some((
        all,
        format!(
            "is not {} with {listed} and nothing else changed",
            plain.name
        ),
    )))
}

fn check_adjustments(view: View<'_>, report: &mut Report, glyphs: &Records) {
    for (cell, record) in glyphs {
        let (tokens, message) = match fault_of(view, cell, record) {
            Ok(None) => continue,
            Ok(Some(fault)) => fault,
            Err(why) => (
                cell.adjustments.iter().map(String::as_str).collect(),
                format!("cannot be held to its name: {why}"),
            ),
        };
        report.errors.push(Defect {
            code: "E-ADJUSTMENT",
            signature: format!("adjustment:{}:{}", record.name, tokens.join("+")),
            message: format!("{}: {message}", record.name),
        });
    }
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

/// A join row that only the table [`EVERY_SET`] has, and how many errors and flags the report held before and after its checks.
struct Combined {
    row: Row,
    runes: (String, String),
    before: (usize, usize),
    after: (usize, usize),
}

/// Ends the message of each finding over `combined` rows with the text that holds the row, or with the word that none was found, as the module docstring's **The join rows** says. The rows between the same two letters are looked for together.
fn say_where_combined(
    view: View<'_>,
    report: &mut Report,
    tables: &[JoinTable],
    combined: &[Combined],
) -> Result<(), String> {
    let tabled: Vec<&str> = tables
        .iter()
        .map(|table| table.config.as_str())
        .filter(|config| *config != EVERY_SET)
        .collect();
    let mut by_runes: BTreeMap<(&str, &str), Vec<&Combined>> = BTreeMap::new();
    for found in combined {
        let (left, right) = &found.runes;
        by_runes.entry((left, right)).or_default().push(found);
    }
    for (runes, found) in by_runes {
        let rows: Vec<Row> = found.iter().map(|found| found.row.clone()).collect();
        for (found, text) in found
            .iter()
            .zip(holders(view.index, &tabled, runes, &rows)?)
        {
            let place = text.map_or_else(
                || "in a window no text holds, as far as texts with up to one letter before these two and one after show".to_owned(),
                |text| format!("in {text}"),
            );
            let errors = &mut report.errors[found.before.0..found.after.0];
            let flags = &mut report.flags[found.before.1..found.after.1];
            for defect in errors.iter_mut().chain(flags) {
                defect.message.push_str(&format!(" ({place})"));
            }
        }
    }
    Ok(())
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
    let mut combined: Vec<Combined> = Vec::new();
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
            let before = (report.errors.len(), report.flags.len());
            if let Some(height) = join {
                let junction = format!(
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
                            signature: format!(
                                "{junction}:unread{}",
                                nearest_gap(left_record, right_record)
                                    .map_or_else(String::new, |gap| format!(":gap{gap:+}"))
                            ),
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
                            signature: format!("{junction}:gap{gap:+}"),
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
            let after = (report.errors.len(), report.flags.len());
            if joins.config == EVERY_SET && after != before {
                combined.push(Combined {
                    row: Row {
                        left: view.label(left_cell)?,
                        right: view.label(right_cell)?,
                        junction: join.map(str::to_owned),
                        extension: row.extension,
                    },
                    runes: (left_cell.rune.clone(), right_cell.rune.clone()),
                    before,
                    after,
                });
            }
        }
    }
    say_where_combined(view, report, inputs.joins, &combined)?;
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
    let copies: HashMap<&Cell, &GlyphRecord> = inputs.cosmetic.iter().copied().collect();
    let mut redrawn: Vec<(String, String, &Cell, &Cell, i64)> = kern
        .iter()
        .map(|((left, right), value)| {
            (
                &inputs.kern_cells[*left],
                &inputs.kern_cells[*right],
                *value,
            )
        })
        .filter(|(left, right, _)| copies.contains_key(left) || copies.contains_key(right))
        .map(|(left, right, value)| (repr_cell(left), repr_cell(right), left, right, value))
        .collect();
    redrawn.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
    for (_, _, left, right, value) in redrawn {
        let (left_copy, right_copy) = (copies.get(left).copied(), copies.get(right).copied());
        let (left, right) = (records.get(left).copied(), records.get(right).copied());
        for (left, right) in [
            (left_copy, right),
            (left, right_copy),
            (left_copy, right_copy),
        ] {
            if let (Some(left), Some(right)) = (left, right) {
                check_contact(report, inputs.allow, left, right, None, value);
            }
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
                signature: format!("band:{shown_left}:{shown_right}:{height}:{extension}"),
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

/// The advance a break places the right glyph at: the record's `advance_width`, or its drawing's width plus 2 less the Senior tightening's pixel, as the compile advances a Senior Quikscript letter (`crate::assembly`).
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

/// A glyph's ink pixels, `(x, y)`, as a break places it.
type Ink = BTreeSet<(i64, i64)>;

/// Report the ink that a kern makes touch or carries past the other glyph's, over the two glyphs' ink as the kerned break places it.
fn check_kerned_ink(
    report: &mut Report,
    allow: &HashSet<String>,
    left: &GlyphRecord,
    right: &GlyphRecord,
    kern: i64,
    (left_ink, right_ink): (&Ink, &Ink),
) {
    let mut edges = 0;
    let mut touching = BTreeSet::new();
    let mut past = 0;
    let mut passed = BTreeSet::new();
    let on = |ink: &Ink, row: i64| -> Vec<i64> {
        let row = ink.iter().filter(|(_, y)| *y == row);
        row.map(|(x, _)| *x).collect()
    };
    let left_only: Ink = left_ink.difference(right_ink).copied().collect();
    let right_only: Ink = right_ink.difference(left_ink).copied().collect();
    for (x, y) in &left_only {
        for beside in [(x + 1, *y), (x - 1, *y), (*x, y + 1), (*x, y - 1)] {
            if right_only.contains(&beside) {
                edges += 1;
                touching.extend([*y, beside.1]);
            }
        }
    }
    for y in left_only.iter().map(|(_, y)| *y).collect::<BTreeSet<_>>() {
        let ends = |left: &Ink, right: &Ink| {
            Some((
                on(left, y).into_iter().max()?,
                on(right, y).into_iter().min()?,
            ))
        };
        if let (Some((last, first)), Some((whole_last, whole_first))) =
            (ends(&left_only, &right_only), ends(left_ink, right_ink))
            && first < last
            && whole_first - kern >= whole_last
        {
            past += last - first;
            passed.insert(y);
        }
    }
    let rows = |rows: &BTreeSet<i64>| format!("{:?}", rows.iter().collect::<Vec<_>>());
    if edges > 0 {
        report.report(
            allow,
            Defect {
                code: "E-CONTACT",
                signature: format!(
                    "contact:{}:{}:touch:edges{edges}:kern{kern:+}",
                    left.name, right.name
                ),
                message: format!(
                    "{} + {}: a kern of {kern:+} makes the ink touch at rows {}, pixel edges shared: {edges}",
                    left.name,
                    right.name,
                    rows(&touching)
                ),
            },
            true,
        );
    }
    if past > 0 {
        report.report(
            allow,
            Defect {
                code: "E-CONTACT",
                signature: format!(
                    "contact:{}:{}:past:px{past}:kern{kern:+}",
                    left.name, right.name
                ),
                message: format!(
                    "{} + {}: a kern of {kern:+} carries the right glyph's ink past the left's at rows {}, pixels past: {past}",
                    left.name,
                    right.name,
                    rows(&passed)
                ),
            },
            true,
        );
    }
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
                signature: format!(
                    "contact:{}:{}:overlap:px{}{kerned}",
                    left.name,
                    right.name,
                    overlap.len()
                ),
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
        if kern != 0 {
            check_kerned_ink(report, allow, left, right, kern, (&left_ink, &right_ink));
        }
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

/// The summary's defect fields, as the module docstring says: the errors, the flags, the unused records, the records waiting on an absent family, the allow-list's unmatched signatures, and the notes.
pub fn summary_lines(report: &Report) -> [Vec<String>; 6] {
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
        report.unmatched_allows.clone(),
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
                cosmetic: &[],
            },
        )
        .expect("the gates run");
        assert_eq!(
            lines(&report.errors),
            [
                "E-DANGLE dangle:qsMay.flat.en-y0:exit:baseline:reach2: CellId(rune='qsMay', stance='flat', entry='baseline', exit=None, adjustments=()): declined exit at baseline has reaching ink and no unjoined binding".to_owned(),
                "E-ANCHOR anchor:qsMay.flat.en-y0:entry:off+1: CellId(rune='qsMay', stance='flat', entry='baseline', exit=None, adjustments=()): entry anchor x=1 but leftmost ink at y=0 is 0".to_owned(),
                "E-ANCHOR anchor:qsNo.bare.en-baseline:coverage-only:off+1: qsNo.bare entry baseline (selectable: false) anchor x=1 but leftmost ink at y=0 is 0".to_owned(),
                format!("E-EXTENSION-BAND band:{left}:{right}:x-height:1: {left} -> {right}: junction carries extension 1 but neither rune declares an extend at that side and height"),
                format!("E-CONTACT contact:{LEFT}:{RIGHT}:overlap:px5: {LEFT} + {RIGHT}: ink overlap at [(2, 0), (2, 1), (2, 2), (2, 3)]"),
                format!("E-CONTACT contact:{RIGHT}:{LEFT}:overlap:px6:kern-2: {RIGHT} + {LEFT}: ink overlap at [(2, 0), (2, 1), (2, 2), (2, 3)]"),
                format!("E-CONTACT contact:qsMay.flat.en-y0:{RIGHT}:overlap:px1:kern-3: qsMay.flat.en-y0 + {RIGHT}: ink overlap at [(1, 0)]"),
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

    /// The table for every combination of the stylistic sets is no configuration, so the note counts the ones there are and names it beside them, and a finding over a row only it has says which text holds the row, or that none was found. ·No joins ·May at the x-height with `ss04` on; no text breaks between the same two cells, one of which exits. A row a configuration has says nothing of the kind.
    #[test]
    fn a_finding_only_the_one_table_has_says_whether_a_text_holds_it() {
        let index = fixture::index();
        let view = View::new(&index);
        let (left, right) = ("qsNo.bare.ex-y5", RIGHT);
        let glyphs: Records = vec![
            (
                cell("qsNo", "bare", None, Some("x-height")),
                record(left, &BOX, None, Some((3, 5))),
            ),
            (
                cell("qsMay", "loop", Some("x-height"), None),
                record(RIGHT, &OPEN, Some((1, 5)), None),
            ),
        ];
        let every_set = |rows| JoinTable {
            config: EVERY_SET.to_owned(),
            ..joins(rows)
        };
        let rows = [(left, right, "x-height", 0), (left, right, "break", 0)];
        let tables = [
            table(&[]),
            Table {
                config: EVERY_SET.to_owned(),
                ..table(&[])
            },
        ];
        let gated = |joins: &[JoinTable]| {
            let kern_cells: Vec<Cell> = glyphs.iter().map(|(cell, _)| cell.clone()).collect();
            let report = run_gates(
                view,
                &Inputs {
                    tables: &tables[..joins.len()],
                    joins,
                    glyphs: &glyphs,
                    allow: &HashSet::default(),
                    kern_cells: &kern_cells,
                    member_values: &[((0, 1), -2)],
                    extra_records: &[],
                    cosmetic: &[],
                },
            )
            .expect("the gates run");
            let contacts: Vec<String> = lines(&report.errors)
                .into_iter()
                .filter(|line| line.starts_with("E-CONTACT "))
                .collect();
            (contacts, report.notes)
        };
        let (known, notes) = gated(&[joins(&rows)]);
        assert!(
            known
                .iter()
                .all(|line| !line.contains("ss04") && !line.contains("no text"))
        );
        assert!(notes[0].starts_with("gates ran over 2 glyphs and 1 configurations; "));
        let (found, notes) = gated(&[joins(&[]), every_set(&rows)]);
        assert!(
            notes[0].starts_with("gates ran over 2 glyphs and 1 configurations and the table for every combination of the stylistic sets; "),
            "{notes:?}"
        );
        let kerned = |line: &String| line.contains(":kern-2:");
        assert!(known.iter().any(kerned) && !known.iter().all(kerned));
        let marked: Vec<String> = known
            .iter()
            .map(|line| {
                let place = if kerned(line) {
                    "in a window no text holds, as far as texts with up to one letter before these two and one after show"
                } else {
                    "in qsNo qsMay with ss04 on"
                };
                format!("{line} ({place})")
            })
            .collect();
        assert_eq!(found, marked);
        assert_eq!(gated(&[joins(&rows), every_set(&rows)]).0, known);
    }

    /// `cell` with `tokens`, and the glyph it is realized as.
    fn drawn(view: View<'_>, mut cell: Cell, tokens: &[&str]) -> (Cell, GlyphRecord) {
        cell.adjustments = tokens.iter().map(|token| (*token).to_owned()).collect();
        let plan = resolve_cell(view, &cell).expect("the cell resolves");
        let label = view.label(&cell).expect("the cell has a label");
        let record = realize(view, &cell, &plan, &label).expect("the cell is drawn");
        (cell, record)
    }

    /// ·May's loop entering at the baseline and exiting at the x-height with `tokens`.
    fn adjusted(view: View<'_>, tokens: &[&str]) -> (Cell, GlyphRecord) {
        let bare = cell("qsMay", "loop", Some("baseline"), Some("x-height"));
        drawn(view, bare, tokens)
    }

    /// The errors E-ADJUSTMENT gives a glyph, with every signature it gives on the allow-list.
    fn adjustment_errors(view: View<'_>, glyph: (Cell, GlyphRecord)) -> Vec<String> {
        let allow: HashSet<String> = glyph
            .0
            .adjustments
            .iter()
            .map(|token| format!("adjustment:{}:{token}", glyph.1.name))
            .collect();
        let report = run_gates(
            view,
            &Inputs {
                tables: &[],
                joins: &[],
                glyphs: &vec![glyph],
                allow: &allow,
                kern_cells: &[],
                member_values: &[],
                extra_records: &[],
                cosmetic: &[],
            },
        )
        .expect("the gates run");
        lines(&report.errors)
            .into_iter()
            .filter(|line| line.starts_with("E-ADJUSTMENT "))
            .collect()
    }

    /// The one error line E-ADJUSTMENT gives `glyph` against `tokens`, saying `message` after its name.
    fn fault(glyph: &str, tokens: &str, message: &str) -> [String; 1] {
        [format!(
            "E-ADJUSTMENT adjustment:{glyph}:{tokens}: {glyph}: {message}"
        )]
    }

    /// A glyph drawn with each token of its name passes; one that draws what it would without a token, ink and anchor both, has lost it; one drawn a pixel other than its token says draws it as that many; one with its anchor left behind, a pixel added elsewhere, a wider drawing or a moved coverage-only anchor is not the tokens' change alone; and the allow-list blesses none of them.
    #[test]
    fn a_glyph_draws_every_adjustment_its_name_carries() {
        let index = fixture::index();
        let view = View::new(&index);
        let sound: [&[&str]; 8] = [
            &[],
            &["en-ext-1"],
            &["ex-ext-2"],
            &["en-con-1"],
            &["ex-con-1"],
            &["en-trim-1"],
            &["en-ext-1", "ex-con-1"],
            &["en-trim-1", "ex-bind-cut"],
        ];
        for tokens in sound {
            assert_eq!(
                adjustment_errors(view, adjusted(view, tokens)),
                [""; 0],
                "{tokens:?}"
            );
        }
        let bare = "qsMay.loop.en-y0.ex-y5";
        let drawn_as = |tokens: &[&str], other: &[&str]| {
            let (cell, named) = adjusted(view, tokens);
            let mut record = adjusted(view, other).1;
            record.name = named.name;
            adjustment_errors(view, (cell, record))
        };
        for token in ["en-ext-1", "ex-ext-2", "en-con-1", "ex-con-1", "en-trim-1"] {
            assert_eq!(
                drawn_as(&[token], &[]),
                fault(
                    &format!("{bare}.{token}"),
                    token,
                    &format!("draws the same as {bare}, so '{token}' is lost")
                )
            );
        }
        let both = format!("{bare}.en-ext-1.ex-con-1");
        assert_eq!(
            drawn_as(&["en-ext-1", "ex-con-1"], &["en-ext-1"]),
            fault(
                &both,
                "ex-con-1",
                &format!("draws the same as {bare}.en-ext-1, so 'ex-con-1' is lost")
            )
        );
        assert_eq!(
            drawn_as(&["en-ext-1", "ex-con-1"], &[]),
            fault(
                &both,
                "en-ext-1+ex-con-1",
                &format!("draws the same as {bare}, so 'en-ext-1' and 'ex-con-1' are lost")
            )
        );
        assert_eq!(
            drawn_as(&["en-ext-1", "ex-con-1"], &["en-ext-1", "ex-con-2"]),
            fault(&both, "ex-con-1", "draws 'ex-con-1' as 2 pixels")
        );
        assert_eq!(
            drawn_as(&["en-ext-1", "ex-con-1"], &["en-ext-2", "ex-con-2"]),
            fault(
                &both,
                "en-ext-1+ex-con-1",
                &format!("is not {bare} with 'en-ext-1' and 'ex-con-1' and nothing else changed")
            )
        );
        assert_eq!(
            drawn_as(&["ex-con-1", "ex-con-2"], &["ex-con-2"]),
            fault(
                &format!("{bare}.ex-con-1.ex-con-2"),
                "ex-con-1+ex-con-2",
                &format!("is not {bare} with 'ex-con-1' and 'ex-con-2' and nothing else changed")
            ),
            "the first lost and the second drawn as 1 pixel leave one drawing"
        );
        assert_eq!(
            drawn_as(&["ex-ext-2"], &["ex-ext-1"]),
            fault(
                &format!("{bare}.ex-ext-2"),
                "ex-ext-2",
                "draws 'ex-ext-2' as 1 pixel"
            )
        );
        let other = |token: &str| {
            fault(
                &format!("{bare}.{token}"),
                token,
                &format!("is not {bare} with '{token}' and nothing else changed"),
            )
        };
        assert_eq!(drawn_as(&["en-con-1"], &["en-trim-1"]), other("en-con-1"));
        let changes: [fn(&mut GlyphRecord); 4] = [
            |record| record.exit = record.exit.map(|(x, y)| (x - 2, y)),
            |record| record.bitmap[5] = "#### ".to_owned(),
            |record| record.bitmap.iter_mut().for_each(|row| row.push(' ')),
            |record| record.entry_curs_only = Some((0, 5)),
        ];
        for change in changes {
            let (cell, mut record) = adjusted(view, &["ex-ext-2"]);
            change(&mut record);
            assert_eq!(adjustment_errors(view, (cell, record)), other("ex-ext-2"));
        }
    }

    /// A coverage-only entry anchor moves right with the drawing under an entry extension and stays under every other token, so a glyph that left it behind is not the extension's change alone.
    #[test]
    fn a_coverage_only_anchor_moves_with_an_entry_extension() {
        let dump = fixture::spec_dump().replacen(
            r#""entries":{"baseline":"#,
            &format!(
                r#""entries":{{"y3":{},"baseline":"#,
                ams_kernel::index::fixtures::row("y3", &[("selectable", "false")])
            ),
            1,
        );
        let dump = dump.replacen(r#""heights":{"#, r#""heights":{"y3":3,"#, 1);
        let index = ams_kernel::index::fixtures::index_of(&dump);
        let view = View::new(&index);
        for (tokens, x) in [
            (&["en-ext-2"][..], 2),
            (&["ex-ext-2"], 0),
            (&["en-con-1"], 0),
        ] {
            let glyph = adjusted(view, tokens);
            assert_eq!(glyph.1.entry_curs_only, Some((x, 3)), "{tokens:?}");
            assert_eq!(adjustment_errors(view, glyph), [""; 0], "{tokens:?}");
        }
        let (cell, mut record) = adjusted(view, &["en-ext-2"]);
        record.entry_curs_only = Some((0, 3));
        let bare = "qsMay.loop.en-y0.ex-y5";
        assert_eq!(
            adjustment_errors(view, (cell, record)),
            fault(
                &format!("{bare}.en-ext-2"),
                "en-ext-2",
                &format!("is not {bare} with 'en-ext-2' and nothing else changed")
            )
        );
    }

    /// Tokens that meet on one row are applied in the cell's order, over ·May's flat stance entering and exiting at the x-height with that row drawn `# #`, a one-pixel stroke at each end, or `#  `, one pixel in all: an extension with a contraction or a trim on one side, and one on each side, each draw what `realize` does, though leaving the extension out would give the contraction another pixel to remove or none.
    #[test]
    fn adjustments_that_meet_on_one_row_are_held_in_their_order() {
        for top in ["# #", "#  "] {
            let dump = fixture::spec_dump().replacen(
                r###"["## ","   ""###,
                &format!(r#"["{top}","   ""#),
                1,
            );
            let index = ams_kernel::index::fixtures::index_of(&dump);
            let view = View::new(&index);
            let bare = cell("qsMay", "flat", Some("x-height"), Some("x-height"));
            assert_eq!(drawn(view, bare.clone(), &[]).1.bitmap[0], top);
            for tokens in [
                ["ex-ext-1", "ex-con-1"],
                ["ex-ext-2", "ex-con-1"],
                ["ex-ext-2", "ex-con-2"],
                ["ex-ext-1", "ex-trim-1"],
                ["ex-ext-2", "ex-trim-2"],
                ["en-ext-1", "en-con-1"],
                ["en-ext-2", "en-con-2"],
                ["en-ext-2", "en-trim-2"],
                ["en-ext-1", "ex-con-1"],
                ["en-ext-1", "ex-trim-1"],
                ["en-con-1", "ex-ext-1"],
            ] {
                // The contraction leaves the one-pixel row no ink to extend, which `realize` refuses.
                if top == "#  " && tokens == ["en-con-1", "ex-ext-1"] {
                    continue;
                }
                let glyph = drawn(view, bare.clone(), &tokens);
                assert_eq!(
                    adjustment_errors(view, glyph),
                    [""; 0],
                    "{tokens:?} over {top:?}"
                );
            }
        }
    }

    /// A cell whose tokens cannot be applied, here a contraction of more ink than the row holds and an extension on a side the cell declines, is an error that names the glyph, and the gates run to their end.
    #[test]
    fn an_adjustment_that_cannot_be_applied_is_an_error_naming_the_glyph() {
        let index = fixture::index();
        let view = View::new(&index);
        for (exit, token) in [(Some("x-height"), "ex-con-4"), (None, "ex-ext-1")] {
            let (mut cell, record) =
                drawn(view, cell("qsMay", "loop", Some("baseline"), exit), &[]);
            cell.adjustments.push(token.to_owned());
            let name = record.name.clone();
            assert_eq!(
                adjustment_errors(view, (cell, record)),
                fault(
                    &name,
                    token,
                    &format!(
                        "cannot be held to its name: '{token}' finds no anchor on its side or too little ink on the anchor's row"
                    )
                )
            );
        }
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
                cosmetic: &[],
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
                    format!("unrealized:{LEFT}:{RIGHT}:x-height:gap+1").as_str(),
                    format!("{left} -> {right} at x-height: gap 1, want 0").as_str()
                ),
                (
                    format!("unrealized:{RIGHT}:{LEFT}:x-height:unread").as_str(),
                    format!("{right} -> {left}: junction_gap needs a live exit on the left and a live entry on the right").as_str()
                ),
            ]
        );
        let exit_anchor = report
            .errors
            .iter()
            .find(|defect| defect.signature == format!("anchor:{LEFT}:exit:off+1"))
            .expect("the exit anchor is off its ink");
        assert_eq!(
            exit_anchor.message,
            format!("{left}: exit anchor x=4 but rightmost ink + 1 at y=5 is 3")
        );
        assert!(report.unused_records.is_empty());
        let [errors, flags, unused, waiting, unmatched, notes] = summary_lines(&report);
        assert_eq!(errors.len(), report.errors.len());
        assert!(errors[0].starts_with("E-"));
        assert!(
            flags.is_empty() && unused.is_empty() && waiting.is_empty() && unmatched.is_empty()
        );
        assert_eq!(notes, report.notes);
    }

    /// A bless holds a fault at the size it was reviewed: with every finding of the drawings blessed, an edit that makes the same faults larger, or smaller, is asked about under signatures of its own, and a row that touches before and after is not.
    #[test]
    fn a_blessed_fault_is_asked_about_again_when_its_size_changes() {
        let index = fixture::index();
        let gated = |dangle: &str, bar: &str, exit: i64, allow: &HashSet<String>| {
            let mut left = record(
                "l",
                &[dangle, "#  ", "#  ", "#  ", "#  ", bar],
                None,
                Some((exit, 0)),
            );
            left.safety_checks = vec![("exit".to_owned(), "x-height".to_owned())];
            let right = record("r", &["#", "#"], Some((0, 0)), None);
            let glyphs = vec![
                (cell("qsMay", "loop", None, Some("baseline")), left),
                (cell("qsMay", "loop", Some("baseline"), None), right),
            ];
            run_gates(
                View::new(&index),
                &Inputs {
                    tables: &[],
                    joins: &[joins(&[("l", "r", "baseline", 0)])],
                    glyphs: &glyphs,
                    allow,
                    kern_cells: &[],
                    member_values: &[],
                    extra_records: &[],
                    cosmetic: &[],
                },
            )
            .expect("the gates run")
        };
        let signatures = |defects: &[Defect]| -> Vec<String> {
            defects
                .iter()
                .filter(|defect| !defect.signature.starts_with("anchor:qsNo"))
                .map(|defect| defect.signature.clone())
                .collect()
        };
        let reviewed = gated("## ", "## ", 1, &HashSet::default());
        assert_eq!(
            signatures(&reviewed.errors),
            [
                "dangle:l:exit:x-height:reach1",
                "anchor:l:exit:off-1",
                "unrealized:l:r:baseline:gap-1",
                "contact:l:r:overlap:px1",
                "contact:l:r:y1",
            ]
        );
        let allow: HashSet<String> = signatures(&reviewed.errors).into_iter().collect();
        assert!(signatures(&gated("## ", "## ", 1, &allow).errors).is_empty());
        let worse = gated("###", "###", 1, &allow);
        assert_eq!(
            signatures(&worse.errors),
            [
                "dangle:l:exit:x-height:reach2",
                "anchor:l:exit:off-2",
                "unrealized:l:r:baseline:gap-2",
            ]
        );
        assert_eq!(
            signatures(&worse.blessed),
            ["contact:l:r:overlap:px1", "contact:l:r:y1"]
        );
        assert_eq!(
            signatures(&gated("## ", "## ", 0, &allow).errors),
            [
                "anchor:l:exit:off-2",
                "unrealized:l:r:baseline:gap-2",
                "contact:l:r:overlap:px2",
            ]
        );
        assert_eq!(
            signatures(&gated("#  ", "   ", 1, &allow).errors),
            [
                "anchor:l:exit:no-ink",
                "unrealized:l:r:baseline:unread:gap+0"
            ]
        );
        let allow: HashSet<String> = signatures(&gated("#  ", "   ", 1, &allow).errors)
            .into_iter()
            .chain(allow)
            .collect();
        assert_eq!(
            signatures(&gated("# #", "   ", 2, &allow).errors),
            [
                "dangle:l:exit:x-height:reach1:apart1",
                "unrealized:l:r:baseline:unread:gap+1"
            ]
        );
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
                cosmetic: &[],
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
                cosmetic: &[],
            },
        )
        .expect_err("refused");
        assert_eq!(
            refusal,
            "qsNo.bare entry top (selectable: false) names a height the registry does not declare"
        );
    }

    fn contacts(defects: &[Defect]) -> Vec<&str> {
        defects
            .iter()
            .filter(|defect| defect.code == "E-CONTACT")
            .map(|defect| defect.signature.as_str())
            .collect()
    }

    /// Two bars one pixel wide, each standing at the left of its glyph, so a break between them touches at a kern of -1, overlaps at -2, and at -3 the right bar stands past the left one and touches it from there.
    fn bars(names: [&str; 2]) -> [GlyphRecord; 2] {
        names.map(|name| record(name, &["#"], None, None))
    }

    /// A kerned break whose cells are not settled is overlaid from the kern stage's own records, which a settled cell's record replaces, and one with a cell that has no record is passed over.
    #[test]
    fn a_kerned_break_of_unsettled_cells_reads_the_kern_stage_s_records() {
        let index = fixture::index();
        let (settled, overlay) = (
            cell("qsMay", "loop", None, None),
            cell("qsNo", "bare", None, None),
        );
        let absent = cell("qsNo", "bare", Some("baseline"), None);
        let [may, no] = bars(["may", "no"]);
        let gated = |extra: &[(Cell, GlyphRecord)]| {
            run_gates(
                View::new(&index),
                &Inputs {
                    tables: &[],
                    joins: &[],
                    glyphs: &vec![(settled.clone(), may.clone())],
                    allow: &HashSet::default(),
                    kern_cells: &[settled.clone(), overlay.clone(), absent.clone()],
                    member_values: &[((0, 1), -2), ((1, 0), -3), ((1, 2), -2), ((1, 1), -1)],
                    extra_records: extra,
                    cosmetic: &[],
                },
            )
            .expect("the gates run")
        };
        let blank = record("stale", &[" "], None, None);
        assert_eq!(
            contacts(&gated(&[(settled.clone(), blank), (overlay.clone(), no.clone())]).errors),
            [
                "contact:may:no:overlap:px1:kern-2",
                "contact:no:may:touch:edges1:kern-3",
                "contact:no:may:past:px1:kern-3",
                "contact:no:no:touch:edges1:kern-1"
            ]
        );
        assert!(contacts(&gated(&[]).errors).is_empty());
    }

    /// What a kern does to the ink two unjoined letters do not share: a pixel edge where they touch, side by side or one above the other, counts and a corner does not, and a row where the right letter's ink has gone past the left's counts how far. Each is one finding that names the kern, the rows and its size, and a bless holds one kern and one size. A row that is passed with no kern is not the kern's doing, and with no kern the gate looks for shared ink alone.
    #[test]
    fn a_kern_that_makes_unjoined_letters_touch_or_pass_is_an_error() {
        let index = fixture::index();
        let (may, no) = (
            cell("qsMay", "loop", None, None),
            cell("qsNo", "bare", None, None),
        );
        let gated =
            |left: &[&str], right: &[&str], advance: Option<i64>, by: i64, allow: &[&str]| {
                let mut left = record("may", left, None, None);
                left.advance_width = advance;
                let moved = [((0, 1), by)];
                run_gates(
                    View::new(&index),
                    &Inputs {
                        tables: &[],
                        joins: &[joins(&[("may", "no", "break", 0)])],
                        glyphs: &vec![
                            (may.clone(), left),
                            (no.clone(), record("no", right, None, None)),
                        ],
                        allow: &allow.iter().map(|text| (*text).to_owned()).collect(),
                        kern_cells: &[may.clone(), no.clone()],
                        member_values: &moved[..usize::from(by != 0)],
                        extra_records: &[],
                        cosmetic: &[],
                    },
                )
                .expect("the gates run")
            };
        let found = |left: &[&str], right: &[&str], advance: Option<i64>, by: i64| -> Vec<String> {
            gated(left, right, advance, by, &[])
                .errors
                .into_iter()
                .filter(|defect| defect.code == "E-CONTACT")
                .map(|defect| format!("{}: {}", defect.signature, defect.message))
                .collect()
        };
        let touch = |edges: i64, by: i64, rows: &str| {
            format!(
                "contact:may:no:touch:edges{edges}:kern{by:+}: may + no: a kern of {by:+} makes the ink touch at rows {rows}, pixel edges shared: {edges}"
            )
        };
        let past = |px: i64, by: i64, rows: &str| {
            format!(
                "contact:may:no:past:px{px}:kern{by:+}: may + no: a kern of {by:+} carries the right glyph's ink past the left's at rows {rows}, pixels past: {px}"
            )
        };
        let bar = ["#", "#", "#"];
        assert_eq!(found(&bar, &bar, None, -1), [touch(3, -1, "[0, 1, 2]")]);
        assert_eq!(
            found(&bar, &["#", " ", "#"], None, -1),
            [touch(2, -1, "[0, 2]")]
        );
        // The left letter's one pixel is in the middle row: beside the column the right letter's stands in they meet at a corner, and in that column one is on the other.
        for (stacked, rows) in [(["#", " ", " "], "[1, 2]"), ([" ", " ", "#"], "[0, 1]")] {
            let middle = [" ", "#", " "];
            assert!(found(&middle, &stacked, None, -1).is_empty());
            assert_eq!(found(&middle, &stacked, Some(1), -1), [touch(1, -1, rows)]);
        }
        // The lower row shares a pixel, whose edges are the overlap's and not a touch; the upper row touches.
        assert_eq!(
            found(&["#", "#"], &[" #", "##"], Some(1), -1),
            [
                "contact:may:no:overlap:px1:kern-1: may + no: ink overlap at [(0, 0)]".to_owned(),
                touch(1, -1, "[1]"),
            ]
        );
        // The right letter stands under the left's overhang and left of its stem.
        assert_eq!(
            found(&["##", " #"], &[" ", "#"], Some(1), -1),
            [touch(2, -1, "[0, 1]"), past(1, -1, "[0]")]
        );
        assert_eq!(
            found(&bar, &bar, None, -3),
            [touch(3, -3, "[0, 1, 2]"), past(3, -3, "[0, 1, 2]")]
        );
        assert_eq!(found(&bar, &bar, None, -4), [past(6, -4, "[0, 1, 2]")]);
        assert_eq!(
            found(&["##", "# "], &["#", "#"], None, -5),
            [past(5, -5, "[0, 1]")]
        );
        assert!(found(&["#", " "], &[" ", "#"], None, -4).is_empty());
        assert_eq!(found(&bar, &bar, Some(0), 1), [touch(3, 1, "[0, 1, 2]")]);
        // With no kern the right letter's ink is on the left's last column, which the kern then carries it past, or one column past it already.
        assert_eq!(found(&["  #"], &["#"], Some(2), -2), [past(2, -2, "[0]")]);
        assert!(found(&["  #"], &["#"], Some(1), -2).is_empty());
        assert!(found(&bar, &bar, Some(1), 0).is_empty());
        for (by, entry, others) in [
            (
                -1,
                "contact:may:no:touch:edges3:kern-1",
                [
                    "contact:may:no:touch:edges2:kern-1",
                    "contact:may:no:touch:edges3:kern-2",
                ],
            ),
            (
                -4,
                "contact:may:no:past:px6:kern-4",
                [
                    "contact:may:no:past:px5:kern-4",
                    "contact:may:no:past:px6:kern-5",
                ],
            ),
        ] {
            let blessed = gated(&bar, &bar, None, by, &[entry]);
            assert_eq!(contacts(&blessed.blessed), [entry]);
            assert!(contacts(&blessed.errors).is_empty());
            for other in others {
                assert_eq!(
                    contacts(&gated(&bar, &bar, None, by, &[other]).errors),
                    [entry]
                );
            }
        }
    }

    /// Under its set a cosmetic copy stands where its cell does at a kerned break, on either side, so a drawing that reaches further than its cell's is an overlap named by the copy, though the cells' own glyphs are clear; the check blesses by the copy's signature, and an unkerned break and a break of cells with no copy are left to the cells' own check.
    #[test]
    fn a_cosmetic_copy_is_overlaid_at_its_cell_s_kerned_breaks() {
        let index = fixture::index();
        let (may, no) = (
            cell("qsMay", "loop", None, None),
            cell("qsNo", "bare", None, None),
        );
        // The bars stand in a cell three pixels wide, clear of each other at -2; the copies' ink reaches both edges.
        let glyphs = vec![
            (may.clone(), record("may", &["#  "], None, None)),
            (no.clone(), record("no", &["  #"], None, None)),
        ];
        let copies = [
            (&may, &record("may.ss06", &["###"], None, None)),
            (&no, &record("no.ss06", &["###"], None, None)),
        ];
        let gated =
            |allow: &[&str], values: &[((usize, usize), i64)], copies: &[(&Cell, &GlyphRecord)]| {
                run_gates(
                    View::new(&index),
                    &Inputs {
                        tables: &[],
                        joins: &[],
                        glyphs: &glyphs,
                        allow: &allow.iter().map(|text| (*text).to_owned()).collect(),
                        kern_cells: &[may.clone(), no.clone()],
                        member_values: values,
                        extra_records: &[],
                        cosmetic: copies,
                    },
                )
                .expect("the gates run")
            };
        let both = "contact:may.ss06:no.ss06:overlap:px1:kern-2";
        assert_eq!(
            contacts(&gated(&[], &[((0, 1), -2)], &copies).errors),
            [both]
        );
        assert_eq!(
            contacts(&gated(&[], &[((0, 1), -4)], &copies).errors),
            [
                "contact:may.ss06:no:overlap:px1:kern-4",
                "contact:may:no.ss06:overlap:px1:kern-4",
                "contact:may.ss06:no.ss06:overlap:px3:kern-4",
            ]
        );
        assert_eq!(
            contacts(&gated(&[], &[((0, 1), -4)], &copies[1..]).errors),
            ["contact:may:no.ss06:overlap:px1:kern-4"]
        );
        assert_eq!(
            contacts(&gated(&[], &[((0, 1), -3)], &copies).errors),
            [
                "contact:may.ss06:no:touch:edges1:kern-3",
                "contact:may:no.ss06:touch:edges1:kern-3",
                "contact:may.ss06:no.ss06:overlap:px2:kern-3",
            ]
        );
        let blessed = gated(&[both], &[((0, 1), -2)], &copies);
        assert_eq!(contacts(&blessed.blessed), [both]);
        assert!(contacts(&blessed.errors).is_empty());
        for (values, copies) in [(&[][..], &copies[..]), (&[((0, 1), -4)][..], &[][..])] {
            assert!(contacts(&gated(&[], values, copies).errors).is_empty());
        }
    }

    /// An exit whose ink is drawn at another row than its anchor's is held to the ink at that row, where the anchor's own row has none or ends elsewhere.
    #[test]
    fn an_exit_anchor_is_held_to_the_row_its_ink_is_on() {
        let index = fixture::index();
        let mut lifted = record("lifted", &["## ", "###"], None, Some((2, 0)));
        let gated = |record: &GlyphRecord| {
            run_gates(
                View::new(&index),
                &Inputs {
                    tables: &[],
                    joins: &[],
                    glyphs: &vec![(
                        cell("qsMay", "loop", None, Some("baseline")),
                        record.clone(),
                    )],
                    allow: &HashSet::default(),
                    kern_cells: &[],
                    member_values: &[],
                    extra_records: &[],
                    cosmetic: &[],
                },
            )
            .expect("the gates run")
            .errors
            .into_iter()
            .filter(|defect| defect.signature.starts_with("anchor:lifted:exit:"))
            .map(|defect| defect.message)
            .collect::<Vec<_>>()
        };
        assert_eq!(gated(&lifted).len(), 1);
        lifted.exit_ink_y = Some(1);
        assert!(gated(&lifted).is_empty());
        lifted.exit = Some((3, 0));
        let [message] = &gated(&lifted)[..] else {
            panic!("one finding");
        };
        assert!(
            message.ends_with("exit anchor x=3 but rightmost ink + 1 at y=1 is 2"),
            "{message}"
        );
    }

    /// The allow-list's signatures no finding matched are listed sorted and counted in a note, and are neither an error nor a flag; a list whose every signature blesses a finding, and an empty one, add no note.
    #[test]
    fn a_signature_that_matches_no_finding_is_listed_and_never_an_error() {
        let index = fixture::index();
        let glyphs = glyphs();
        let gated = |allow: &[&str]| {
            run_gates(
                View::new(&index),
                &Inputs {
                    tables: &[],
                    joins: &[],
                    glyphs: &glyphs,
                    allow: &allow.iter().map(|text| (*text).to_owned()).collect(),
                    kern_cells: &[],
                    member_values: &[],
                    extra_records: &[],
                    cosmetic: &[],
                },
            )
            .expect("the gates run")
        };
        let found = "anchor:qsMay.flat.en-y0:entry:off+1";
        let bare = gated(&[]);
        let listed = gated(&["contact:z:z:overlap", found, "contact:a:a:overlap"]);
        assert_eq!(
            listed.unmatched_allows,
            ["contact:a:a:overlap", "contact:z:z:overlap"]
        );
        assert_eq!(summary_lines(&listed)[4], listed.unmatched_allows);
        assert_eq!(
            listed.notes[1..],
            ["2 of 3 allow-list signatures match no finding"]
        );
        assert_eq!(listed.errors.len() + 1, bare.errors.len());
        assert_eq!(listed.flags, bare.flags);
        for clean in [bare, gated(&[found])] {
            assert!(clean.unmatched_allows.is_empty());
            assert_eq!(clean.notes.len(), 1);
        }
    }
}
