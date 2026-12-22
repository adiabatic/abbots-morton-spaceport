//! The kern stage's sides: which side of its rune each cell is on, on each face it meets a break from. This module splits the cells of the breaks [`crate::kern_breaks`] collects into sides ([`sides`], [`refine`]), and splits a narrowed spec's sides further where a record tells their cells apart ([`narrowed_sides`]). `engine/pipeline/kern.py`'s module docstring says how the stage names a side (**Side names**).
//!
//! **Sides.** A rune's leading cells are those on the left of some break, and its following cells those on the right of one. A leading cell's facing edge is, for each bitmap row with ink, the distance from its rightmost ink to its compiled advance; a following cell's is, for each such row, the x of its leftmost ink, left bearing included ([`leading_edge`], [`following_edge`]). [`refine`] splits one rune's cells on one face top down, so every side is named by the record grammar: when every cell has one edge, the rune is one side; otherwise each stance whose cells share an edge is a side; otherwise each far-side state of the stance (the entry state for a leading cell, the exit state for a following cell, a height or `none`) whose cells share an edge is a side; otherwise each bound drawing of that state (the drawing the cell's last `bind` adjustment names, a `padded-left-N` copy among them, or none) is a side. A side whose cells still differ after the last split differs only in an extension, contraction or trim amount, which no record can name, and is flagged `mixed`. On a narrowed spec a rune's cells are also split where a record tells them apart ([`narrowed_sides`], and [`crate::kern_pairs`]' **Errors.** says why).
//!
//! A cell is read by index, as the kern request counts them ([`crate::kern_input`]): the minted cells, then the realized ones, then the kern glyphs. [`KernCells`] holds what the stage reads of each: its rune, stance, states and adjustments, its glyph record, its bound drawing ([`bound_drawing`]) and its label (`settle.cell_label`). A kern glyph is the cell `model.kern_glyph_cell` names, with the stance [`KERN_GLYPH_STANCE`], and its label is its glyph name.
//!
//! [`sides`] measures each cell of each break once. It lists the cells in a fixed order, which `kern.KernResolution`'s mappings keep: each face's runes in the order the merged breaks first meet them, and each rune's cells in the order its split hands them out, which is the sorted order of the cells (`stream::cell_key`'s order, compared by name) grouped by stance, then by far-side state, then by bound drawing, each group in the order its first cell comes. A following face's exit states therefore come in the order of the cells' entries, not sorted.
//!
//! [`Side`] equality ignores `mixed`, as `kern.Side`'s does. One split never makes two equal sides, so each side [`sides`] makes is its own, and the facing pairs group breaks by side index.

use std::cmp::Ordering;

use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::kern_breaks::Pair;
use crate::kern_input::{GlyphRecord, KernRequest};

/// The blank pixels the font compiles on each side of a letter's drawing, `geometry.INK_X_OFFSET`.
pub const INK_X_OFFSET: i64 = 1;
/// The pixel the font compile (engine/build-rs/src/assembly.rs) trims from a Quikscript letter's computed advance.
pub const SENIOR_TIGHTENING: i64 = 1;
/// The state of a side with no live height, `model.NONE_STATE`.
pub const NONE_STATE: &str = "none";
/// The stance of the cell a kern glyph stands for, `model.KERN_GLYPH_STANCE`. No rune's stance can carry it, since a stance name starts with a letter.
pub const KERN_GLYPH_STANCE: &str = "#glyph";

/// Which face of a cell meets a break: the left cell of a break leads it, and the right cell follows.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Facing {
    Leading,
    Following,
}

impl Facing {
    /// The face's name, `kern.LEADING` or `kern.FOLLOWING`.
    pub fn word(self) -> &'static str {
        match self {
            Facing::Leading => "leading",
            Facing::Following => "following",
        }
    }

    /// The key a side's far-side state is named by: a leading side's entry and a following side's exit.
    fn state_key(self) -> &'static str {
        match self {
            Facing::Leading => "entry",
            Facing::Following => "exit",
        }
    }
}

/// A facing edge: for each bitmap row with ink, in ascending glyph-space y, the row's y and its distance from the facing side.
pub type Edge = Vec<(i64, i64)>;

/// `(y, leftmost ink x, rightmost ink x)` for each bitmap row with ink, in ascending glyph-space y. A column counts characters, not bytes.
fn ink_rows(record: &GlyphRecord) -> Vec<(i64, i64, i64)> {
    let height = record.bitmap.len() as i64;
    let mut rows = Vec::with_capacity(record.bitmap.len());
    for (index, row) in record.bitmap.iter().enumerate() {
        let mut columns = row
            .chars()
            .enumerate()
            .filter(|(_, pixel)| *pixel == '#')
            .map(|(x, _)| x as i64);
        if let Some(left) = columns.next() {
            let right = columns.last().unwrap_or(left);
            rows.push((record.y_offset + height - 1 - index as i64, left, right));
        }
    }
    rows.sort_unstable();
    rows
}

/// The record's compiled advance in pixels, what the font compile (engine/build-rs/src/assembly.rs) gives it: its own advance when it has one, as a kern glyph's record does (the one `load_kern_glyphs` in engine/spec-rs/src/kern.rs computes for it), and otherwise its widest row plus [`INK_X_OFFSET`] blank pixels on each side, less [`SENIOR_TIGHTENING`], which is what a Quikscript letter with no explicit advance compiles to; settled cells never carry an explicit advance.
pub fn advance(record: &GlyphRecord) -> i64 {
    if let Some(width) = record.advance_width {
        return width;
    }
    let width = record
        .bitmap
        .iter()
        .map(|row| row.chars().count())
        .max()
        .unwrap_or(0) as i64;
    width + 2 * INK_X_OFFSET - SENIOR_TIGHTENING
}

/// The record's right-hand edge as a leading cell: for each row with ink, the pixels from its rightmost ink to the advance.
pub fn leading_edge(record: &GlyphRecord) -> Edge {
    let width = advance(record);
    ink_rows(record)
        .into_iter()
        .map(|(y, _left, right)| (y, width - (INK_X_OFFSET + right + 1)))
        .collect()
}

/// The record's left-hand edge as a following cell: for each row with ink, the x of its leftmost ink, left bearing included.
pub fn following_edge(record: &GlyphRecord) -> Edge {
    ink_rows(record)
        .into_iter()
        .map(|(y, left, _right)| (y, INK_X_OFFSET + left))
        .collect()
}

/// The drawing a cell's last `bind` adjustment names, or `None` when it has none. Every token must be one `model.parse_adjustment` reads: `locked`, or `en-` or `ex-` and then `ext-N`, `con-N`, `trim-N` or `bind-<drawing>`.
pub fn bound_drawing(adjustments: &[String]) -> Result<Option<&str>, String> {
    let mut bound = None;
    for token in adjustments {
        if token == "locked" {
            continue;
        }
        let (side, rest) = token.split_once('-').unwrap_or((token, ""));
        let (operation, argument) = rest.split_once('-').unwrap_or((rest, ""));
        let known = (side == "en" || side == "ex")
            && !rest.is_empty()
            && match operation {
                "ext" | "con" | "trim" => argument.parse::<i64>().is_ok(),
                "bind" => true,
                _ => false,
            };
        if !known {
            return Err(format!("unrecognized adjustments token: {token:?}"));
        }
        if operation == "bind" {
            bound = Some(argument);
        }
    }
    Ok(bound)
}

/// What the kern stage reads of one cell: a minted or realized cell from the request, or a kern glyph's cell.
#[derive(Clone, Debug)]
pub struct CellView<'a> {
    /// The rune, or the kern glyph's name.
    pub rune: &'a str,
    pub stance: &'a str,
    pub entry: Option<&'a str>,
    pub exit: Option<&'a str>,
    pub adjustments: &'a [String],
    pub record: &'a GlyphRecord,
    /// The drawing the cell's last `bind` adjustment names ([`bound_drawing`]).
    pub bound: Option<&'a str>,
    /// The cell's label, `settle.cell_label`.
    pub label: String,
}

impl<'a> CellView<'a> {
    /// Whether the cell is a kern glyph's, `model.is_kern_glyph_cell`.
    pub fn glyph(&self) -> bool {
        self.stance == KERN_GLYPH_STANCE
    }

    /// The state of the cell's far side: its entry for a leading cell and its exit for a following one, a height or [`NONE_STATE`].
    pub fn far_state(&self, facing: Facing) -> &'a str {
        match facing {
            Facing::Leading => self.entry,
            Facing::Following => self.exit,
        }
        .unwrap_or(NONE_STATE)
    }

    /// The order [`refine`] sorts a rune's cells in: the rune, the stance, the entry and the exit (the empty string for none), and the adjustment tokens in their stored order, compared as strings.
    fn key_order(&self, other: &CellView<'_>) -> Ordering {
        self.rune
            .cmp(other.rune)
            .then_with(|| self.stance.cmp(other.stance))
            .then_with(|| self.entry.unwrap_or("").cmp(other.entry.unwrap_or("")))
            .then_with(|| self.exit.unwrap_or("").cmp(other.exit.unwrap_or("")))
            .then_with(|| self.adjustments.cmp(other.adjustments))
    }
}

/// Every cell a kern request counts, by index: the minted cells, the realized cells, then the kern glyphs.
pub struct KernCells<'a> {
    views: Vec<CellView<'a>>,
}

impl<'a> KernCells<'a> {
    /// The cells of `request`, labeled over `index`'s heights. Fails on a cell whose adjustments `model.parse_adjustment` would refuse, or whose entry or exit the registry does not declare, where `settle.cell_label` raises.
    pub fn new(index: &SpecIndex, request: &'a KernRequest) -> Result<Self, String> {
        let mut views = Vec::with_capacity(
            request.cells.len() + request.realized.len() + request.kern.kern_glyphs.len(),
        );
        for entry in request.cells.iter().chain(&request.realized) {
            let cell = &entry.cell;
            let view = CellView {
                rune: &cell.rune,
                stance: &cell.stance,
                entry: cell.entry.as_deref(),
                exit: cell.exit.as_deref(),
                adjustments: &cell.adjustments,
                record: &entry.record,
                bound: bound_drawing(&cell.adjustments)
                    .map_err(|error| format!("the cell {}: {error}", entry.record.name))?,
                label: String::new(),
            };
            let label = label_of(index, &view)?;
            views.push(CellView { label, ..view });
        }
        for (name, glyph) in &request.kern.kern_glyphs {
            views.push(CellView {
                rune: name,
                stance: KERN_GLYPH_STANCE,
                entry: None,
                exit: None,
                adjustments: &[],
                record: &glyph.record,
                bound: None,
                label: name.clone(),
            });
        }
        Ok(Self { views })
    }

    /// The cell at `cell`, an index the request counts.
    pub fn get(&self, cell: usize) -> &CellView<'a> {
        &self.views[cell]
    }

    pub fn len(&self) -> usize {
        self.views.len()
    }

    pub fn is_empty(&self) -> bool {
        self.views.is_empty()
    }
}

/// `settle.cell_label` for a cell the kern stage meets: a kern glyph's cell is labeled with its glyph name, and any other cell with its rune, its stance, `en-y<y>` and `ex-y<y>` for its live sides and its adjustment tokens, joined by dots.
fn label_of(index: &SpecIndex, view: &CellView<'_>) -> Result<String, String> {
    cell_label_of(
        index,
        view.rune,
        view.stance,
        view.entry,
        view.exit,
        view.adjustments,
    )
}

/// `settle.cell_label` for a cell given by its parts, as [`KernCells`] labels each cell it counts.
pub(crate) fn cell_label_of(
    index: &SpecIndex,
    rune: &str,
    stance: &str,
    entry: Option<&str>,
    exit: Option<&str>,
    adjustments: &[String],
) -> Result<String, String> {
    if stance == KERN_GLYPH_STANCE {
        return Ok(rune.to_owned());
    }
    let mut label = format!("{rune}.{stance}");
    for (prefix, height) in [("en", entry), ("ex", exit)] {
        if let Some(height) = height {
            let y = index
                .sym_of(height)
                .and_then(|symbol| index.y_of(symbol))
                .ok_or_else(|| {
                    format!("the cell {label} names the height {height}, which the registry does not declare")
                })?;
            label.push_str(&format!(".{prefix}-y{y}"));
        }
    }
    for token in adjustments {
        label.push('.');
        label.push_str(token);
    }
    Ok(label)
}

/// One side of a rune, `kern.Side`: its face and the own-side keys that name it, each `None` where the side does not narrow it. `state` is the far-side state, the entry state of a leading side and the exit state of a following one. `mixed` marks a side whose cells differ in edge although no record can tell them apart, and equality ignores it.
#[derive(Clone, Debug)]
pub struct Side {
    pub rune: String,
    pub facing: Facing,
    pub stance: Option<String>,
    pub state: Option<String>,
    pub bitmap: Option<String>,
    pub mixed: bool,
}

impl PartialEq for Side {
    fn eq(&self, other: &Self) -> bool {
        self.rune == other.rune
            && self.facing == other.facing
            && self.stance == other.stance
            && self.state == other.state
            && self.bitmap == other.bitmap
    }
}

impl Eq for Side {}

impl Side {
    /// The side's name, `kern.Side.name`: the rune alone for the rune whole, and otherwise the rune with the keys that name the side in brackets, as a record would spell them.
    pub fn name(&self) -> String {
        let mut keys: Vec<String> = Vec::new();
        if let Some(stance) = &self.stance {
            keys.push(stance.clone());
        }
        if let Some(state) = &self.state {
            keys.push(format!("{}={state}", self.facing.state_key()));
        }
        if let Some(bitmap) = &self.bitmap {
            keys.push(format!("bitmap={bitmap}"));
        }
        if keys.is_empty() {
            self.rune.clone()
        } else {
            format!("{}[{}]", self.rune, keys.join(" "))
        }
    }
}

/// A group of one rune's cells on one face, named by the keys [`refine`] splits it out by: empty for the rune whole, the stance, or the stance and its far-side state.
pub type Group = Vec<String>;

/// The groups each rune's cells on each face are split past their edges in, as a narrowed spec splits them ([`narrowed_sides`]).
pub type Split = HashMap<(Facing, String), HashSet<Group>>;

/// Every cell's leading side and following side: `leading` and `following` hold `(cell, side)` in the order the module docstring gives, and `sides` every side either names.
#[derive(Clone, Debug, Default)]
pub struct Sides {
    pub sides: Vec<Side>,
    pub leading: Vec<(usize, usize)>,
    pub following: Vec<(usize, usize)>,
    leading_of: HashMap<usize, usize>,
    following_of: HashMap<usize, usize>,
}

impl Sides {
    /// The side `cell` is on, as a leading cell or a following one. Every cell of every break has both its sides.
    pub fn of(&self, facing: Facing, cell: usize) -> usize {
        let found = match facing {
            Facing::Leading => self.leading_of.get(&cell),
            Facing::Following => self.following_of.get(&cell),
        };
        *found.expect("every cell of a break is on a side of each face it meets one from")
    }

    fn add(&mut self, side: Side) -> usize {
        self.sides.push(side);
        self.sides.len() - 1
    }

    fn assign(&mut self, facing: Facing, cell: usize, side: usize) {
        match facing {
            Facing::Leading => {
                self.leading.push((cell, side));
                self.leading_of.insert(cell, side);
            }
            Facing::Following => {
                self.following.push((cell, side));
                self.following_of.insert(cell, side);
            }
        }
    }
}

/// One face's cells by rune, each rune's cells with their edges, in the order the breaks first meet them.
#[derive(Default)]
struct Face<'c> {
    runes: Vec<(&'c str, Vec<(usize, Edge)>)>,
    position: HashMap<&'c str, usize>,
    seen: HashSet<usize>,
}

impl<'c> Face<'c> {
    fn meet(&mut self, cells: &KernCells<'c>, cell: usize, facing: Facing) {
        let view = cells.get(cell);
        let slot = match self.position.get(view.rune) {
            Some(slot) => *slot,
            None => {
                self.position.insert(view.rune, self.runes.len());
                self.runes.push((view.rune, Vec::new()));
                self.runes.len() - 1
            }
        };
        if self.seen.insert(cell) {
            let edge = match facing {
                Facing::Leading => leading_edge(view.record),
                Facing::Following => following_edge(view.record),
            };
            self.runes[slot].1.push((cell, edge));
        }
    }
}

/// Each cell's leading side and following side over the breaks `pairs`, in their merged order: each rune's cells on each face split by [`refine`], past their edges in the groups `split` lists for the face and the rune.
pub fn sides(cells: &KernCells<'_>, pairs: &[Pair], split: &Split) -> Sides {
    let mut leading = Face::default();
    let mut following = Face::default();
    for (left, right) in pairs {
        leading.meet(cells, *left, Facing::Leading);
        following.meet(cells, *right, Facing::Following);
    }
    let mut found = Sides::default();
    for (facing, face) in [(Facing::Leading, leading), (Facing::Following, following)] {
        for (rune, edges) in &face.runes {
            let groups = split.get(&(facing, (*rune).to_owned()));
            refine(cells, rune, facing, edges, groups, &mut found);
        }
    }
    found
}

/// The items in first-seen groups by `key`, each group in the items' order.
fn grouped<'i, T, K: PartialEq>(items: &[&'i T], key: impl Fn(&T) -> K) -> Vec<(K, Vec<&'i T>)> {
    let mut groups: Vec<(K, Vec<&'i T>)> = Vec::new();
    for item in items {
        let found = key(item);
        match groups.iter_mut().find(|(seen, _)| *seen == found) {
            Some((_, members)) => members.push(*item),
            None => groups.push((found, vec![*item])),
        }
    }
    groups
}

/// Whether every cell of a group has one edge.
fn uniform(group: &[&(usize, Edge)]) -> bool {
    group.windows(2).all(|pair| pair[0].1 == pair[1].1)
}

/// Splits one rune's cells on one face into sides, as the module docstring's **Sides.** says, and assigns each cell its side in `found`. The cells go in sorted order (the rune, the stance, the states, then the adjustments), and the split stops at the first level whose cells share one edge: the rune whole, then each stance, then each far-side state of a stance, then each bound drawing of a state, the last level's sides `mixed` where their cells still differ. A group `split` lists is split whatever its edges say.
pub fn refine(
    cells: &KernCells<'_>,
    rune: &str,
    facing: Facing,
    edges: &[(usize, Edge)],
    split: Option<&HashSet<Group>>,
    found: &mut Sides,
) {
    let mut sorted: Vec<&(usize, Edge)> = edges.iter().collect();
    sorted.sort_by(|a, b| cells.get(a.0).key_order(cells.get(b.0)));
    let listed = |keys: &[&str]| {
        split.is_some_and(|groups| {
            groups.iter().any(|group| {
                group.len() == keys.len() && group.iter().zip(keys).all(|(a, b)| a == b)
            })
        })
    };
    let stops = |group: &[&(usize, Edge)], keys: &[&str]| !listed(keys) && uniform(group);
    let side =
        |stance: Option<&str>, state: Option<&str>, bitmap: Option<&str>, mixed: bool| Side {
            rune: rune.to_owned(),
            facing,
            stance: stance.map(str::to_owned),
            state: state.map(str::to_owned),
            bitmap: bitmap.map(str::to_owned),
            mixed,
        };
    let give = |found: &mut Sides, group: &[&(usize, Edge)], made: Side| {
        let id = found.add(made);
        for (cell, _) in group {
            found.assign(facing, *cell, id);
        }
    };
    if stops(&sorted, &[]) {
        give(found, &sorted, side(None, None, None, false));
        return;
    }
    for (stance, stance_cells) in grouped(&sorted, |(cell, _)| cells.get(*cell).stance) {
        if stops(&stance_cells, &[stance]) {
            give(found, &stance_cells, side(Some(stance), None, None, false));
            continue;
        }
        for (state, state_cells) in grouped(&stance_cells, |(cell, _)| {
            cells.get(*cell).far_state(facing)
        }) {
            if stops(&state_cells, &[stance, state]) {
                give(
                    found,
                    &state_cells,
                    side(Some(stance), Some(state), None, false),
                );
                continue;
            }
            for (bitmap, leaf) in grouped(&state_cells, |(cell, _)| cells.get(*cell).bound) {
                let mixed = !uniform(&leaf);
                give(found, &leaf, side(Some(stance), Some(state), bitmap, mixed));
            }
        }
    }
}

/// The group of cells `side` holds, as [`refine`] names one, or `None` for a side split down to a bound drawing, which no split goes past. A side of the last level that no bound drawing names reads as its state's group.
pub fn group_of(side: &Side) -> Option<Group> {
    if side.bitmap.is_some() {
        return None;
    }
    Some(
        [&side.stance, &side.state]
            .into_iter()
            .flatten()
            .cloned()
            .collect(),
    )
}

/// The faces whose cells a facing pair's member breaks take different values across: the leading face when one following cell meets two leading cells at two values, the following face when one leading cell meets two following cells so, and both when the values differ only between breaks that share no cell. `by` is each break's value by its position in `pairs`.
pub fn told_apart(members: &[usize], pairs: &[Pair], by: &[i64]) -> Vec<Facing> {
    let mut by_left: HashMap<usize, HashSet<i64>> = HashMap::default();
    let mut by_right: HashMap<usize, HashSet<i64>> = HashMap::default();
    for member in members {
        let (left, right) = pairs[*member];
        by_left.entry(left).or_default().insert(by[*member]);
        by_right.entry(right).or_default().insert(by[*member]);
    }
    let faces: Vec<Facing> = [(Facing::Leading, &by_right), (Facing::Following, &by_left)]
        .into_iter()
        .filter(|(_, found)| found.values().any(|seen| seen.len() > 1))
        .map(|(face, _)| face)
        .collect();
    if faces.is_empty() {
        vec![Facing::Leading, Facing::Following]
    } else {
        faces
    }
}

/// Splits a narrowed spec's sides past their edges where a record tells their cells apart, as [`crate::kern_pairs`]' **Errors.** says, and returns the sides. Each round splits one level further down every side whose cells a facing pair's member breaks take different values across ([`told_apart`]), and the rounds end when none does or every such side is split down to its bound drawings. A kern glyph is one cell, and its side is never split. `ordered` holds the breaks' positions in `pairs` in label order and `by` each break's value by its position.
pub fn narrowed_sides(
    cells: &KernCells<'_>,
    pairs: &[Pair],
    ordered: &[usize],
    by: &[i64],
    first: Sides,
) -> Sides {
    let mut split: Split = HashMap::default();
    let mut found = first;
    loop {
        let mut grew = false;
        for (_, members) in crate::kern_pairs::members(ordered, &found, pairs) {
            let values: HashSet<i64> = members.iter().map(|member| by[*member]).collect();
            if values.len() < 2 {
                continue;
            }
            for face in told_apart(&members, pairs, by) {
                let (left, right) = pairs[members[0]];
                let cell = if face == Facing::Leading { left } else { right };
                let side = &found.sides[found.of(face, cell)];
                let Some(group) = group_of(side) else {
                    continue;
                };
                if cells.get(cell).glyph() {
                    continue;
                }
                if split
                    .entry((face, side.rune.clone()))
                    .or_default()
                    .insert(group)
                {
                    grew = true;
                }
            }
        }
        if !grew {
            return found;
        }
        found = sides(cells, pairs, &split);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_input::fixtures::{payload, request};
    use crate::kern_input::parse_request;

    /// A glyph record of `rows`, with no advance of its own.
    fn drawn(rows: &[&str]) -> GlyphRecord {
        GlyphRecord {
            name: "drawn".to_owned(),
            bitmap: rows.iter().map(|row| (*row).to_owned()).collect(),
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

    /// A cell entry of the request with its record drawn from `rows`.
    fn cell(
        rune: &str,
        stance: &str,
        entry: Option<&str>,
        exit: Option<&str>,
        adjustments: &[&str],
        rows: &[&str],
    ) -> String {
        let quoted = |side: Option<&str>| {
            side.map_or_else(|| "null".to_owned(), |name| format!("\"{name}\""))
        };
        let adjusted: Vec<String> = adjustments
            .iter()
            .map(|token| format!("\"{token}\""))
            .collect();
        let bitmap: Vec<String> = rows.iter().map(|row| format!("\"{row}\"")).collect();
        format!(
            r#"{{"cell":["{rune}","{stance}",{},{},[{}]],"record":{{"name":"{rune}.{stance}","bitmap":[{}],"y_offset":0,"entry":null,"exit":null,"entry_curs_only":null,"advance_width":null,"exit_ink_y":null,"convention_exempt":[],"safety_checks":[],"provenance":""}}}}"#,
            quoted(entry),
            quoted(exit),
            adjusted.join(","),
            bitmap.join(",")
        )
    }

    struct World {
        index: SpecIndex,
        request: KernRequest,
    }

    impl World {
        fn new(cells: &[String]) -> Self {
            let index = spec_fixtures::index_of(&spec_fixtures::kern_dump(true));
            let text = request(
                &payload(&["qsIt", "qsNo", "qsTea"], &["period"]),
                cells,
                &[],
                &[],
                &[],
            );
            Self {
                index,
                request: parse_request(&text).expect("the test's request parses"),
            }
        }

        fn cells(&self) -> KernCells<'_> {
            KernCells::new(&self.index, &self.request).expect("the cells read")
        }
    }

    fn names(found: &Sides, facing: Facing) -> Vec<(usize, String)> {
        let list = match facing {
            Facing::Leading => &found.leading,
            Facing::Following => &found.following,
        };
        list.iter()
            .map(|(cell, side)| (*cell, found.sides[*side].name()))
            .collect()
    }

    /// The compiled advance is the widest row plus a blank pixel each side less the tightening pixel, or the record's own; a leading edge is measured from the rightmost ink to that advance and a following edge from the left bearing, row by row up from the lowest ink.
    #[test]
    fn the_edges_are_measured_against_the_compiled_advance() {
        let flipped = drawn(&["###", "#  ", "#  ", "#  ", "#  ", "#  "]);
        assert_eq!(advance(&flipped), 4);
        assert_eq!(
            leading_edge(&flipped),
            [(0, 2), (1, 2), (2, 2), (3, 2), (4, 2), (5, 0)]
        );
        assert_eq!(
            following_edge(&flipped),
            (0..6).map(|y| (y, 1)).collect::<Edge>()
        );
        let mut mark = drawn(&[" #", "  "]);
        mark.advance_width = Some(5);
        mark.y_offset = -1;
        assert_eq!(advance(&mark), 5);
        assert_eq!(leading_edge(&mark), [(0, 2)], "the blank row has no ink");
        assert_eq!(following_edge(&mark), [(0, 2)]);
    }

    /// The last `bind` names the drawing, the other tokens are read and skipped, and a token `parse_adjustment` would refuse is refused.
    #[test]
    fn the_last_bind_names_the_bound_drawing() {
        let owned = |tokens: &[&str]| {
            tokens
                .iter()
                .map(|token| (*token).to_owned())
                .collect::<Vec<String>>()
        };
        assert_eq!(bound_drawing(&owned(&[])), Ok(None));
        assert_eq!(
            bound_drawing(&owned(&[
                "locked",
                "en-bind-low",
                "ex-ext-1",
                "ex-bind-padded-left-1"
            ])),
            Ok(Some("padded-left-1"))
        );
        for bad in ["bind-low", "en-", "en-pad-1", "ex-ext-x", "up-bind-low"] {
            assert!(bound_drawing(&owned(&[bad])).is_err(), "{bad}");
        }
    }

    /// A side is named by the rune alone, or by the rune and the keys a record would spell in brackets, the far-side state as `entry=` on the leading face and `exit=` on the following one; equality ignores `mixed`.
    #[test]
    fn a_side_is_named_as_a_record_spells_its_keys() {
        let side = |facing, stance: Option<&str>, state: Option<&str>, bitmap: Option<&str>| Side {
            rune: "qsTea".to_owned(),
            facing,
            stance: stance.map(str::to_owned),
            state: state.map(str::to_owned),
            bitmap: bitmap.map(str::to_owned),
            mixed: false,
        };
        assert_eq!(side(Facing::Leading, None, None, None).name(), "qsTea");
        assert_eq!(
            side(Facing::Leading, Some("half"), None, None).name(),
            "qsTea[half]"
        );
        assert_eq!(
            side(Facing::Leading, Some("half"), Some("none"), None).name(),
            "qsTea[half entry=none]"
        );
        assert_eq!(
            side(
                Facing::Following,
                Some("half"),
                Some("x-height"),
                Some("padded-left-1")
            )
            .name(),
            "qsTea[half exit=x-height bitmap=padded-left-1]"
        );
        let mixed = Side {
            mixed: true,
            ..side(Facing::Leading, Some("half"), None, None)
        };
        assert_eq!(mixed, side(Facing::Leading, Some("half"), None, None));
        assert_ne!(mixed, side(Facing::Following, Some("half"), None, None));
    }

    /// A rune whose cells share one edge is one side; stances whose edges differ are a side each; a state that redraws the edge is a side of its own; and a bound drawing that redraws it splits its state, the state's unbound cells keeping the state's name.
    #[test]
    fn each_level_of_the_split_stops_where_the_cells_share_one_edge() {
        let bar = ["#", "#", "#"];
        let world = World::new(&[
            cell("qsIt", "sole", None, None, &[], &bar),
            cell("qsIt", "sole", Some("baseline"), None, &[], &bar),
            cell("qsNo", "loop", None, None, &[], &["##", " #"]),
            cell("qsNo", "flipped", None, None, &[], &["##", "# "]),
            cell("qsTea", "full", None, None, &[], &bar),
            cell("qsTea", "full", Some("baseline"), None, &[], &["##", "##"]),
            cell(
                "qsTea",
                "full",
                Some("baseline"),
                None,
                &["en-bind-low"],
                &["###"],
            ),
            cell("qsTea", "full", Some("x-height"), None, &[], &bar),
        ]);
        let cells = world.cells();
        let pairs: Vec<Pair> = (0..8).map(|cell| (cell, 0)).collect();
        let found = sides(&cells, &pairs, &Split::default());
        assert_eq!(
            names(&found, Facing::Leading),
            [
                (0, "qsIt".to_owned()),
                (1, "qsIt".to_owned()),
                (3, "qsNo[flipped]".to_owned()),
                (2, "qsNo[loop]".to_owned()),
                (4, "qsTea[full entry=none]".to_owned()),
                (5, "qsTea[full entry=baseline]".to_owned()),
                (6, "qsTea[full entry=baseline bitmap=low]".to_owned()),
                (7, "qsTea[full entry=x-height]".to_owned()),
            ]
        );
        assert_eq!(names(&found, Facing::Following), [(0, "qsIt".to_owned())]);
        assert!(found.sides.iter().all(|side| !side.mixed));
    }

    /// Cells that differ only in a trim share a bound drawing, so their side is `mixed`; a following face's exit states come in the order of the cells' entries, not sorted.
    #[test]
    fn a_side_no_record_can_split_is_mixed_and_states_come_in_cell_order() {
        let world = World::new(&[
            cell("qsIt", "sole", None, Some("x-height"), &[], &["#", "#"]),
            cell("qsIt", "sole", Some("baseline"), None, &[], &["#", " #"]),
            cell(
                "qsIt",
                "sole",
                Some("baseline"),
                None,
                &["en-trim-1"],
                &["#", "#"],
            ),
            cell(
                "qsIt",
                "sole",
                Some("baseline"),
                Some("x-height"),
                &[],
                &[" #", " #"],
            ),
        ]);
        let cells = world.cells();
        let pairs: Vec<Pair> = (0..4).map(|cell| (cell, cell)).collect();
        let found = sides(&cells, &pairs, &Split::default());
        assert_eq!(
            names(&found, Facing::Leading),
            [
                (0, "qsIt[sole entry=none]".to_owned()),
                (1, "qsIt[sole entry=baseline]".to_owned()),
                (2, "qsIt[sole entry=baseline]".to_owned()),
                (3, "qsIt[sole entry=baseline]".to_owned()),
            ]
        );
        let entered = found.sides[found.of(Facing::Leading, 1)].clone();
        assert!(
            entered.mixed,
            "a trim and an offset are no keys a record has"
        );
        assert_eq!(found.of(Facing::Leading, 1), found.of(Facing::Leading, 2));
        assert_eq!(
            names(&found, Facing::Following),
            [
                (0, "qsIt[sole exit=x-height]".to_owned()),
                (3, "qsIt[sole exit=x-height]".to_owned()),
                (1, "qsIt[sole exit=none]".to_owned()),
                (2, "qsIt[sole exit=none]".to_owned()),
            ],
            "x-height first: the cell with no entry sorts first"
        );
    }

    /// A group the split lists is split whatever its edges say, down to its bound drawings, and [`group_of`] names each side's group, none for a side named by a bound drawing.
    #[test]
    fn a_listed_group_is_split_past_its_edges() {
        let bar = ["#"];
        let world = World::new(&[
            cell("qsIt", "sole", None, None, &[], &bar),
            cell("qsIt", "sole", Some("baseline"), None, &[], &bar),
            cell(
                "qsIt",
                "sole",
                Some("baseline"),
                None,
                &["en-bind-low"],
                &bar,
            ),
        ]);
        let cells = world.cells();
        let pairs: Vec<Pair> = (0..3).map(|cell| (cell, 0)).collect();
        assert_eq!(
            names(&sides(&cells, &pairs, &Split::default()), Facing::Leading)[0].1,
            "qsIt"
        );
        let mut split = Split::default();
        split
            .entry((Facing::Leading, "qsIt".to_owned()))
            .or_default()
            .extend([
                Vec::new(),
                vec!["sole".to_owned()],
                vec!["sole".to_owned(), "baseline".to_owned()],
            ]);
        let found = sides(&cells, &pairs, &split);
        assert_eq!(
            names(&found, Facing::Leading),
            [
                (0, "qsIt[sole entry=none]".to_owned()),
                (1, "qsIt[sole entry=baseline]".to_owned()),
                (2, "qsIt[sole entry=baseline bitmap=low]".to_owned()),
            ]
        );
        let groups: Vec<Option<Group>> = found.sides.iter().map(group_of).collect();
        assert_eq!(groups[0], Some(vec!["sole".to_owned(), "none".to_owned()]));
        assert_eq!(groups[2], None);
    }

    /// One leading cell meeting two following cells at two values tells the following face apart, one following cell meeting two leading cells the leading face, and values that differ only between breaks sharing no cell tell both.
    #[test]
    fn the_faces_a_pair_tells_apart_are_where_one_cell_meets_two_values() {
        let pairs = [(0, 2), (0, 3), (1, 2), (1, 3)];
        assert_eq!(
            told_apart(&[0, 1], &pairs, &[0, -1, 0, 0]),
            [Facing::Following]
        );
        assert_eq!(
            told_apart(&[0, 2], &pairs, &[0, 0, -1, 0]),
            [Facing::Leading]
        );
        assert_eq!(
            told_apart(&[0, 3], &pairs, &[0, 0, 0, -1]),
            [Facing::Leading, Facing::Following]
        );
    }

    /// A narrowed side whose breaks take two values is split one level down at a time until they agree, and a kern glyph's side is never split.
    #[test]
    fn a_narrowed_side_is_split_until_its_breaks_agree() {
        let bar = ["#"];
        let world = World::new(&[
            cell("qsIt", "sole", None, None, &[], &bar),
            cell("qsNo", "loop", None, None, &[], &bar),
            cell("qsNo", "flipped", None, None, &[], &bar),
        ]);
        let cells = world.cells();
        let pairs = [(0, 1), (0, 2), (3, 1), (3, 2)];
        let ordered = [0, 1, 2, 3];
        let first = sides(&cells, &pairs, &Split::default());
        assert_eq!(names(&first, Facing::Following)[0].1, "qsNo");
        let found = narrowed_sides(&cells, &pairs, &ordered, &[0, -1, 0, 0], first.clone());
        assert_eq!(
            names(&found, Facing::Following),
            [
                (2, "qsNo[flipped]".to_owned()),
                (1, "qsNo[loop]".to_owned())
            ]
        );
        assert_eq!(names(&found, Facing::Leading)[1].1, "period");
        let agreed = narrowed_sides(&cells, &pairs, &ordered, &[-1, -1, 0, 0], first);
        assert_eq!(names(&agreed, Facing::Following)[0].1, "qsNo");
    }

    /// A cell's label is `settle.cell_label`'s, a kern glyph's its name, and a cell whose height the registry does not declare or whose adjustment is unreadable is refused.
    #[test]
    fn a_cell_is_labeled_as_settle_labels_it() {
        let world = World::new(&[cell(
            "qsTea",
            "full",
            Some("baseline"),
            Some("x-height"),
            &["en-ext-1", "ex-bind-low"],
            &["#"],
        )]);
        let cells = world.cells();
        assert_eq!(
            cells.get(0).label,
            "qsTea.full.en-y0.ex-y5.en-ext-1.ex-bind-low"
        );
        assert_eq!(cells.get(1).label, "period");
        assert!(cells.get(1).glyph() && cells.len() == 2);
        let undeclared = World::new(&[cell("qsTea", "full", Some("top"), None, &[], &["#"])]);
        assert!(
            KernCells::new(&undeclared.index, &undeclared.request)
                .err()
                .is_some_and(|error| error.contains("names the height top"))
        );
        let unreadable = World::new(&[cell("qsTea", "full", None, None, &["en-pad-1"], &["#"])]);
        assert!(
            KernCells::new(&unreadable.index, &unreadable.request)
                .err()
                .is_some_and(|error| error.contains("unrecognized adjustments token"))
        );
    }
}
