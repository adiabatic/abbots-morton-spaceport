//! The kern stage (`kern.run_stage`, `kern.write_classes`), with the kern records resolved in process by the kernel's own resolution: the request `kern.resolve` hands `resolve-kern` is built here in memory ([`ams_kernel::kern_input::KernRequest`]), its breaks collected ([`ams_kernel::kern_breaks`]) and its records resolved into sides and facing pairs ([`ams_kernel::kern_pairs`]), whose modules' docs specify each step.
//!
//! **Breaks, sides and facing pairs.** A break is two cells the font sets side by side without joining them: a join row that breaks, two cells across a ZWNJ, two letters under the isolated overlay, or a letter beside a kern glyph. A cell leads a break as its left cell and follows one as its right. A side is a set of one rune's cells on one face, leading or following, that share their facing edge, the ink profile toward the neighbor, and that no kern record's keys tell apart; it is named by the keys that pick it out, `qsNo` for the rune whole, `qsNo[flipped]` for a stance, `qsGay[sole entry=baseline]` for a stance's far-side state, `qsTea[half exit=x-height bitmap=padded-left-1]` for a bound drawing. A side whose cells differ in edge although no record can tell them apart is mixed. A facing pair is a leading side and a following side with at least one break between their cells, in a settlement configuration, across a ZWNJ or under the overlay; its value is the `by` of the records that decide its breaks, 0 when none matches; a record that would give two breaks of one facing pair different values is an authoring error.
//!
//! **The request.** One builder makes it for the stage and for the kern inventory ([`kern_request`]), which adds its inventory section. Its `kern` is the request's kern payload as given. Its cells are the settled cells' glyphs in minting order; its realized cells are, for each letter with an ss10 copy in the spec's rune order, the copy's source cell, the letter's isolated cell ([`crate::surface::isolated_cell`]), realized under its label when no settled cell is that cell, each once; its tables are the configurations in table order, each naming its join table's path and the six beside lists of its windows head; its ss10 copies name each copy with its source cell's index, counting through the cells and then the realized ones. A cell index in the resolution counts through the cells, the realized cells and then the payload's kern glyphs, each standing for its cell `(glyph, #glyph)` (`model.kern_glyph_cell`).
//!
//! **Outcomes.** A request the kernel's collection refuses (`Collection::new`, a request that does not fit its spec or its join tables) and a resolution that cannot label a cell are errors of the run. An invariant the stage rests on that fails is the stage's internal error (`kern.KernInternalError`), and the authoring errors `E-KERN-UNMATCHED`, `E-KERN-INCOMPARABLE` and `E-KERN-NARROWER` are its issues (`kern.KernError`); neither writes a file.
//!
//! **`kern.tsv`** is a comment line, the column line, then one row a facing pair in the resolution's order: the leading side's rune and name, the following side's rune and name, the value, the deciders' texts joined by `, ` (`str(kern.Decider)`: the record's provenance, then ` (inherited)` for a record a ligature inherits), the pair's configurations joined by `,` (without the table `every-set`, which is none, so a pair that only combinations of the stylistic sets with no table of their own reach names none), and which of its sides are mixed (`leading`, `following`, both joined by `,`, or empty), each line ending in a newline.
//!
//! **`kern-classes.json`** (`kern.classes_document`) is `{"format": "ams-kern-classes/2", "leading": {glyph: side}, "following": {glyph: side}, "values": [[leading side, following side, by], …]}` indented by one space, with a trailing newline. A glyph's sides are those of the settled cell its glyph draws, of the kern glyph it is, or, for an ss10 copy and then a cosmetic copy, of the cell it copies wherever that cell has a side (a realized overlay source among them); a later entry under one glyph name replaces an earlier one, and the glyphs come in name order. The values are every facing pair's, 0 included, in the resolution's order.
//!
//! **Member values** (`kern.KernResolution.member_values`) are each member break of every facing pair whose value is not 0, with that value, which the defect gates place the break at.

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::HashMap;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_breaks::Collection;
use ams_kernel::kern_input::{
    Beside, CellGlyph, GlyphRecord, InventoryInput, KernPayload, KernRequest, Ss10Copy, TableInput,
};
use ams_kernel::kern_pairs::{self, BreakList, FacingPair, Outcome, Resolution};
use ams_kernel::kern_records::Records as KernRecords;
use ams_kernel::kern_sides::{Facing, Side};
use std::collections::BTreeMap;

use crate::geometry::realize;
use crate::markers::EVERY_SET;
use crate::mint::{Minted, Records};
use crate::pyjson::{Json, indented};
use crate::surface::{isolated_cell, resolve_cell};
use crate::tables::{Table, TablePaths};
use crate::view::{Cell, View};

/// `kern.TSV_COMMENT` and `kern.TSV_COLUMNS`.
pub const TSV_COMMENT: &str =
    "# kern table: one row per facing pair (engine/pipeline/kern.py gives the columns)";
pub const TSV_COLUMNS: &str =
    "leading\tleading_side\tfollowing\tfollowing_side\tby\trecord\tconfigs\tmixed";
/// `kern.KERN_CLASSES_FORMAT`.
pub const CLASSES_FORMAT: &str = "ams-kern-classes/2";
/// `model.KERN_GLYPH_STANCE`.
pub const KERN_GLYPH_STANCE: &str = "#glyph";

/// The stage's resolution and what is written from it.
pub struct Resolved {
    /// The overlay source cells realized here, in request order.
    pub realized: Records,
    /// Each ss10 copy's name with its source cell, in the spec's rune order.
    pub ss10_sources: Vec<(String, Cell)>,
    /// Every cell a resolution index counts through: the cells, the realized cells, then the kern glyphs' cells.
    pub cells: Vec<Cell>,
    pub facing_pairs: usize,
    pub tsv: String,
    pub classes: String,
    /// Each member break of a facing pair with a value other than 0, as cell indexes, with its value.
    pub member_values: Vec<((usize, usize), i64)>,
    /// The resolution as `resolve-kern` answers it (`kern_pairs::answer`).
    pub answer: String,
    /// What the kern lookup's plan reads of the resolution.
    pub sides: KernSides,
    /// The records that decide no pair ([`undecided`]), each by its file and path, in the order the stage lists its records; none on a narrowed spec, whose alphabet can lack the pairs a record is for.
    pub undecided: Vec<String>,
}

/// The resolution as the kern lookup's plan reads it (`kern.KernResolution.glyph_sides` and `pairs`): each side's name and face by its index, each glyph's leading and following side, in glyph name order, and each facing pair's sides and value. A glyph's sides are those of the settled cell its glyph draws, of the kern glyph it is, or, for an ss10 copy and then a cosmetic copy, of the cell it copies wherever that cell has a side (a realized overlay source among them); a later entry under one glyph name replaces an earlier one.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct KernSides {
    pub names: Vec<String>,
    /// Whether each side leads.
    pub leading_face: Vec<bool>,
    pub leading: Vec<(String, usize)>,
    pub following: Vec<(String, usize)>,
    /// Each facing pair: its leading side, its following side and its value in pixels.
    pub pairs: Vec<(usize, usize, i64)>,
}

/// What the stage comes to.
pub enum Stage {
    Resolved(Box<Resolved>),
    /// The authoring errors, `(code, message)`, `kern.KernError.issues`.
    Issues(Vec<(String, String)>),
    /// The message of an invariant that fails, `kern.KernInternalError`.
    Internal(String),
}

fn beside_of(table: &Table) -> Beside {
    Beside {
        lists: table.beside.clone(),
    }
}

/// The kern glyph cell `(glyph, #glyph)`.
pub fn kern_glyph_cell(name: &str) -> Cell {
    Cell {
        rune: name.to_owned(),
        stance: KERN_GLYPH_STANCE.to_owned(),
        entry: None,
        exit: None,
        adjustments: Vec::new(),
    }
}

/// The kern request the module docstring's **The request.** describes, with what the stage reads beside it. The kern inventory ([`crate::kern_inventory`]) builds its request here too, with its inventory section.
pub(crate) struct Built {
    pub request: KernRequest,
    /// The overlay source cells realized here, in request order.
    pub realized: Records,
    /// Each ss10 copy's name with its source cell, in the spec's rune order.
    pub sources: Vec<(String, Cell)>,
    /// Each cell's index in the request, counting through the settled cells and then the realized ones.
    pub position: HashMap<Cell, usize>,
}

/// Builds the kern request over the settled cells' glyphs in minting order, each letter's ss10 copy `(rune, copy)` in the spec's rune order and each table configuration's paths and head in table order, as the module docstring's **The request.** says, with `inventory` as its inventory section.
pub(crate) fn kern_request(
    view: View<'_>,
    payload: &KernPayload,
    cells: &Records,
    ss10_copies: &[(String, String)],
    paths: &[TablePaths],
    tables: &[Table],
    inventory: Option<InventoryInput>,
) -> Result<Built, String> {
    let mut position: HashMap<Cell, usize> = HashMap::default();
    for (at, (cell, _)) in cells.iter().enumerate() {
        position.insert(cell.clone(), at);
    }
    let mut sources: Vec<(String, Cell)> = Vec::new();
    for (rune, copy) in ss10_copies {
        sources.push((copy.clone(), isolated_cell(view, rune)?));
    }
    let mut realized: Records = Vec::new();
    for (_, source) in &sources {
        if position.contains_key(source) {
            continue;
        }
        let label = view.label(source)?;
        let plan = resolve_cell(view, source)?;
        let record = realize(view, source, &plan, &label)?;
        position.insert(source.clone(), cells.len() + realized.len());
        realized.push((source.clone(), record));
    }
    let cell_glyph = |(cell, record): &(Cell, GlyphRecord)| CellGlyph {
        cell: cell.clone(),
        record: record.clone(),
    };
    let request = KernRequest {
        kern: payload.clone(),
        cells: cells.iter().map(cell_glyph).collect(),
        realized: realized.iter().map(cell_glyph).collect(),
        tables: paths
            .iter()
            .zip(tables)
            .map(|(paths, table)| TableInput {
                config: table.config.clone(),
                joins: paths.joins.clone(),
                beside: Some(beside_of(table)),
            })
            .collect(),
        ss10: sources
            .iter()
            .map(|(copy, source)| Ss10Copy {
                copy: copy.clone(),
                source: position[source],
            })
            .collect(),
        inventory,
    };
    Ok(Built {
        request,
        realized,
        sources,
        position,
    })
}

/// Runs the stage over the minted glyphs and the tables, as the module docstring says.
pub fn run(
    view: View<'_>,
    index: &SpecIndex,
    payload: &KernPayload,
    minted: &Minted,
    paths: &[TablePaths],
    tables: &[Table],
    joins: &[JoinTable],
) -> Result<Stage, String> {
    let Built {
        request,
        realized,
        sources,
        position,
    } = kern_request(
        view,
        payload,
        &minted.cells,
        &minted.ss10_copies,
        paths,
        tables,
        None,
    )?;
    let collection = Collection::new(index, &request, joins)?;
    let collected = match collection.collect() {
        Ok(collected) => collected,
        Err(message) => return Ok(Stage::Internal(message)),
    };
    let configs = collection.configs();
    let resolution = match kern_pairs::resolve(index, &request, configs, &collected)? {
        Outcome::Issues(issues) => return Ok(Stage::Issues(issues)),
        Outcome::Resolved(resolution) => resolution,
    };
    let records = KernRecords::new(index, &request.kern);
    let answer = kern_pairs::answer(configs, &collected, &resolution, &records);
    let mut cells: Vec<Cell> = minted.cells.iter().map(|(cell, _)| cell.clone()).collect();
    cells.extend(realized.iter().map(|(cell, _)| cell.clone()));
    cells.extend(
        payload
            .kern_glyphs
            .iter()
            .map(|(name, _)| kern_glyph_cell(name)),
    );
    let breaks = BreakList::new(&collected, configs);
    let pairs = &breaks.pairs;
    let member_values: Vec<((usize, usize), i64)> = resolution
        .pairs
        .iter()
        .filter(|pair| pair.by != 0)
        .flat_map(|pair| {
            pair.members
                .iter()
                .map(move |member| (pairs[*member], pair.by))
        })
        .collect();
    let tsv = kern_tsv(&resolution, configs, &records);
    let sides = kern_sides(
        minted,
        &resolution,
        &cells,
        realized.len(),
        &sources,
        &position,
    );
    let classes = classes_text(&sides);
    let undecided = if request.kern.narrowed {
        Vec::new()
    } else {
        undecided(&resolution.pairs, records.classes())
            .into_iter()
            .map(|class| records.decider_text(class, false))
            .collect()
    };
    Ok(Stage::Resolved(Box::new(Resolved {
        realized,
        ss10_sources: sources,
        cells,
        facing_pairs: resolution.pairs.len(),
        tsv,
        classes,
        member_values,
        answer,
        sides,
        undecided,
    })))
}

/// Which of `classes` record classes decide none of `pairs`: every pair such a record matches takes its value from another, since a record that matches no pair at all is `E-KERN-UNMATCHED`. A record a ligature inherits decides the pairs it decides there.
fn undecided(pairs: &[FacingPair], classes: usize) -> Vec<usize> {
    let mut decides = vec![false; classes];
    for (class, _) in pairs.iter().flat_map(|pair| &pair.deciders) {
        decides[*class] = true;
    }
    (0..classes).filter(|class| !decides[*class]).collect()
}

/// `kern.tsv`'s text, as the module docstring says.
fn kern_tsv(resolution: &Resolution, configs: &[String], records: &KernRecords<'_>) -> String {
    let mut out = String::with_capacity(resolution.pairs.len() * 100);
    out.push_str(TSV_COMMENT);
    out.push('\n');
    out.push_str(TSV_COLUMNS);
    out.push('\n');
    for pair in &resolution.pairs {
        let leading = &resolution.sides.sides[pair.leading];
        let following = &resolution.sides.sides[pair.following];
        let deciders: Vec<String> = pair
            .deciders
            .iter()
            .map(|(class, inherited)| records.decider_text(*class, *inherited))
            .collect();
        let reached: Vec<&str> = pair
            .configs
            .iter()
            .map(|config| configs[*config].as_str())
            .filter(|config| *config != EVERY_SET)
            .collect();
        let mixed: Vec<&str> = [leading, following]
            .iter()
            .filter(|side| side.mixed)
            .map(|side| side.facing.word())
            .collect();
        let fields = [
            leading.rune.clone(),
            leading.name(),
            following.rune.clone(),
            following.name(),
            pair.by.to_string(),
            deciders.join(", "),
            reached.join(","),
            mixed.join(","),
        ];
        out.push_str(&fields.join("\t"));
        out.push('\n');
    }
    out
}

/// The resolution's sides as [`KernSides`] gives them. `realized` counts the realized cells, which name no glyph of their own.
fn kern_sides(
    minted: &Minted,
    resolution: &Resolution,
    cells: &[Cell],
    realized: usize,
    sources: &[(String, Cell)],
    position: &HashMap<Cell, usize>,
) -> KernSides {
    let settled = minted.cells.len();
    let glyph_name = |cell: usize| -> Option<&str> {
        if cell < settled {
            Some(&minted.cells[cell].1.name)
        } else if cell >= settled + realized {
            Some(&cells[cell].rune)
        } else {
            None
        }
    };
    let copies: Vec<(&str, usize)> = sources
        .iter()
        .chain(&minted.cosmetic_sources)
        .map(|(copy, source)| (copy.as_str(), position[source]))
        .collect();
    let face = |list: &[(usize, usize)]| -> Vec<(String, usize)> {
        let of: HashMap<usize, usize> = list.iter().copied().collect();
        let mut named: BTreeMap<&str, usize> = BTreeMap::new();
        for (cell, side) in list {
            if let Some(name) = glyph_name(*cell) {
                named.insert(name, *side);
            }
        }
        for (copy, source) in &copies {
            if let Some(side) = of.get(source) {
                named.insert(copy, *side);
            }
        }
        named
            .into_iter()
            .map(|(name, side)| (name.to_owned(), side))
            .collect()
    };
    KernSides {
        names: resolution.sides.sides.iter().map(Side::name).collect(),
        leading_face: resolution
            .sides
            .sides
            .iter()
            .map(|side| side.facing == Facing::Leading)
            .collect(),
        leading: face(&resolution.sides.leading),
        following: face(&resolution.sides.following),
        pairs: resolution
            .pairs
            .iter()
            .map(|pair| (pair.leading, pair.following, pair.by))
            .collect(),
    }
}

/// `kern-classes.json`'s text, as the module docstring says.
fn classes_text(sides: &KernSides) -> String {
    let face = |list: &[(String, usize)]| -> Json {
        Json::Object(
            list.iter()
                .map(|(name, side)| (name.clone(), Json::str(&sides.names[*side])))
                .collect(),
        )
    };
    let values: Vec<Json> = sides
        .pairs
        .iter()
        .map(|(leading, following, by)| {
            Json::List(vec![
                Json::str(&sides.names[*leading]),
                Json::str(&sides.names[*following]),
                Json::Int(*by),
            ])
        })
        .collect();
    let document = Json::Object(vec![
        ("format".to_owned(), Json::str(CLASSES_FORMAT)),
        ("leading".to_owned(), face(&sides.leading)),
        ("following".to_owned(), face(&sides.following)),
        ("values".to_owned(), Json::List(values)),
    ]);
    let mut text = indented(&document, 1);
    text.push('\n');
    text
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A record decides a pair whether it does so alone, beside another that asks for the same value, or through a ligature that inherits it; the rest decide none.
    #[test]
    fn a_record_no_pair_takes_its_value_from_is_undecided() {
        let pair = |deciders: &[(usize, bool)]| FacingPair {
            leading: 0,
            following: 1,
            by: -1,
            deciders: deciders.to_vec(),
            configs: vec![0],
            members: vec![0],
        };
        let pairs = [
            pair(&[(1, false), (3, false)]),
            pair(&[]),
            pair(&[(4, true)]),
        ];
        assert_eq!(undecided(&pairs, 6), [0, 2, 5]);
        assert!(undecided(&[], 0).is_empty());
    }
}
