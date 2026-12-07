//! Cell enumeration and binding resolution, `surface.py`: which cells a stance offers, and the plan a cell is drawn by.
//!
//! **Rows.** A stance's rows on each side are its declared rows, then, in its unlocks' order, a row for each height an unlock of an active feature names that the stance does not declare ([`effective_rows`]). Such a row's anchor x is placed by convention on the base drawing's ink at the height's y: the leftmost ink column for an entry, one past the rightmost for an exit; a base drawing with no ink there is an error. With every registered feature active, as binding resolution reads them, every unlock of a registered feature adds its rows.
//!
//! **Cells.** A stance offers each entry height of a selectable row and no entry, against each exit height and no exit ([`enumerate_cells`]), less a missing side its surface's `require` names. A two-sided cell is kept when an unlock of an active feature grants the pairing; otherwise a `pairings.only` list must name it and `pairings.never` must not.
//!
//! **The plan** ([`resolve_cell`]) is resolved against the rows with every registered feature active. The cell's entry and exit must be rows of its stance. Its drawing is the bitmap of the first explicit `cells:` row whose entry and exit states match (`none` for a missing side, `<height>-unjoined` for a missing side the stance declares, a height for that height); without one it is the entry row's `joined:` binding, or, when the cell exits live or carries an `ex-bind-` adjustment, an `unjoined:` binding of an exit row at another height; two different such bindings are an error, and none leaves the base drawing. The entry anchor's x is the explicit row's `entry_x`, else the entry row's `joined_x` when its `joined:` binding is the drawing, else the row's x; the exit's is the explicit row's `exit_x`, else the row's x. Stubs come from the rows when no explicit row applies. `entry_curs_only` is the first non-selectable entry row's anchor, `exit_ink_y` the exit row's `ink_y`, `convention_exempt` the sides whose row sets `x_off_convention`, and `safety_checks` every exit row at another height whose `unjoined` is unset or `safe`. Last, the cell must exist under some feature configuration: a cell no configuration enumerates (`surface.unlocks_for_cell`) is an error.
//!
//! An error is the message `spec_load.SpecError` carries, `<file>[ at <path>]: <message>`, with the rune as the file where `surface.py` names it so.

use ams_kernel::model::{Rune, Stance, SurfaceRow};

use crate::view::{Cell, View, repr_cell};

/// Same-row ink at a side's anchor row: its columns, and whether they are inked when the side joins (`inks_when: joined`) rather than when it does not.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Stub<'s> {
    pub cols: &'s [i64],
    pub joined: bool,
}

/// One entry or exit row, declared or added by an unlock.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row<'s> {
    pub height: &'s str,
    pub x: i64,
    pub joined: Option<&'s str>,
    pub joined_x: Option<i64>,
    pub unjoined: Option<&'s str>,
    pub stub: Option<Stub<'s>>,
    pub selectable: bool,
    pub ink_y: Option<i64>,
    pub x_off_convention: bool,
}

/// A stance's rows on its two sides, in order.
#[derive(Clone, Debug, Default)]
pub struct Rows<'s> {
    pub entries: Vec<Row<'s>>,
    pub exits: Vec<Row<'s>>,
}

impl<'s> Rows<'s> {
    pub fn entry(&self, height: &str) -> Option<&Row<'s>> {
        self.entries.iter().find(|row| row.height == height)
    }

    pub fn exit(&self, height: &str) -> Option<&Row<'s>> {
        self.exits.iter().find(|row| row.height == height)
    }
}

/// The plan a cell is drawn by, `model.CellPlan` less its cell and unlock: the named drawing (`None` for the base drawing), the anchor x values, the stubs, and the fields the glyph record carries over.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Plan<'s> {
    pub bitmap: Option<&'s str>,
    pub entry_x: Option<i64>,
    pub exit_x: Option<i64>,
    pub entry_stub: Option<Stub<'s>>,
    pub exit_stub: Option<Stub<'s>>,
    pub entry_curs_only: Option<(i64, i64)>,
    pub exit_ink_y: Option<i64>,
    pub convention_exempt: Vec<&'static str>,
    /// The exit heights whose `unjoined: safe` claim (or none) the dangle gate verifies.
    pub safety_checks: Vec<&'s str>,
}

/// `spec_load.SpecError`'s text for an error at `file` and `path`.
fn spec_error(file: &str, path: &str, message: &str) -> String {
    if path.is_empty() {
        format!("{file}: {message}")
    } else {
        format!("{file} at {path}: {message}")
    }
}

fn declared<'s>(view: View<'s>, row: &'s SurfaceRow) -> Row<'s> {
    Row {
        height: view.text(row.height),
        x: row.x,
        joined: row.joined.map(|name| view.text(name)),
        joined_x: row.joined_x,
        unjoined: row.unjoined.map(|name| view.text(name)),
        stub: row.stub.as_ref().map(|stub| Stub {
            cols: &stub.cols,
            joined: view.text(stub.inks_when) == "joined",
        }),
        selectable: row.selectable,
        ink_y: row.ink_y,
        x_off_convention: row.x_off_convention,
    }
}

/// The ink columns of the base drawing's row at glyph-space `y`, none when `y` is outside it.
fn base_ink(view: View<'_>, stance: &Stance, y: i64) -> Vec<i64> {
    let rows = view.rows(&stance.bitmap);
    let Some(index) = row_index(rows.len(), y, stance.bitmap.y_offset) else {
        return Vec::new();
    };
    rows[index]
        .chars()
        .enumerate()
        .filter(|(_, pixel)| *pixel == '#')
        .map(|(column, _)| i64::try_from(column).expect("a column fits an i64"))
        .collect()
}

/// The index of the row at glyph-space `y` in a drawing of `height` rows whose bottom row sits at `y_offset`, `Bitmap.row_for_y`'s.
pub fn row_index(height: usize, y: i64, y_offset: i64) -> Option<usize> {
    let rows = i64::try_from(height).ok()?;
    let index = rows - 1 - (y - y_offset);
    if (0..rows).contains(&index) {
        usize::try_from(index).ok()
    } else {
        None
    }
}

/// The stance's rows with every unlock of a feature in `features` adding the rows it names, as the module docstring says.
pub fn effective_rows<'s>(
    view: View<'s>,
    stance: &'s Stance,
    features: &[&str],
) -> Result<Rows<'s>, String> {
    let mut rows = Rows {
        entries: stance
            .surface
            .entries
            .iter()
            .map(|(_, row)| declared(view, row))
            .collect(),
        exits: stance
            .surface
            .exits
            .iter()
            .map(|(_, row)| declared(view, row))
            .collect(),
    };
    for unlock in &stance.surface.unlocks {
        if !features.contains(&view.text(unlock.feature)) {
            continue;
        }
        for (side, height) in [("entry", unlock.entry), ("exit", unlock.exit)] {
            let Some(height) = height.map(|height| view.text(height)) else {
                continue;
            };
            let list = if side == "entry" {
                &mut rows.entries
            } else {
                &mut rows.exits
            };
            if list.iter().any(|row| row.height == height) {
                continue;
            }
            let (file, path) = unlock
                .provenance
                .as_ref()
                .map_or(("<unknown>", ""), |provenance| {
                    (view.text(provenance.file), view.text(provenance.path))
                });
            let y = view.height_y(height).ok_or_else(|| {
                spec_error(file, path, &format!("no height {height:?} in the registry"))
            })?;
            let ink = base_ink(view, stance, y);
            let (Some(first), Some(last)) = (ink.first(), ink.last()) else {
                return Err(spec_error(
                    file,
                    path,
                    &format!(
                        "unlock adds a {side} at '{height}' but the base bitmap has no ink at y={y}, so no anchor x can be derived by convention"
                    ),
                ));
            };
            list.push(Row {
                height,
                x: if side == "entry" { *first } else { last + 1 },
                joined: None,
                joined_x: None,
                unjoined: None,
                stub: None,
                selectable: true,
                ink_y: None,
                x_off_convention: false,
            });
        }
    }
    Ok(rows)
}

/// One cell a stance offers: its stance, entry and exit.
pub type Offered<'s> = (&'s str, Option<&'s str>, Option<&'s str>);

/// Every cell `rune` offers with `features` active, as the module docstring says, in `surface.enumerate_cells`' order.
pub fn enumerate_cells<'s>(
    view: View<'s>,
    rune: &'s Rune,
    features: &[&str],
) -> Result<Vec<Offered<'s>>, String> {
    let mut out = Vec::new();
    for (stance_name, stance) in rune.stances.iter() {
        let stance_name = view.text(*stance_name);
        let rows = effective_rows(view, stance, features)?;
        let granted: Vec<(&str, &str)> = stance
            .surface
            .unlocks
            .iter()
            .filter(|unlock| features.contains(&view.text(unlock.feature)))
            .filter_map(|unlock| unlock.pairing.as_ref())
            .map(|pairing| (view.text(pairing.entry), view.text(pairing.exit)))
            .collect();
        let require: Vec<&str> = stance
            .surface
            .require
            .iter()
            .map(|side| view.text(*side))
            .collect();
        let pairings = &stance.surface.pairings;
        let entries = rows
            .entries
            .iter()
            .filter(|row| row.selectable)
            .map(|row| Some(row.height))
            .chain([None]);
        for entry in entries {
            if entry.is_none() && require.contains(&"entry") {
                continue;
            }
            for exit in rows.exits.iter().map(|row| Some(row.height)).chain([None]) {
                if exit.is_none() && require.contains(&"exit") {
                    continue;
                }
                if let (Some(entry), Some(exit)) = (entry, exit)
                    && !granted.contains(&(entry, exit))
                {
                    let named = |pairing: &ams_kernel::model::Pairing| {
                        view.text(pairing.entry) == entry && view.text(pairing.exit) == exit
                    };
                    if pairings
                        .only
                        .as_ref()
                        .is_some_and(|only| !only.iter().any(named))
                    {
                        continue;
                    }
                    if pairings.never.iter().any(named) {
                        continue;
                    }
                }
                out.push((stance_name, entry, exit));
            }
        }
    }
    Ok(out)
}

/// Whether a `cells:` state token matches a side: `none` a missing side, `<height>-unjoined` a missing side whose height the stance declares, and a height that height.
fn matches_state(token: &str, side: Option<&str>, rows: &[Row<'_>]) -> bool {
    if token == "none" {
        return side.is_none();
    }
    if let Some(height) = token.strip_suffix("-unjoined") {
        return side.is_none() && rows.iter().any(|row| row.height == height);
    }
    side == Some(token)
}

/// The cell's plan, as the module docstring says.
pub fn resolve_cell<'s>(view: View<'s>, cell: &Cell) -> Result<Plan<'s>, String> {
    let rune = view
        .rune(&cell.rune)
        .ok_or_else(|| format!("{} names a rune the spec does not model", repr_cell(cell)))?;
    let Some(stance) = view.stance(rune, &cell.stance) else {
        return Err(spec_error(
            &cell.rune,
            "",
            &format!("unknown stance '{}' on {}", cell.stance, cell.rune),
        ));
    };
    let features = view.features();
    let rows = effective_rows(view, stance, &features)?;
    if let Some(entry) = &cell.entry
        && rows.entry(entry).is_none()
    {
        return Err(spec_error(
            &cell.rune,
            "",
            &format!(
                "{} names entry '{entry}', which '{}' never offers",
                repr_cell(cell),
                cell.stance
            ),
        ));
    }
    if let Some(exit) = &cell.exit
        && rows.exit(exit).is_none()
    {
        return Err(spec_error(
            &cell.rune,
            "",
            &format!(
                "{} names exit '{exit}', which '{}' never offers",
                repr_cell(cell),
                cell.stance
            ),
        ));
    }
    let explicit = stance.surface.cells.iter().find(|binding| {
        matches_state(
            view.text(binding.entry),
            cell.entry.as_deref(),
            &rows.entries,
        ) && matches_state(view.text(binding.exit), cell.exit.as_deref(), &rows.exits)
    });
    let entry_row = cell.entry.as_deref().and_then(|entry| rows.entry(entry));
    let exit_row = cell.exit.as_deref().and_then(|exit| rows.exit(exit));
    let unjoined_exit = cell.exit.is_some()
        || cell
            .adjustments
            .iter()
            .any(|token| token.starts_with("ex-bind-"));
    let bitmap = match explicit {
        Some(binding) => Some(view.text(binding.bitmap)),
        None => {
            let mut candidates: Vec<(&'s str, String)> = Vec::new();
            let mut offer = |name: &'s str, source: String| match candidates
                .iter_mut()
                .find(|(held, _)| *held == name)
            {
                Some(slot) => slot.1 = source,
                None => candidates.push((name, source)),
            };
            if let Some(row) = entry_row
                && let Some(joined) = row.joined
            {
                offer(
                    joined,
                    format!(
                        "entry {} joined: binding",
                        cell.entry.as_deref().unwrap_or("")
                    ),
                );
            }
            if unjoined_exit {
                for row in &rows.exits {
                    if Some(row.height) != cell.exit.as_deref()
                        && let Some(unjoined) = row.unjoined.filter(|name| *name != "safe")
                    {
                        offer(unjoined, format!("exit {} unjoined: binding", row.height));
                    }
                }
            }
            if candidates.len() > 1 {
                let mut sorted = candidates.clone();
                sorted.sort();
                let described: Vec<String> = sorted
                    .iter()
                    .map(|(name, source)| format!("'{name}' from the {source}"))
                    .collect();
                return Err(spec_error(
                    &cell.rune,
                    &format!("stances.{}.surface.cells", cell.stance),
                    &format!(
                        "cell {} has disagreeing side bindings ({}) and no explicit cells: row; name the composition explicitly",
                        repr_cell(cell),
                        described.join("; ")
                    ),
                ));
            }
            candidates.first().map(|(name, _)| *name)
        }
    };
    let joined_active = entry_row.is_some_and(|row| {
        row.joined.is_some_and(|joined| {
            explicit.is_none_or(|binding| view.text(binding.bitmap) == joined)
        })
    });
    let entry_x = entry_row.map(|row| match explicit.and_then(|binding| binding.entry_x) {
        Some(x) => x,
        None if joined_active && row.joined_x.is_some() => {
            row.joined_x.expect("checked just above")
        }
        None => row.x,
    });
    let exit_x = exit_row.map(|row| explicit.and_then(|binding| binding.exit_x).unwrap_or(row.x));
    let safety_checks: Vec<&'s str> = rows
        .exits
        .iter()
        .filter(|row| {
            Some(row.height) != cell.exit.as_deref()
                && row.unjoined.is_none_or(|name| name == "safe")
        })
        .map(|row| row.height)
        .collect();
    let mut entry_curs_only = None;
    if let Some(row) = rows.entries.iter().find(|row| !row.selectable) {
        let y = view
            .height_y(row.height)
            .ok_or_else(|| format!("no height {:?} in the registry", row.height))?;
        entry_curs_only = Some((row.x, y));
    }
    let convention_exempt: Vec<&'static str> = [("entry", entry_row), ("exit", exit_row)]
        .into_iter()
        .filter(|(_, row)| row.is_some_and(|row| row.x_off_convention))
        .map(|(side, _)| side)
        .collect();
    let plan = Plan {
        bitmap,
        entry_x,
        exit_x,
        entry_stub: if explicit.is_none() {
            entry_row.and_then(|row| row.stub)
        } else {
            None
        },
        exit_stub: if explicit.is_none() {
            exit_row.and_then(|row| row.stub)
        } else {
            None
        },
        entry_curs_only,
        exit_ink_y: exit_row.and_then(|row| row.ink_y),
        convention_exempt,
        safety_checks,
    };
    check_offered(view, rune, cell, &features)?;
    Ok(plan)
}

/// Fails unless some feature configuration enumerates the cell, `surface.unlocks_for_cell`: with no feature active, or else with every registered feature active.
fn check_offered(view: View<'_>, rune: &Rune, cell: &Cell, every: &[&str]) -> Result<(), String> {
    let bare = |offered: &Offered<'_>| {
        offered.0 == cell.stance
            && offered.1 == cell.entry.as_deref()
            && offered.2 == cell.exit.as_deref()
    };
    if enumerate_cells(view, rune, &[])?.iter().any(bare)
        || enumerate_cells(view, rune, every)?.iter().any(bare)
    {
        return Ok(());
    }
    let mut stripped = cell.clone();
    stripped.adjustments.clear();
    Err(spec_error(
        &cell.rune,
        "",
        &format!(
            "cell {} exists under no feature configuration; it cannot be resolved",
            repr_cell(&stripped)
        ),
    ))
}

/// Which drawing a variation sequence draws its cell by: the cell as [`resolve_cell`] binds it, or the stance's base drawing where it cannot (`surface.variation_plan`).
pub const UNJOINED_CELL: &str = "unjoined cell";
pub const BASE_DRAWING: &str = "base drawing";

/// The plan a variation sequence draws `cell` by and which drawing that is, `surface.variation_plan`.
pub fn variation_plan<'s>(view: View<'s>, cell: &Cell) -> (Plan<'s>, &'static str) {
    match resolve_cell(view, cell) {
        Ok(plan) => (plan, UNJOINED_CELL),
        Err(_) => (Plan::default(), BASE_DRAWING),
    }
}

/// The exit height whose connector ink the stance's base drawing carries: the one declared exit row with an `unjoined:` binding to another drawing, or none when no row or more than one has one.
fn base_live_exit<'s>(view: View<'s>, stance: &'s Stance) -> Option<&'s str> {
    let live: Vec<&'s str> = stance
        .surface
        .exits
        .iter()
        .filter(|(_, row)| row.unjoined.is_some_and(|name| view.text(name) != "safe"))
        .map(|(height, _)| view.text(*height))
        .collect();
    match live.as_slice() {
        [one] => Some(one),
        _ => None,
    }
}

/// The cell the raw cmap glyph of `rune` draws, `geometry.isolated_cell`: the default stance with no entry, and with the exit whose ink the base drawing carries.
pub fn isolated_cell(view: View<'_>, rune: &str) -> Result<Cell, String> {
    let found = view
        .rune(rune)
        .ok_or_else(|| format!("{rune} is not a rune the spec models"))?;
    let default = view
        .default_stance(found)
        .ok_or_else(|| format!("{rune} has no stance"))?;
    let stance = view
        .stance(found, default)
        .ok_or_else(|| format!("{rune}'s default stance {default} is not one of its stances"))?;
    let exit = base_live_exit(view, stance);
    Ok(crate::view::cell(rune, default, None, exit))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixture;
    use crate::view::cell;

    fn with(mut cell: Cell, adjustments: &[&str]) -> Cell {
        cell.adjustments = adjustments
            .iter()
            .map(|token| (*token).to_owned())
            .collect();
        cell
    }

    /// Without a feature, ·May's loop offers every pair but the two its pairings refuse; `ss04` grants the x-height pair back, after its entry's other cells are listed.
    #[test]
    fn a_stance_offers_its_rows_less_the_pairs_it_refuses() {
        let index = fixture::index();
        let view = View::new(&index);
        let may = view.rune("qsMay").expect("modeled");
        let looped = |features: &[&str]| -> Vec<(Option<&str>, Option<&str>)> {
            enumerate_cells(view, may, features)
                .expect("enumerates")
                .into_iter()
                .filter(|(stance, _, _)| *stance == "loop")
                .map(|(_, entry, exit)| (entry, exit))
                .collect()
        };
        let (b, x) = (Some("baseline"), Some("x-height"));
        assert_eq!(
            looped(&[]),
            [
                (b, x),
                (b, None),
                (x, b),
                (x, None),
                (None, x),
                (None, b),
                (None, None)
            ]
        );
        assert_eq!(
            looped(&["ss04"]),
            [
                (b, x),
                (b, None),
                (x, x),
                (x, b),
                (x, None),
                (None, x),
                (None, b),
                (None, None)
            ]
        );
    }

    /// The plan binds the joined entry's drawing and anchor, a declined exit's drawing, and nothing for the boundary cell; it lists the safety checks of the exits the cell does not take.
    #[test]
    fn a_plan_binds_what_its_sides_name() {
        let index = fixture::index();
        let view = View::new(&index);
        let bare = resolve_cell(view, &cell("qsMay", "loop", None, None)).expect("resolves");
        assert_eq!(bare.bitmap, None);
        assert_eq!(bare.safety_checks, ["baseline"]);
        let entered =
            resolve_cell(view, &cell("qsMay", "loop", Some("x-height"), None)).expect("resolves");
        assert_eq!((entered.bitmap, entered.entry_x), (Some("open"), Some(1)));
        let declined = resolve_cell(
            view,
            &with(cell("qsMay", "loop", None, None), &["ex-bind-cut"]),
        )
        .expect("resolves");
        assert_eq!(declined.bitmap, Some("cut"));
        let exiting = resolve_cell(
            view,
            &cell("qsMay", "loop", Some("baseline"), Some("x-height")),
        )
        .expect("resolves");
        assert_eq!(
            (exiting.bitmap, exiting.entry_x, exiting.exit_x),
            (None, Some(0), Some(3))
        );
        assert_eq!(exiting.safety_checks, ["baseline"]);
        let flat = resolve_cell(
            view,
            &cell("qsMay", "flat", Some("baseline"), Some("baseline")),
        )
        .expect("resolves");
        assert_eq!(
            flat.exit_stub.map(|stub| (stub.cols.to_vec(), stub.joined)),
            Some((vec![3], true))
        );
    }

    /// Each refusal is `spec_load.SpecError`'s text.
    #[test]
    fn a_cell_no_plan_draws_is_refused_with_spec_load_s_text() {
        let index = fixture::index();
        let view = View::new(&index);
        let refusal = |cell: Cell| resolve_cell(view, &cell).expect_err("refused");
        assert_eq!(
            refusal(cell("qsMay", "loop", Some("x-height"), Some("baseline"))),
            "qsMay at stances.loop.surface.cells: cell CellId(rune='qsMay', stance='loop', entry='x-height', exit='baseline', adjustments=()) has disagreeing side bindings ('cut' from the exit x-height unjoined: binding; 'open' from the entry x-height joined: binding) and no explicit cells: row; name the composition explicitly"
        );
        assert_eq!(
            refusal(cell("qsMay", "loop", Some("baseline"), Some("baseline"))),
            "qsMay: cell CellId(rune='qsMay', stance='loop', entry='baseline', exit='baseline', adjustments=()) exists under no feature configuration; it cannot be resolved"
        );
        assert_eq!(
            refusal(cell("qsMay", "spiral", None, None)),
            "qsMay: unknown stance 'spiral' on qsMay"
        );
        assert_eq!(
            refusal(cell("qsMay", "flat", None, Some("top"))),
            "qsMay: CellId(rune='qsMay', stance='flat', entry=None, exit='top', adjustments=()) names exit 'top', which 'flat' never offers"
        );
        assert_eq!(
            refusal(cell("qsNo", "bare", None, None)),
            "unit-fixture.yaml at unlocks[0]: unlock adds a exit at 'x-height' but the base bitmap has no ink at y=5, so no anchor x can be derived by convention"
        );
        assert!(
            resolve_cell(
                view,
                &cell("qsMay", "loop", Some("x-height"), Some("x-height"))
            )
            .is_ok()
        );
    }

    /// An unlock of a registered set adds the rows it names at the heights the stance does not declare, each anchored on the base drawing's ink there, and the stance offers their cells only under that set.
    #[test]
    fn an_unlock_adds_rows_anchored_on_the_drawing() {
        let index = fixture::index();
        let view = View::new(&index);
        let may = view.rune("qsMay").expect("modeled");
        let flat = |features: &[&str]| -> Vec<(Option<&str>, Option<&str>)> {
            enumerate_cells(view, may, features)
                .expect("enumerates")
                .into_iter()
                .filter(|(stance, _, _)| *stance == "flat")
                .map(|(_, entry, exit)| (entry, exit))
                .collect()
        };
        let (b, x) = (Some("baseline"), Some("x-height"));
        assert_eq!(flat(&[]), [(b, b), (b, None), (None, b), (None, None)]);
        assert_eq!(
            flat(&["ss04"]),
            [
                (b, b),
                (b, x),
                (b, None),
                (x, b),
                (x, x),
                (x, None),
                (None, b),
                (None, x),
                (None, None)
            ]
        );
        let stance = view.stance(may, "flat").expect("a stance");
        let rows = effective_rows(view, stance, &["ss04"]).expect("rows");
        assert_eq!(
            (
                rows.entry("x-height").map(|row| row.x),
                rows.exit("x-height").map(|row| row.x)
            ),
            (Some(0), Some(2))
        );
        let plan = resolve_cell(view, &cell("qsMay", "flat", x, None)).expect("resolves");
        assert_eq!(
            (plan.entry_x, plan.safety_checks),
            (Some(0), vec!["baseline", "x-height"])
        );
    }

    /// A variation sequence draws a cell no configuration offers by the stance's base drawing; the raw glyph draws the default stance with the exit its base drawing carries.
    #[test]
    fn the_fallbacks_and_the_isolated_cell() {
        let index = fixture::index();
        let view = View::new(&index);
        assert_eq!(
            variation_plan(view, &cell("qsMay", "loop", None, None)).1,
            UNJOINED_CELL
        );
        let (plan, drawn) = variation_plan(view, &cell("qsNo", "bare", None, None));
        assert_eq!((plan, drawn), (Plan::default(), BASE_DRAWING));
        assert_eq!(
            isolated_cell(view, "qsMay"),
            Ok(cell("qsMay", "loop", None, Some("x-height")))
        );
        assert_eq!(
            isolated_cell(view, "qsNo"),
            Ok(cell("qsNo", "bare", None, None))
        );
    }
}
