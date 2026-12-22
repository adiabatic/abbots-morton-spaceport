//! Per-cell bitmap and anchor realization, `geometry.py`: a plan ([`crate::surface::Plan`]) and its cell's adjustments drawn into a glyph record (the kernel's `GlyphRecord`, `model.GlyphRecord`), and the arithmetic the defect gates read records with.
//!
//! **Realization** ([`realize`]) runs in this order:
//!
//! 1. The starting drawing is the plan's bitmap binding, a named sibling of the stance, or the base drawing, every row padded with blanks to the drawing's width.
//! 2. A live side's stub columns are inked (`inks_when: joined`) or blanked (`unjoined`) on the side's anchor row; a column past the drawing's width widens every row first. A stub row outside the drawing is an error.
//! 3. The anchors start at the plan's x on each live side's height, read from the registry (`registry.heights`). `geometry.py` reads its own copy of that table (`geometry.HEIGHT_Y`), which places every height where `glyph_data/script.yaml`'s registry does; a registry that placed one elsewhere would be drawn differently there.
//! 4. The cell's adjustment tokens (`model.parse_adjustment`'s grammar) apply, `locked` and `bind` first and then the rest, each group in token order, so an extension, a contraction or a trim on either side redraws the bound drawing and is not lost to it: `locked` drops the entry anchor; `bind-<bitmap>` swaps in the named sibling (padded) and re-places both anchors by convention, the entry on the leftmost ink of its row and the exit one past the rightmost; `ext-N` on the exit inks N pixels past the row's rightmost ink, widening the drawing, and moves the exit anchor right by N; `ext-N` on the entry inserts N blank columns at the left of every row, inks the N pixels left of the row's ink, and moves the exit anchor and the coverage-only entry anchor right by N; `con-N` blanks the side's N outermost ink pixels on the anchor row and moves that anchor inward by N; `trim-N` blanks them and leaves the anchor, exempting the side from the anchor convention. Binds of two different drawings on one cell, an adjustment on a side with no anchor, a convention anchor or an extension on a row without ink, and removing more ink than the row holds are errors.
//!
//! The record carries the name it is given, the drawing's rows, its `y_offset`, the anchors, the plan's `entry_curs_only`, `exit_ink_y` and `safety_checks`, the plan's `convention_exempt` with the trimmed sides after it (no side twice), and `repr(cell)` as its provenance. An error is the message `geometry.GeometryError` carries, or `model.parse_adjustment`'s for a token outside the grammar. A count is a positive decimal with no sign and no leading zero, as settlement writes one; any other is outside the grammar.

use std::collections::BTreeSet;

use ams_kernel::kern_input::GlyphRecord;

use crate::surface::{Plan, Stub, row_index};
use crate::view::{Cell, View, repr_cell};

/// A drawing as a grid of pixels, top row first, with the glyph-space y of its bottom row.
struct Grid {
    rows: Vec<Vec<char>>,
    y_offset: i64,
}

impl Grid {
    /// The rows padded with blanks to the widest, `geometry._grid`.
    fn of(rows: &[&str], y_offset: i64) -> Self {
        let width = rows
            .iter()
            .map(|row| row.chars().count())
            .max()
            .unwrap_or(0);
        let rows = rows
            .iter()
            .map(|row| {
                let mut cells: Vec<char> = row.chars().collect();
                cells.resize(width, ' ');
                cells
            })
            .collect();
        Self { rows, y_offset }
    }

    fn index(&self, y: i64) -> Option<usize> {
        row_index(self.rows.len(), y, self.y_offset)
    }

    fn width(&self) -> usize {
        self.rows.first().map_or(0, Vec::len)
    }

    fn widen(&mut self, width: usize) {
        for row in &mut self.rows {
            if row.len() < width {
                row.resize(width, ' ');
            }
        }
    }

    /// The ink columns of the row at `y`, empty when it has none or is outside the drawing.
    fn ink(&self, y: i64) -> Vec<usize> {
        self.index(y).map_or_else(Vec::new, |index| {
            self.rows[index]
                .iter()
                .enumerate()
                .filter(|(_, pixel)| **pixel == '#')
                .map(|(column, _)| column)
                .collect()
        })
    }

    fn span(&self, y: i64) -> Option<(usize, usize)> {
        let ink = self.ink(y);
        Some((*ink.first()?, *ink.last()?))
    }

    fn text(&self) -> Vec<String> {
        self.rows.iter().map(|row| row.iter().collect()).collect()
    }
}

fn signed(column: usize) -> i64 {
    i64::try_from(column).expect("a column fits an i64")
}

fn unsigned(value: i64, what: &str) -> Result<usize, String> {
    usize::try_from(value).map_err(|_| format!("{what} {value} is negative"))
}

/// One adjustment token, `model.parse_adjustment`.
#[derive(Debug, PartialEq, Eq)]
pub enum Adjustment<'t> {
    Locked,
    Extend { entry: bool, by: usize },
    Contract { entry: bool, by: usize },
    Trim { entry: bool, by: usize },
    Bind { entry: bool, bitmap: &'t str },
}

/// Reads one adjustment token, as the module docstring says.
pub fn parse_adjustment(token: &str) -> Result<Adjustment<'_>, String> {
    if token == "locked" {
        return Ok(Adjustment::Locked);
    }
    let unrecognized = || format!("unrecognized adjustments token: '{token}'");
    let (side, rest) = token.split_once('-').ok_or_else(unrecognized)?;
    let entry = match side {
        "en" => true,
        "ex" => false,
        _ => return Err(unrecognized()),
    };
    if rest.is_empty() {
        return Err(unrecognized());
    }
    let (op, argument) = rest.split_once('-').unwrap_or((rest, ""));
    let count = || {
        let canonical =
            argument.bytes().all(|byte| byte.is_ascii_digit()) && !argument.starts_with('0');
        match argument.parse::<usize>() {
            Ok(by) if canonical && by > 0 => Ok(by),
            _ => Err(unrecognized()),
        }
    };
    match op {
        "ext" => Ok(Adjustment::Extend {
            entry,
            by: count()?,
        }),
        "con" => Ok(Adjustment::Contract {
            entry,
            by: count()?,
        }),
        "trim" => Ok(Adjustment::Trim {
            entry,
            by: count()?,
        }),
        "bind" => Ok(Adjustment::Bind {
            entry,
            bitmap: argument,
        }),
        _ => Err(unrecognized()),
    }
}

fn apply_stub(grid: &mut Grid, y: i64, stub: Stub<'_>) -> Result<(), String> {
    let Some(index) = grid.index(y) else {
        return Err(format!("stub row y={y} is outside the bitmap"));
    };
    for column in stub.cols {
        let column = unsigned(*column, "a stub column")?;
        if column >= grid.rows[index].len() {
            grid.widen(column + 1);
        }
        grid.rows[index][column] = if stub.joined { '#' } else { ' ' };
    }
    Ok(())
}

fn blank_edge_ink(grid: &mut Grid, y: i64, amount: usize, entry: bool) -> Result<(), String> {
    let cols = grid.ink(y);
    if cols.is_empty() {
        return Err(format!("cannot remove ink at y={y}: no ink at that row"));
    }
    if cols.len() < amount {
        return Err(format!(
            "cannot remove {amount} ink pixels at y={y}: only {} present",
            cols.len()
        ));
    }
    let index = grid.index(y).expect("a row with ink is inside the drawing");
    let victims = if entry {
        &cols[..amount]
    } else {
        &cols[cols.len() - amount..]
    };
    for column in victims {
        grid.rows[index][*column] = ' ';
    }
    Ok(())
}

fn height_y(view: View<'_>, height: &str) -> Result<i64, String> {
    view.height_y(height)
        .ok_or_else(|| format!("unknown height '{height}'"))
}

/// The cell's glyph record under `name`, drawn by `plan` and its adjustments, as the module docstring says.
pub fn realize(
    view: View<'_>,
    cell: &Cell,
    plan: &Plan<'_>,
    name: &str,
) -> Result<GlyphRecord, String> {
    let shown = repr_cell(cell);
    let stance = view
        .rune(&cell.rune)
        .and_then(|rune| view.stance(rune, &cell.stance))
        .ok_or_else(|| format!("cell {shown} names an unknown rune or stance"))?;
    let bitmap = match plan.bitmap {
        Some(bound) => view
            .sibling(stance, bound)
            .ok_or_else(|| format!("cell {shown} binds unknown bitmap '{bound}'"))?,
        None => &stance.bitmap,
    };
    let mut grid = Grid::of(&view.rows(bitmap), bitmap.y_offset);
    if let (Some(stub), Some(entry)) = (plan.entry_stub, &cell.entry) {
        apply_stub(&mut grid, height_y(view, entry)?, stub)?;
    }
    if let (Some(stub), Some(exit)) = (plan.exit_stub, &cell.exit) {
        apply_stub(&mut grid, height_y(view, exit)?, stub)?;
    }
    let mut entry_anchor: Option<(i64, i64)> = None;
    let mut exit_anchor: Option<(i64, i64)> = None;
    if let Some(entry) = &cell.entry {
        let y = height_y(view, entry)?;
        let x = match plan.entry_x {
            Some(x) => x,
            None => {
                let row = stance
                    .surface
                    .entries
                    .iter()
                    .find(|(height, _)| view.text(*height) == entry)
                    .map(|(_, row)| row)
                    .ok_or_else(|| {
                        format!(
                            "cell {shown} enters at {entry} but the stance declares no such row"
                        )
                    })?;
                match (row.joined, row.joined_x) {
                    (Some(joined), Some(joined_x)) if plan.bitmap == Some(view.text(joined)) => {
                        joined_x
                    }
                    _ => row.x,
                }
            }
        };
        entry_anchor = Some((x, y));
    }
    if let Some(exit) = &cell.exit {
        let y = height_y(view, exit)?;
        let x = match plan.exit_x {
            Some(x) => x,
            None => stance
                .surface
                .exits
                .iter()
                .find(|(height, _)| view.text(*height) == exit)
                .map(|(_, row)| row.x)
                .ok_or_else(|| {
                    format!("cell {shown} exits at {exit} but the stance declares no such row")
                })?,
        };
        exit_anchor = Some((x, y));
    }
    let mut entry_curs_only = plan.entry_curs_only;
    let mut convention_exempt: Vec<&str> = plan.convention_exempt.clone();
    let mut adjustments = Vec::with_capacity(cell.adjustments.len());
    for token in &cell.adjustments {
        adjustments.push((token, parse_adjustment(token)?));
    }
    let mut binding: Option<(&str, &str)> = None;
    for (token, adjustment) in &adjustments {
        let Adjustment::Bind { bitmap, .. } = adjustment else {
            continue;
        };
        match binding {
            Some((first, held)) if held != *bitmap => {
                return Err(format!(
                    "adjustments '{first}' and '{token}' on {shown} bind two drawings, and a cell draws one: narrow one of the two records' `when:`, or have both bind one bitmap, since a `cells:` row does not override a policy record's `bind:`"
                ));
            }
            _ => binding = Some((token.as_str(), *bitmap)),
        }
    }
    adjustments.sort_by_key(|(_, adjustment)| {
        !matches!(adjustment, Adjustment::Locked | Adjustment::Bind { .. })
    });
    for (token, adjustment) in adjustments {
        match adjustment {
            Adjustment::Locked => entry_anchor = None,
            Adjustment::Bind { bitmap: bound, .. } => {
                let sibling = view.sibling(stance, bound).ok_or_else(|| {
                    format!("adjustment '{token}' on {shown} names unknown bitmap '{bound}'")
                })?;
                grid = Grid::of(&view.rows(sibling), sibling.y_offset);
                if let Some((_, y)) = entry_anchor {
                    let (left, _) = grid.span(y).ok_or_else(|| {
                        format!(
                            "cannot place a en anchor by convention at y={y}: no ink at that row"
                        )
                    })?;
                    entry_anchor = Some((signed(left), y));
                }
                if let Some((_, y)) = exit_anchor {
                    let (_, right) = grid.span(y).ok_or_else(|| {
                        format!(
                            "cannot place a ex anchor by convention at y={y}: no ink at that row"
                        )
                    })?;
                    exit_anchor = Some((signed(right) + 1, y));
                }
            }
            Adjustment::Extend { entry, by }
            | Adjustment::Contract { entry, by }
            | Adjustment::Trim { entry, by } => {
                let anchor = if entry { entry_anchor } else { exit_anchor };
                let Some((x, y)) = anchor else {
                    return Err(format!(
                        "adjustment '{token}' on {shown} targets a side with no live anchor"
                    ));
                };
                let amount = signed(by);
                match adjustment {
                    Adjustment::Extend { .. } if !entry => {
                        let (_, right) = grid.span(y).ok_or_else(|| {
                            format!("cannot extend an exit at y={y}: no ink at that row")
                        })?;
                        grid.widen(grid.width().max(right + 1 + by));
                        let index = grid.index(y).expect("a row with ink is inside the drawing");
                        grid.rows[index][right + 1..right + 1 + by].fill('#');
                        exit_anchor = Some((x + amount, y));
                    }
                    Adjustment::Extend { .. } => {
                        let (left, _) = grid.span(y).ok_or_else(|| {
                            format!("cannot extend an entry at y={y}: no ink at that row")
                        })?;
                        for row in &mut grid.rows {
                            row.splice(0..0, std::iter::repeat_n(' ', by));
                        }
                        let index = grid.index(y).expect("a row with ink is inside the drawing");
                        grid.rows[index][left..left + by].fill('#');
                        if let Some((exit_x, exit_y)) = exit_anchor {
                            exit_anchor = Some((exit_x + amount, exit_y));
                        }
                        if let Some((curs_x, curs_y)) = entry_curs_only {
                            entry_curs_only = Some((curs_x + amount, curs_y));
                        }
                    }
                    Adjustment::Contract { .. } => {
                        blank_edge_ink(&mut grid, y, by, entry)?;
                        if entry {
                            entry_anchor = Some((x + amount, y));
                        } else {
                            exit_anchor = Some((x - amount, y));
                        }
                    }
                    _ => {
                        blank_edge_ink(&mut grid, y, by, entry)?;
                        convention_exempt.push(if entry { "entry" } else { "exit" });
                    }
                }
            }
        }
    }
    let mut seen = BTreeSet::new();
    convention_exempt.retain(|side| seen.insert(*side));
    Ok(GlyphRecord {
        name: name.to_owned(),
        bitmap: grid.text(),
        y_offset: grid.y_offset,
        entry: entry_anchor,
        exit: exit_anchor,
        entry_curs_only,
        advance_width: None,
        exit_ink_y: plan.exit_ink_y,
        convention_exempt: convention_exempt.into_iter().map(str::to_owned).collect(),
        safety_checks: plan
            .safety_checks
            .iter()
            .map(|height| ("exit".to_owned(), (*height).to_owned()))
            .collect(),
        provenance: shown,
    })
}

/// The (leftmost, rightmost) ink columns of a record's drawing at glyph-space `y`, `geometry.ink_span`, or `None` when that row has no ink or is outside the drawing.
pub fn ink_span(rows: &[String], y_offset: i64, y: i64) -> Option<(i64, i64)> {
    let index = row_index(rows.len(), y, y_offset)?;
    let mut ink = rows[index]
        .chars()
        .enumerate()
        .filter(|(_, pixel)| *pixel == '#')
        .map(|(column, _)| signed(column));
    let first = ink.next()?;
    Some((first, ink.last().unwrap_or(first)))
}

/// The blank pixels between the left record's last ink and the right record's first ink on the junction row at `y`, anchors aligned, `geometry.junction_gap`: 0 when the join closes, negative on an overlap. The left record's ink is read at its `exit_ink_y` when it has one.
pub fn junction_gap(left: &GlyphRecord, right: &GlyphRecord, y: i64) -> Result<i64, String> {
    let (Some(exit), Some(entry)) = (left.exit, right.entry) else {
        return Err(
            "junction_gap needs a live exit on the left and a live entry on the right".to_owned(),
        );
    };
    let left_y = left.exit_ink_y.unwrap_or(y);
    let (Some((_, left_last)), Some((right_first, _))) = (
        ink_span(&left.bitmap, left.y_offset, left_y),
        ink_span(&right.bitmap, right.y_offset, y),
    ) else {
        return Err(format!(
            "junction_gap at y={y}: a side has no ink at the junction row"
        ));
    };
    Ok((exit.0 - 1 - left_last) + (right_first - entry.0))
}

/// Whether a declined side's row at `y` has no connector ink reaching toward the missing neighbor, `geometry.verify_unjoined_safe`: the row is empty, or its outermost ink pixel (rightmost for an exit, leftmost for an entry) has ink directly above or below it.
pub fn verify_unjoined_safe(record: &GlyphRecord, exit: bool, y: i64) -> bool {
    reaching_ink(record, exit, y) == 0
}

/// How many pixels of a declined side's row at `y` reach toward the missing neighbor, `geometry.reaching_ink`: from the outermost ink pixel (rightmost for an exit, leftmost for an entry) inward, the ink pixels before the first that has ink directly above or below it, or before a blank. 0 for an empty row.
pub fn reaching_ink(record: &GlyphRecord, exit: bool, y: i64) -> i64 {
    let ink = ink_cells(record, 0);
    let row = ink.iter().filter(|(_, at)| *at == y).map(|(x, _)| *x);
    let Some(terminal) = (if exit { row.max() } else { row.min() }) else {
        return 0;
    };
    let inward = if exit { -1 } else { 1 };
    let mut reach = 0;
    loop {
        let x = terminal + inward * reach;
        if !ink.contains(&(x, y)) || ink.contains(&(x, y - 1)) || ink.contains(&(x, y + 1)) {
            return reach;
        }
        reach += 1;
    }
}

/// How far a declined side's reaching pixels ([`reaching_ink`]) stand from the rest of the letter, `geometry.reach_apart`: with every pixel they are joined to, side by side or corner to corner, they are one piece of the drawing, and this is the smallest number of blank columns and blank rows, added, between a pixel of that piece and one of the others. 0 when the drawing is all one piece, and when no pixel reaches out.
pub fn reach_apart(record: &GlyphRecord, exit: bool, y: i64) -> i64 {
    let mut rest = ink_cells(record, 0);
    let row = rest.iter().filter(|(_, at)| *at == y).map(|(x, _)| *x);
    let terminal = if exit { row.max() } else { row.min() };
    let (Some(terminal), false) = (terminal, verify_unjoined_safe(record, exit, y)) else {
        return 0;
    };
    let mut piece = vec![(terminal, y)];
    rest.remove(&(terminal, y));
    let mut read = 0;
    while let Some(&(x, y)) = piece.get(read) {
        read += 1;
        for beside in (-1..=1).flat_map(|dx| (-1..=1).map(move |dy| (x + dx, y + dy))) {
            if rest.remove(&beside) {
                piece.push(beside);
            }
        }
    }
    let blank = |a: i64, b: i64| ((a - b).abs() - 1).max(0);
    piece
        .iter()
        .flat_map(|(x, y)| rest.iter().map(move |(u, v)| blank(*x, *u) + blank(*y, *v)))
        .min()
        .unwrap_or(0)
}

/// The smallest number of blank pixels between the left record's last ink and the right record's first ink on any one row, anchors aligned, `geometry.nearest_gap`: negative where the right's first ink is on or left of the left's last. With no row inked on both sides it is the blank columns between the two drawings' ink. `None` without a live exit on the left and a live entry on the right, or when a drawing has no ink.
pub fn nearest_gap(left: &GlyphRecord, right: &GlyphRecord) -> Option<i64> {
    let left_ink = ink_cells(left, 0);
    let right_ink = ink_cells(right, left.exit?.0 - right.entry?.0);
    let last = |row: Option<i64>| {
        let on = left_ink
            .iter()
            .filter(|(_, y)| row.is_none_or(|row| *y == row));
        on.map(|(x, _)| *x).max()
    };
    let first = |row: Option<i64>| {
        let on = right_ink
            .iter()
            .filter(|(_, y)| row.is_none_or(|row| *y == row));
        on.map(|(x, _)| *x).min()
    };
    let gap = |row: Option<i64>| Some(first(row)? - last(row)? - 1);
    left_ink
        .iter()
        .filter_map(|(_, y)| gap(Some(*y)))
        .min()
        .or_else(|| gap(None))
}

/// Every ink pixel `(x, y)` of a record's drawing in glyph space, shifted right by `x_origin`, `geometry.ink_cells`.
pub fn ink_cells(record: &GlyphRecord, x_origin: i64) -> BTreeSet<(i64, i64)> {
    let mut cells = BTreeSet::new();
    let height = signed(record.bitmap.len());
    for (row_index, row) in record.bitmap.iter().enumerate() {
        let y = record.y_offset + (height - 1 - signed(row_index));
        for (column, pixel) in row.chars().enumerate() {
            if pixel == '#' {
                cells.insert((signed(column) + x_origin, y));
            }
        }
    }
    cells
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(rows: &[&str], y_offset: i64) -> GlyphRecord {
        GlyphRecord {
            name: "glyph".to_owned(),
            bitmap: rows.iter().map(|row| (*row).to_owned()).collect(),
            y_offset,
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

    fn realized(
        entry: Option<&str>,
        exit: Option<&str>,
        adjustments: &[&str],
    ) -> Result<GlyphRecord, String> {
        realized_in("loop", entry, exit, adjustments)
    }

    fn realized_in(
        stance: &str,
        entry: Option<&str>,
        exit: Option<&str>,
        adjustments: &[&str],
    ) -> Result<GlyphRecord, String> {
        let index = crate::fixture::index();
        let view = View::new(&index);
        let mut cell = crate::view::cell("qsMay", stance, entry, exit);
        cell.adjustments = adjustments
            .iter()
            .map(|token| (*token).to_owned())
            .collect();
        let plan = crate::surface::resolve_cell(view, &cell)?;
        realize(view, &cell, &plan, "glyph")
    }

    /// A record's rows, entry anchor and exit anchor.
    type Drawn<'r> = (Vec<&'r str>, Option<(i64, i64)>, Option<(i64, i64)>);

    fn drawn(record: &GlyphRecord) -> Drawn<'_> {
        (
            record.bitmap.iter().map(String::as_str).collect(),
            record.entry,
            record.exit,
        )
    }

    /// The box ·May draws, `###` over four rows of `# #` over `###`, with `middle` in place of the four.
    fn boxed(top: &'static str, middle: &'static str, bottom: &'static str) -> Vec<&'static str> {
        vec![top, middle, middle, middle, middle, bottom]
    }

    /// Each adjustment draws and places as the module docstring says, over ·May's box.
    #[test]
    fn adjustments_redraw_and_move_the_anchors() {
        let base = realized(None, None, &[]).expect("drawn");
        assert_eq!(drawn(&base), (boxed("###", "# #", "###"), None, None));
        assert_eq!(
            base.safety_checks,
            [("exit".to_owned(), "baseline".to_owned())]
        );
        assert_eq!(
            base.provenance,
            "CellId(rune='qsMay', stance='loop', entry=None, exit=None, adjustments=())"
        );
        let open = realized(Some("x-height"), None, &[]).expect("drawn");
        assert_eq!(
            drawn(&open),
            (boxed(" ##", "# #", "###"), Some((1, 5)), None)
        );
        let (b, x) = (Some("baseline"), Some("x-height"));
        assert_eq!(
            drawn(&realized(b, x, &["ex-ext-2"]).expect("drawn")),
            (boxed("#####", "# #  ", "###  "), Some((0, 0)), Some((5, 5)))
        );
        assert_eq!(
            drawn(&realized(b, x, &["en-ext-1"]).expect("drawn")),
            (boxed(" ###", " # #", "####"), Some((0, 0)), Some((4, 5)))
        );
        assert_eq!(
            drawn(&realized(b, x, &["ex-con-1"]).expect("drawn")),
            (boxed("## ", "# #", "###"), Some((0, 0)), Some((2, 5)))
        );
        let trimmed = realized(b, x, &["en-trim-1"]).expect("drawn");
        assert_eq!(
            drawn(&trimmed),
            (boxed("###", "# #", " ##"), Some((0, 0)), Some((3, 5)))
        );
        assert_eq!(trimmed.convention_exempt, ["entry"]);
        assert_eq!(
            drawn(&realized(b, x, &["ex-bind-cut"]).expect("drawn")),
            (boxed("## ", "# #", "###"), Some((0, 0)), Some((2, 5)))
        );
        assert_eq!(
            drawn(&realized(x, None, &["en-bind-cut"]).expect("drawn")),
            (boxed("## ", "# #", "###"), Some((0, 5)), None)
        );
        let bound_and_extended = (boxed(" ## ", " # #", "####"), Some((0, 0)), Some((3, 5)));
        for tokens in [["en-ext-1", "ex-bind-cut"], ["ex-bind-cut", "en-ext-1"]] {
            assert_eq!(
                drawn(&realized(b, x, &tokens).expect("drawn")),
                bound_and_extended,
                "{tokens:?}"
            );
        }
        let bound_and_trimmed = realized(b, x, &["en-trim-1", "ex-bind-cut"]).expect("drawn");
        assert_eq!(
            drawn(&bound_and_trimmed),
            (boxed("## ", "# #", " ##"), Some((0, 0)), Some((2, 5)))
        );
        assert_eq!(
            drawn(&realized(b, x, &["en-bind-cut", "ex-bind-cut"]).expect("drawn")),
            drawn(&realized(b, x, &["ex-bind-cut"]).expect("drawn"))
        );
        assert_eq!(
            realized(b, x, &["en-bind-open", "ex-bind-cut"]),
            Err("adjustments 'en-bind-open' and 'ex-bind-cut' on CellId(rune='qsMay', stance='loop', entry='baseline', exit='x-height', adjustments=('en-bind-open', 'ex-bind-cut')) bind two drawings, and a cell draws one: narrow one of the two records' `when:`, or have both bind one bitmap, since a `cells:` row does not override a policy record's `bind:`".to_owned())
        );
        assert_eq!(
            drawn(&realized(b, None, &["locked"]).expect("drawn")).1,
            None
        );
        assert_eq!(
            drawn(&realized_in("flat", b, b, &[]).expect("drawn")),
            (
                vec!["##  ", "    ", "    ", "    ", "    ", "####"],
                Some((0, 0)),
                Some((4, 0))
            )
        );
        assert_eq!(
            drawn(&realized_in("flat", x, x, &[]).expect("drawn")),
            (
                vec!["## ", "   ", "   ", "   ", "   ", "###"],
                Some((0, 5)),
                Some((2, 5))
            )
        );
        assert_eq!(
            realized(None, None, &["ex-con-1"]),
            Err("adjustment 'ex-con-1' on CellId(rune='qsMay', stance='loop', entry=None, exit=None, adjustments=('ex-con-1',)) targets a side with no live anchor".to_owned())
        );
        assert_eq!(
            realized(b, x, &["ex-con-4"]),
            Err("cannot remove 4 ink pixels at y=5: only 3 present".to_owned())
        );
    }

    #[test]
    fn adjustment_tokens_read_as_the_grammar_says() {
        assert_eq!(parse_adjustment("locked"), Ok(Adjustment::Locked));
        assert_eq!(
            parse_adjustment("en-ext-2"),
            Ok(Adjustment::Extend { entry: true, by: 2 })
        );
        assert_eq!(
            parse_adjustment("ex-con-1"),
            Ok(Adjustment::Contract {
                entry: false,
                by: 1
            })
        );
        assert_eq!(
            parse_adjustment("ex-trim-3"),
            Ok(Adjustment::Trim {
                entry: false,
                by: 3
            })
        );
        assert_eq!(
            parse_adjustment("ex-bind-pulled-back-stubless"),
            Ok(Adjustment::Bind {
                entry: false,
                bitmap: "pulled-back-stubless"
            })
        );
        for bad in [
            "ss10",
            "up-ext-1",
            "en-",
            "en-ext-+1",
            "en-ext-",
            "en-ext-x",
            "en-pad-1",
            "en-ext-0",
            "ex-con-01",
        ] {
            assert_eq!(
                parse_adjustment(bad),
                Err(format!("unrecognized adjustments token: '{bad}'")),
                "{bad}"
            );
        }
    }

    #[test]
    fn spans_and_gaps_read_the_rows_from_the_bottom() {
        let left = GlyphRecord {
            exit: Some((3, 0)),
            ..record(&["#  ", "###"], 0)
        };
        let right = GlyphRecord {
            entry: Some((0, 0)),
            ..record(&["# ", "##"], 0)
        };
        assert_eq!(ink_span(&left.bitmap, 0, 0), Some((0, 2)));
        assert_eq!(ink_span(&left.bitmap, 0, 1), Some((0, 0)));
        assert_eq!(ink_span(&left.bitmap, 0, 2), None);
        assert_eq!(junction_gap(&left, &right, 0), Ok(0));
        assert_eq!(junction_gap(&left, &right, 1), Ok(2));
        assert!(junction_gap(&right, &left, 0).is_err());
        assert_eq!(
            ink_cells(&right, 5).into_iter().collect::<Vec<_>>(),
            [(5, 0), (5, 1), (6, 0)]
        );
    }

    #[test]
    fn a_declined_exit_is_safe_when_its_last_ink_turns_a_corner() {
        let hooked = record(&["  #", "###"], 0);
        assert!(verify_unjoined_safe(&hooked, true, 0));
        let reaching = record(&["#  ", "###"], 0);
        assert!(!verify_unjoined_safe(&reaching, true, 0));
        assert!(verify_unjoined_safe(&reaching, false, 0));
        assert!(verify_unjoined_safe(&reaching, true, 5));
        for (rows, exit, entry) in [
            (["  #", "###"], 0, 2),
            (["#  ", "###"], 2, 0),
            (["   ", "# #"], 1, 1),
            (["   ", "###"], 3, 3),
            (["###", "   "], 0, 0),
        ] {
            let drawn = record(&rows, 0);
            assert_eq!(
                (
                    reaching_ink(&drawn, true, 0),
                    reaching_ink(&drawn, false, 0)
                ),
                (exit, entry),
                "{rows:?}"
            );
        }
        for (rows, exit, entry) in [
            (["#    ", " #   "], 0, 0),
            (["#    ", "  #  "], 1, 1),
            (["#    ", "  ## "], 1, 1),
            (["#    ", "    #"], 3, 3),
            (["#   #", " #   "], 2, 2),
            (["     ", "#  ##"], 2, 2),
            (["#    ", "#    "], 0, 0),
            (["     ", " ##  "], 0, 0),
        ] {
            let drawn = record(&rows, 0);
            assert_eq!(
                (reach_apart(&drawn, true, 0), reach_apart(&drawn, false, 0)),
                (exit, entry),
                "{rows:?}"
            );
        }
        let raised = record(&["#  ", "   ", "   ", " # "], 0);
        assert_eq!(reach_apart(&raised, true, 0), 2);
    }

    #[test]
    fn the_nearest_gap_is_the_smallest_of_any_row_both_sides_ink() {
        let gap = |left: &[&str], right: &[&str]| {
            let mut left = record(left, 0);
            left.exit = Some((3, 0));
            let mut right = record(right, 0);
            right.entry = Some((1, 0));
            nearest_gap(&left, &right)
        };
        assert_eq!(gap(&["#  ", "## ", "   "], &["#", "#", " "]), Some(0));
        assert_eq!(gap(&["#  ", "   "], &["  #", "#  "]), Some(3));
        assert_eq!(gap(&["###", "#  "], &["#", " "]), Some(-1));
        assert_eq!(gap(&["#  ", "   "], &["   ", "  #"]), Some(3));
        assert_eq!(gap(&["   "], &["#"]), None);
        assert_eq!(gap(&["#"], &[" "]), None);
        assert_eq!(nearest_gap(&record(&["#"], 0), &record(&["#"], 0)), None);
    }
}
