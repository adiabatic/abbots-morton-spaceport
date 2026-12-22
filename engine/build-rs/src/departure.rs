//! Departure Mono (`reference/DepartureMono-Regular.otf`) as Mono takes it: its glyphs, sampled onto the pixel grid ([`sample`]), its code points, and its GDEF, GSUB and GPOS with every glyph id remapped from Departure Mono's glyph order to Mono's, glyph name by glyph name, with the names their features are labeled by. [`crate::assembly`] draws the glyphs and [`crate::compile`] writes the tables.
//!
//! # The glyphs
//!
//! read-fonts reads the font's `CFF `: the glyph names from its charset, and each glyph but `.notdef` drawn through its charstring evaluator into contours, a contour a move and the lines after it, as fontTools' recording pen and `extract_contours` give them (a curve is passed over, as there). Each glyph is sampled on the 50-unit grid ([`PIXEL`]) over the seven cells of its advance: a cell is filled when its center lies inside an odd number of contours (even-odd ray casting, `point_in_polygon`), and the four points a quarter pixel in from its center must agree with the center, or the glyph is off the grid and refused by name and cell; so is a contour point left of -1 or right of 351. The filled cells give the glyph's rows, top first, its `y_offset` (the bottom row's pixel row) and an advance of seven pixels; a glyph with no filled cell has no rows. The compile refuses a `pixel_size` other than the grid's, since the outlines, the advance and the anchors are read in its units. A glyph GDEF classes as a mark (class 3) is a mark. Its code points are those of the best cmap subtable as fontTools picks one (`getBestCmap`: (3, 10), then (0, 6), (0, 4), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0)), a glyph mapped from several taking the highest.
//!
//! # The remap
//!
//! read-fonts reads the three tables and write-fonts holds them as owned tables, in which each glyph id is replaced by the id of the glyph of the same name in Mono's glyph order (`.notdef` 0), and each Coverage is written over its glyphs in ascending order, the arrays it indexes (substitutes, alternate and ligature sets, rule sets, mark and base records) taken into the same order, in the format fontTools writes ([`crate::pack_gsub::coverage`]); a ClassDef is written over its glyphs' classes the same way ([`crate::pack_gsub::class_def`]), and a single substitution in format 1 when one delta maps every glyph, as fontTools picks. Everything else is kept as Departure Mono holds it: the script, language-system and feature records, every lookup's type, flag and mark filtering set in order, each subtable's place, the order of the ligatures in a set and of the rules in a rule set, the mark classes and every anchor. Each Coverage is in Mono's glyph order, as the OpenType Sanitizer requires. `usMaxContext` is what the remapped tables give ([`crate::layout::max_context`]).
//!
//! A stylistic set's parameters name a name ID, the label an app shows for the set, which is a record of the font's `name` table and not of the layout. The remap reads the IDs from the parameters it keeps and gives each one's US English Windows string from Departure Mono's `name` table with the layout ([`Layout::names`]), which [`crate::font_tables`] writes into Mono's `name` table under the same ID. An ID Departure Mono has no such name for is refused here, and one that Mono's own names take or that OpenType reserves is refused there.
//!
//! # Holding the remap to its source
//!
//! write-fonts' conversion of a read table into owned tables reads an offset that does not read as an empty table, so the remap does not rest on it. Each of the three tables the font's directory holds is first read on its own, glyph by glyph, through read-fonts' readers ([`normal`]): its script, language-system and feature records (a feature's parameters a stylistic set's alone), and every lookup's type, flag, mark filtering set and subtables, each subtable as the glyph names its Coverage covers in coverage order, each with what it maps to (substitutes, alternates, ligatures, rules and their lookup records, mark classes and anchors, base and mark-2 anchors), and GDEF's glyph classes and mark glyph sets. A table that does not read whole is refused by the part that does not, as Departure Mono's: a table the directory names at bytes past the file's end or that does not read, a version other than 1.0 or 1.1 or one with feature variations, an offset past the table's end, a lookup type or subtable format the remap does not handle, a Coverage past format 2 or whose ranges do not number its glyphs in order, a record count other than its Coverage's, a glyph covered twice, a ligature of no component, a mark whose class is not below its subtable's mark class count, a chained rule of no input glyph or with a lookup record past its input, a feature index (a required feature's among them) not below the table's feature count, a lookup index (a feature's or a lookup record's) not below its lookup count, and any other GDEF part. Then what the remap wrote is read back the same way under Mono's glyph names and refused unless it holds exactly what the source holds, by glyph name, with one line naming the table and the first lookup or subtable that differs; a written table that does not read back is refused as the remap's, a defect in the remap or in a part of the source this reading does not check. The reading holds the source to what the remap needs, not to every rule of the format: a ligature's component count raised by one, say, reads as a ligature of the glyph after it, and is taken as written.
//!
//! It handles exactly what Departure Mono holds, and refuses anything else by the table, the lookup and what it holds, so a release of Departure Mono with a lookup of another kind fails loudly: GSUB lookups of single substitution (formats 1 and 2), alternate substitution, ligature substitution and chained-context substitution (formats 1 and 3), all format 1 but where given; GPOS lookups of mark-to-base and mark-to-mark attachment, format 1; GDEF's glyph class definitions and mark glyph sets. It refuses a Coverage past format 2, one whose ranges do not number its glyphs in order, a Coverage that holds a glyph twice, an array that is not as long as the Coverage it follows, a ClassDef past format 2, any other GDEF part (attachment points, ligature carets, mark attachment classes, a variation store) and a glyph Mono's glyph order lacks.

use std::collections::{BTreeMap, BTreeSet, HashMap};

use read_fonts::ps::cff::CffFontRef;
use read_fonts::ps::charstring::CommandSink;
use read_fonts::tables::cmap::PlatformId;
use read_fonts::types::{Fixed, GlyphId};
use read_fonts::{FontRead, FontRef, TableProvider};
use write_fonts::from_obj::ToOwnedTable;
use write_fonts::tables::gdef::{Gdef, MarkGlyphSets};
use write_fonts::tables::gpos::{
    BaseArray, Gpos, Mark2Array, MarkArray, MarkBasePos, MarkBasePosFormat1, MarkMarkPos,
    MarkMarkPosFormat1, PositionLookup,
};
use write_fonts::tables::gsub::{
    AlternateSubst, AlternateSubstFormat1, Gsub, LigatureSet, LigatureSubst, LigatureSubstFormat1,
    SingleSubst, SubstitutionChainContext, SubstitutionLookup,
};
use write_fonts::tables::layout::{
    ChainedSequenceContext, ChainedSequenceContextFormat1, ChainedSequenceContextFormat3,
    ChainedSequenceRule, ChainedSequenceRuleSet, ClassDef, CoverageTable,
};
use write_fonts::types::{GlyphId16, Tag};

use crate::font_tables::{Layout, declared};
use crate::pack_gsub;

/// A pixel of Departure Mono's grid in font units.
pub const PIXEL: i64 = 50;
/// The cells of a Departure Mono glyph's advance.
pub const CELLS: i64 = 7;
/// The advance's width in font units, past which a contour point lies outside it.
const CELL_WIDTH: f64 = (CELLS * PIXEL) as f64;
/// fontTools' `getBestCmap` preference, platform and encoding.
const CMAP_PREFERENCES: [(u16, u16); 8] = [
    (3, 10),
    (0, 6),
    (0, 4),
    (3, 1),
    (0, 3),
    (0, 2),
    (0, 1),
    (0, 0),
];

/// One Departure Mono glyph as Mono draws it: its rows, top first (none for a glyph with no ink), its `y_offset`, and whether GDEF classes it as a mark.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Drawing {
    pub rows: Vec<String>,
    pub y_offset: i64,
    pub is_mark: bool,
}

/// Departure Mono as read: its glyph names in glyph order, each glyph but `.notdef` drawn, the code point of each glyph the best cmap maps, and the font's bytes, which [`Departure::layout`] reads the layout tables from.
pub struct Departure {
    pub names: Vec<String>,
    pub glyphs: Vec<(String, Drawing)>,
    pub codepoints: Vec<(String, u32)>,
    data: Vec<u8>,
}

/// The contours a charstring draws, each the points of its moves and lines in order.
#[derive(Default)]
struct Contours {
    done: Vec<Vec<(f64, f64)>>,
    current: Vec<(f64, f64)>,
}

impl CommandSink for Contours {
    fn move_to(&mut self, x: Fixed, y: Fixed) {
        if !self.current.is_empty() {
            self.done.push(std::mem::take(&mut self.current));
        }
        self.current = vec![(x.to_f64(), y.to_f64())];
    }

    fn line_to(&mut self, x: Fixed, y: Fixed) {
        self.current.push((x.to_f64(), y.to_f64()));
    }

    fn curve_to(&mut self, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed) {}

    fn close(&mut self) {
        if !self.current.is_empty() {
            self.done.push(std::mem::take(&mut self.current));
        }
    }
}

/// Whether a ray from the point crosses the polygon's edges an odd number of times.
fn point_in_polygon(x: f64, y: f64, polygon: &[(f64, f64)]) -> bool {
    let mut inside = false;
    let mut j = polygon.len().wrapping_sub(1);
    for (i, &(xi, yi)) in polygon.iter().enumerate() {
        let (xj, yj) = polygon[j];
        if ((yi > y) != (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi) + xi) {
            inside = !inside;
        }
        j = i;
    }
    inside
}

fn inked(contours: &[Vec<(f64, f64)>], x: i64, y: i64) -> bool {
    contours
        .iter()
        .filter(|contour| point_in_polygon(x as f64, y as f64, contour))
        .count()
        % 2
        == 1
}

/// Python's `repr` of a bool.
fn python_bool(value: bool) -> &'static str {
    if value { "True" } else { "False" }
}

/// The glyph's rows and `y_offset` sampled on the grid of `pixel` units (the module docs).
fn sample(
    name: &str,
    contours: &[Vec<(f64, f64)>],
    pixel: i64,
) -> Result<(Vec<String>, i64), String> {
    if contours.is_empty() {
        return Ok((Vec::new(), 0));
    }
    for &(x, _) in contours.iter().flatten() {
        if x < -1.0 || x > CELL_WIDTH + 1.0 {
            return Err(format!(
                "{name}: contour point x={} falls outside the {CELLS}-cell width [0, {}]",
                python_number(x),
                CELLS * PIXEL
            ));
        }
    }
    let ys = contours.iter().flatten().map(|point| point.1);
    let low = ys.clone().fold(f64::INFINITY, f64::min);
    let high = ys.fold(f64::NEG_INFINITY, f64::max);
    let pixel_f = pixel as f64;
    let k_low = (low / pixel_f).floor() as i64 - 1;
    let k_high = (high / pixel_f).floor() as i64 + 1;
    let inset = pixel.div_euclid(4);
    let mut filled: Vec<(i64, i64)> = Vec::new();
    for k in k_low..=k_high {
        let cy = k * pixel + pixel.div_euclid(2);
        for column in 0..CELLS {
            let cx = column * pixel + pixel.div_euclid(2);
            let center = inked(contours, cx, cy);
            let corners = [
                inked(contours, cx - inset, cy - inset),
                inked(contours, cx + inset, cy - inset),
                inked(contours, cx - inset, cy + inset),
                inked(contours, cx + inset, cy + inset),
            ];
            if corners.iter().any(|corner| *corner != center) {
                let shown: Vec<&str> = corners.iter().map(|corner| python_bool(*corner)).collect();
                return Err(format!(
                    "{name}: cell (col={column}, k={k}) is not grid-aligned; center={}, corners=[{}]",
                    python_bool(center),
                    shown.join(", ")
                ));
            }
            if center {
                filled.push((column, k));
            }
        }
    }
    let (Some(min_k), Some(max_k)) = (
        filled.iter().map(|cell| cell.1).min(),
        filled.iter().map(|cell| cell.1).max(),
    ) else {
        return Ok((Vec::new(), 0));
    };
    let rows = (min_k..=max_k)
        .rev()
        .map(|k| {
            (0..CELLS)
                .map(|column| {
                    if filled.contains(&(column, k)) {
                        '#'
                    } else {
                        ' '
                    }
                })
                .collect()
        })
        .collect();
    Ok((rows, min_k))
}

/// A coordinate as Python writes the number fontTools reads from a charstring: an integer as an integer, and any other value as its shortest round trip.
fn python_number(value: f64) -> String {
    if value.fract() == 0.0 && value.abs() < 1e15 {
        format!("{}", value as i64)
    } else {
        format!("{value}")
    }
}

/// Reads Departure Mono from `path` for a font whose pixels are `pixel` units, which must be [`PIXEL`] (the module docs' first section).
pub fn read(path: &str, pixel: i64) -> Result<Departure, String> {
    if pixel != PIXEL {
        return Err(format!(
            "`metadata.pixel_size` is {pixel}, and Mono bundles Departure Mono's glyphs and layout, which are drawn on a grid of {PIXEL} units"
        ));
    }
    let data = std::fs::read(path).map_err(|error| format!("{path}: {error}"))?;
    let at = |error: &dyn std::fmt::Display| format!("{path}: {error}");
    let font = FontRef::new(&data).map_err(|error| at(&error))?;
    let cff_data = font
        .table_data(Tag::new(b"CFF "))
        .ok_or_else(|| format!("{path}: the font has no `CFF ` table"))?;
    let cff = CffFontRef::new_cff(cff_data.as_bytes(), 0, None)
        .map_err(|error| format!("{path}: CFF: {error:?}"))?;
    let names = crate::font_names::glyph_names(&font).map_err(|error| at(&error))?;
    let marks: Vec<u16> = match declared(&font, Tag::new(b"GDEF")).map_err(|error| at(&error))? {
        Some(_) => match font
            .gdef()
            .map_err(|error| format!("{path}: GDEF: {error}"))?
            .glyph_class_def()
        {
            Some(Ok(class_def)) => class_def
                .iter()
                .filter(|(_, class)| *class == 3)
                .map(|(gid, _)| gid.to_u32() as u16)
                .collect(),
            Some(Err(error)) => return Err(format!("{path}: GDEF: {error}")),
            None => Vec::new(),
        },
        None => Vec::new(),
    };
    let subfont = cff
        .subfont(0, &[])
        .map_err(|error| format!("{path}: CFF: {error:?}"))?;
    let mut glyphs = Vec::with_capacity(names.len());
    for (gid, name) in names.iter().enumerate() {
        if name == ".notdef" {
            continue;
        }
        let mut contours = Contours::default();
        cff.evaluate_charstring(&subfont, GlyphId::new(gid as u32), &[], &mut contours)
            .map_err(|error| format!("{path}: CFF: glyph {name}: {error:?}"))?;
        let (rows, y_offset) = sample(name, &contours.done, pixel)?;
        glyphs.push((
            name.clone(),
            Drawing {
                rows,
                y_offset,
                is_mark: marks.contains(&(gid as u16)),
            },
        ));
    }
    let cmap = font.cmap().map_err(|error| at(&error))?;
    let records = cmap.encoding_records();
    let best = CMAP_PREFERENCES.iter().find_map(|&(platform, encoding)| {
        records.iter().find(|record| {
            record.platform_id() == PlatformId::new(platform) && record.encoding_id() == encoding
        })
    });
    let mut by_name: BTreeMap<u32, String> = BTreeMap::new();
    if let Some(record) = best {
        let subtable = record
            .subtable(cmap.offset_data())
            .map_err(|error| format!("{path}: cmap: {error}"))?;
        for (codepoint, gid) in subtable.iter() {
            let name = names
                .get(gid.to_u32() as usize)
                .ok_or_else(|| format!("{path}: cmap maps U+{codepoint:04X} to no glyph"))?;
            by_name.insert(codepoint, name.clone());
        }
    }
    let mut codepoints: Vec<(String, u32)> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    for (codepoint, name) in by_name {
        match index.get(&name) {
            Some(&at) => codepoints[at].1 = codepoint,
            None => {
                index.insert(name.clone(), codepoints.len());
                codepoints.push((name, codepoint));
            }
        }
    }
    Ok(Departure {
        names,
        glyphs,
        codepoints,
        data,
    })
}

/// Departure Mono's glyph ids in Mono's glyph order.
pub struct Remap<'a> {
    ids: Vec<u16>,
    names: &'a [String],
}

type Refusal = String;

fn coverage_glyphs(table: &CoverageTable, what: &str) -> Result<Vec<u16>, Refusal> {
    match table {
        CoverageTable::Format1(table) => {
            Ok(table.glyph_array.iter().map(|gid| gid.to_u16()).collect())
        }
        CoverageTable::Format2(table) => {
            let mut ranges: Vec<_> = table.range_records.iter().collect();
            ranges.sort_by_key(|range| range.start_coverage_index);
            let mut glyphs = Vec::new();
            for range in ranges {
                if usize::from(range.start_coverage_index) != glyphs.len()
                    || range.end_glyph_id < range.start_glyph_id
                {
                    return Err(format!(
                        "{what} holds a format-2 Coverage whose ranges do not number its glyphs in order"
                    ));
                }
                glyphs.extend(range.start_glyph_id.to_u16()..=range.end_glyph_id.to_u16());
            }
            Ok(glyphs)
        }
        _ => Err(format!("{what} holds a Coverage past format 2")),
    }
}

/// The glyph ids of a ClassDef's classed glyphs with their classes.
fn class_entries(table: &ClassDef, what: &str) -> Result<Vec<(u16, u16)>, Refusal> {
    match table {
        ClassDef::Format1(table) => Ok(table
            .class_value_array
            .iter()
            .enumerate()
            .map(|(at, class)| (table.start_glyph_id.to_u16() + at as u16, *class))
            .collect()),
        ClassDef::Format2(table) => Ok(table
            .class_range_records
            .iter()
            .flat_map(|range| {
                (range.start_glyph_id.to_u16()..=range.end_glyph_id.to_u16())
                    .map(move |gid| (gid, range.class))
            })
            .collect()),
        _ => Err(format!("{what} holds a ClassDef past format 2")),
    }
}

impl<'a> Remap<'a> {
    /// The remap of the glyphs `names` (Departure Mono's order) into Mono's glyph order `order`; a glyph Mono lacks is refused.
    pub fn new(names: &'a [String], order: &[&str]) -> Result<Self, Refusal> {
        let mono: HashMap<&str, u16> = order
            .iter()
            .enumerate()
            .map(|(id, name)| (*name, id as u16))
            .collect();
        let ids = names
            .iter()
            .map(|name| {
                mono.get(name.as_str()).copied().ok_or_else(|| {
                    format!("Departure Mono's glyph {name} is not in Mono's glyph order")
                })
            })
            .collect::<Result<_, _>>()?;
        Ok(Remap { ids, names })
    }

    fn glyph(&self, old: u16, what: &str) -> Result<u16, Refusal> {
        self.ids
            .get(usize::from(old))
            .copied()
            .ok_or_else(|| format!("{what} names glyph {old}, past Departure Mono's glyphs"))
    }

    fn glyph_id(&self, old: GlyphId16, what: &str) -> Result<GlyphId16, Refusal> {
        self.glyph(old.to_u16(), what).map(GlyphId16::new)
    }

    fn glyph_ids(&self, olds: &[GlyphId16], what: &str) -> Result<Vec<GlyphId16>, Refusal> {
        olds.iter().map(|old| self.glyph_id(*old, what)).collect()
    }

    /// A Coverage's glyphs remapped and sorted, with what each indexes, `items` in coverage order, taken into the same order.
    fn indexed<T>(
        &self,
        coverage: &CoverageTable,
        items: Vec<T>,
        what: &str,
    ) -> Result<(CoverageTable, Vec<T>), Refusal> {
        let glyphs = coverage_glyphs(coverage, what)?;
        if glyphs.len() != items.len() {
            return Err(format!(
                "{what} holds {} records for a Coverage of {} glyphs",
                items.len(),
                glyphs.len()
            ));
        }
        let mut entries: Vec<(u16, T)> = glyphs
            .iter()
            .map(|glyph| self.glyph(*glyph, what))
            .zip(items)
            .map(|(glyph, item)| glyph.map(|glyph| (glyph, item)))
            .collect::<Result<_, _>>()?;
        entries.sort_by_key(|entry| entry.0);
        if let Some(pair) = entries.windows(2).find(|pair| pair[0].0 == pair[1].0) {
            return Err(format!(
                "{what} covers {} twice",
                self.names
                    .get(self.ids.iter().position(|id| *id == pair[0].0).unwrap_or(0))
                    .map_or("a glyph", String::as_str)
            ));
        }
        let (sorted, items): (Vec<u16>, Vec<T>) = entries.into_iter().unzip();
        Ok((pack_gsub::coverage(&sorted), items))
    }

    /// A Coverage whose order indexes nothing, remapped and sorted.
    fn coverage(&self, coverage: &CoverageTable, what: &str) -> Result<CoverageTable, Refusal> {
        let count = coverage_glyphs(coverage, what)?.len();
        Ok(self.indexed(coverage, vec![(); count], what)?.0)
    }

    fn class_def(&self, class_def: &ClassDef, what: &str) -> Result<ClassDef, Refusal> {
        let mut classes: BTreeMap<u16, u16> = BTreeMap::new();
        for (glyph, class) in class_entries(class_def, what)? {
            if class != 0 {
                classes.insert(self.glyph(glyph, what)?, class);
            }
        }
        Ok(pack_gsub::class_def(&classes, false))
    }

    fn single(&self, table: &SingleSubst, what: &str) -> Result<SingleSubst, Refusal> {
        let (coverage, substitutes): (&CoverageTable, Vec<u16>) = match table {
            SingleSubst::Format1(table) => {
                let glyphs = coverage_glyphs(&table.coverage, what)?;
                let delta = table.delta_glyph_id as u16;
                (
                    &table.coverage,
                    glyphs
                        .iter()
                        .map(|glyph| glyph.wrapping_add(delta))
                        .collect(),
                )
            }
            SingleSubst::Format2(table) => (
                &table.coverage,
                table
                    .substitute_glyph_ids
                    .iter()
                    .map(|gid| gid.to_u16())
                    .collect(),
            ),
            _ => return Err(format!("{what} is a single substitution past format 2")),
        };
        let substitutes = substitutes
            .iter()
            .map(|glyph| self.glyph(*glyph, what))
            .collect::<Result<Vec<_>, _>>()?;
        let (coverage, substitutes) = self.indexed(coverage, substitutes, what)?;
        let targets = match &coverage {
            CoverageTable::Format1(table) => {
                table.glyph_array.iter().map(|gid| gid.to_u16()).collect()
            }
            other => coverage_glyphs(other, what)?,
        };
        let deltas: Vec<u16> = targets
            .iter()
            .zip(&substitutes)
            .map(|(target, substitute)| substitute.wrapping_sub(*target))
            .collect();
        Ok(match deltas.first() {
            Some(first) if deltas.iter().all(|delta| delta == first) => {
                SingleSubst::format_1(coverage, *first as i16)
            }
            _ => SingleSubst::format_2(
                coverage,
                substitutes.into_iter().map(GlyphId16::new).collect(),
            ),
        })
    }

    fn alternate(&self, table: &AlternateSubst, what: &str) -> Result<AlternateSubst, Refusal> {
        let AlternateSubst::Format1(AlternateSubstFormat1 {
            coverage,
            alternate_sets,
        }) = table
        else {
            return Err(format!("{what} is an alternate substitution past format 1"));
        };
        let sets = alternate_sets
            .iter()
            .map(|set| {
                self.glyph_ids(&set.alternate_glyph_ids, what)
                    .map(write_fonts::tables::gsub::AlternateSet::new)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let (coverage, sets) = self.indexed(coverage, sets, what)?;
        Ok(AlternateSubst::format_1(coverage, sets))
    }

    fn ligature(&self, table: &LigatureSubst, what: &str) -> Result<LigatureSubst, Refusal> {
        let LigatureSubst::Format1(LigatureSubstFormat1 {
            coverage,
            ligature_sets,
        }) = table
        else {
            return Err(format!("{what} is a ligature substitution past format 1"));
        };
        let sets = ligature_sets
            .iter()
            .map(|set| {
                set.ligatures
                    .iter()
                    .map(|ligature| {
                        Ok(write_fonts::tables::gsub::Ligature::new(
                            self.glyph_id(ligature.ligature_glyph, what)?,
                            self.glyph_ids(&ligature.component_glyph_ids, what)?,
                        ))
                    })
                    .collect::<Result<Vec<_>, Refusal>>()
                    .map(LigatureSet::new)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let (coverage, sets) = self.indexed(coverage, sets, what)?;
        Ok(LigatureSubst::format_1(coverage, sets))
    }

    fn chain(
        &self,
        table: &ChainedSequenceContext,
        what: &str,
    ) -> Result<ChainedSequenceContext, Refusal> {
        match table {
            ChainedSequenceContext::Format1(ChainedSequenceContextFormat1 {
                coverage,
                chained_seq_rule_sets,
            }) => {
                let sets = chained_seq_rule_sets
                    .iter()
                    .map(|set| {
                        set.as_ref()
                            .map(|set| {
                                set.chained_seq_rules
                                    .iter()
                                    .map(|rule| {
                                        Ok(ChainedSequenceRule::new(
                                            self.glyph_ids(&rule.backtrack_sequence, what)?,
                                            self.glyph_ids(&rule.input_sequence, what)?,
                                            self.glyph_ids(&rule.lookahead_sequence, what)?,
                                            rule.seq_lookup_records.clone(),
                                        ))
                                    })
                                    .collect::<Result<Vec<_>, Refusal>>()
                                    .map(ChainedSequenceRuleSet::new)
                            })
                            .transpose()
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                let (coverage, sets) = self.indexed(coverage, sets, what)?;
                Ok(ChainedSequenceContext::format_1(coverage, sets))
            }
            ChainedSequenceContext::Format3(ChainedSequenceContextFormat3 {
                backtrack_coverages,
                input_coverages,
                lookahead_coverages,
                seq_lookup_records,
            }) => {
                let coverages = |coverages: &[write_fonts::OffsetMarker<CoverageTable>]| {
                    coverages
                        .iter()
                        .map(|coverage| self.coverage(coverage, what))
                        .collect::<Result<Vec<_>, _>>()
                };
                Ok(ChainedSequenceContext::format_3(
                    coverages(backtrack_coverages)?,
                    coverages(input_coverages)?,
                    coverages(lookahead_coverages)?,
                    seq_lookup_records.clone(),
                ))
            }
            _ => Err(format!(
                "{what} is a chained-context substitution of format 2 or past 3"
            )),
        }
    }

    fn mark_array(
        &self,
        coverage: &CoverageTable,
        array: &MarkArray,
        what: &str,
    ) -> Result<(CoverageTable, MarkArray), Refusal> {
        let records: Vec<_> = array.mark_records.to_vec();
        let (coverage, records) = self.indexed(coverage, records, what)?;
        Ok((
            coverage,
            MarkArray {
                mark_records: records,
            },
        ))
    }

    fn mark_base(&self, table: &MarkBasePos, what: &str) -> Result<MarkBasePos, Refusal> {
        let MarkBasePos::Format1(MarkBasePosFormat1 {
            mark_coverage,
            base_coverage,
            mark_array,
            base_array,
        }) = table
        else {
            return Err(format!("{what} is a mark-to-base attachment past format 1"));
        };
        let (mark_coverage, mark_array) = self.mark_array(mark_coverage, mark_array, what)?;
        let (base_coverage, base_records) =
            self.indexed(base_coverage, base_array.base_records.to_vec(), what)?;
        Ok(MarkBasePos::Format1(MarkBasePosFormat1 {
            mark_coverage: mark_coverage.into(),
            base_coverage: base_coverage.into(),
            mark_array: mark_array.into(),
            base_array: BaseArray { base_records }.into(),
        }))
    }

    fn mark_mark(&self, table: &MarkMarkPos, what: &str) -> Result<MarkMarkPos, Refusal> {
        let MarkMarkPos::Format1(MarkMarkPosFormat1 {
            mark1_coverage,
            mark2_coverage,
            mark1_array,
            mark2_array,
        }) = table
        else {
            return Err(format!("{what} is a mark-to-mark attachment past format 1"));
        };
        let (mark1_coverage, mark1_array) = self.mark_array(mark1_coverage, mark1_array, what)?;
        let (mark2_coverage, mark2_records) =
            self.indexed(mark2_coverage, mark2_array.mark2_records.to_vec(), what)?;
        Ok(MarkMarkPos::Format1(MarkMarkPosFormat1 {
            mark1_coverage: mark1_coverage.into(),
            mark2_coverage: mark2_coverage.into(),
            mark1_array: mark1_array.into(),
            mark2_array: Mark2Array { mark2_records }.into(),
        }))
    }

    /// GDEF with its glyph classes and mark glyph sets remapped.
    pub fn gdef(&self, gdef: &Gdef) -> Result<Gdef, Refusal> {
        let what = "Departure Mono's GDEF";
        if gdef.attach_list.as_ref().is_some()
            || gdef.lig_caret_list.as_ref().is_some()
            || gdef.mark_attach_class_def.as_ref().is_some()
            || gdef.item_var_store.as_ref().is_some()
            || gdef.glyph_class_def2.as_ref().is_some()
            || gdef.attach_list2.as_ref().is_some()
            || gdef.lig_caret_list2.as_ref().is_some()
            || gdef.mark_attach_class_def2.as_ref().is_some()
            || gdef.mark_glyph_sets_def2.as_ref().is_some()
        {
            return Err(format!(
                "{what} holds attachment points, ligature carets, mark attachment classes or a variation store, which the Mono remap does not handle"
            ));
        }
        let mut out = gdef.clone();
        out.glyph_class_def = gdef
            .glyph_class_def
            .as_ref()
            .map(|class_def| self.class_def(class_def, &format!("{what}'s glyph classes")))
            .transpose()?
            .into();
        out.mark_glyph_sets_def = gdef
            .mark_glyph_sets_def
            .as_ref()
            .map(|sets| {
                sets.coverages
                    .iter()
                    .enumerate()
                    .map(|(at, coverage)| {
                        self.coverage(coverage, &format!("{what}'s mark glyph set {at}"))
                    })
                    .collect::<Result<Vec<_>, _>>()
                    .map(MarkGlyphSets::new)
            })
            .transpose()?
            .into();
        Ok(out)
    }

    /// GSUB with every lookup's subtables remapped.
    pub fn gsub(&self, gsub: &Gsub) -> Result<Gsub, Refusal> {
        let mut out = gsub.clone();
        let Some(list) = out.lookup_list.as_mut() else {
            return Ok(out);
        };
        for (index, lookup) in list.lookups.iter_mut().enumerate() {
            let what = |at: usize| format!("Departure Mono's GSUB lookup {index} subtable {at}");
            match &mut **lookup {
                SubstitutionLookup::Single(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable = self.single(subtable, &what(at))?;
                    }
                }
                SubstitutionLookup::Alternate(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable = self.alternate(subtable, &what(at))?;
                    }
                }
                SubstitutionLookup::Ligature(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable = self.ligature(subtable, &what(at))?;
                    }
                }
                SubstitutionLookup::ChainContextual(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable =
                            SubstitutionChainContext::from(self.chain(subtable, &what(at))?);
                    }
                }
                other => {
                    return Err(format!(
                        "Departure Mono's GSUB lookup {index} is of type {}, which the Mono remap does not handle",
                        gsub_type(other)
                    ));
                }
            }
        }
        Ok(out)
    }

    /// GPOS with every lookup's subtables remapped.
    pub fn gpos(&self, gpos: &Gpos) -> Result<Gpos, Refusal> {
        let mut out = gpos.clone();
        let Some(list) = out.lookup_list.as_mut() else {
            return Ok(out);
        };
        for (index, lookup) in list.lookups.iter_mut().enumerate() {
            let what = |at: usize| format!("Departure Mono's GPOS lookup {index} subtable {at}");
            match &mut **lookup {
                PositionLookup::MarkToBase(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable = self.mark_base(subtable, &what(at))?;
                    }
                }
                PositionLookup::MarkToMark(lookup) => {
                    for (at, subtable) in lookup.subtables.iter_mut().enumerate() {
                        **subtable = self.mark_mark(subtable, &what(at))?;
                    }
                }
                other => {
                    return Err(format!(
                        "Departure Mono's GPOS lookup {index} is of type {}, which the Mono remap does not handle",
                        gpos_type(other)
                    ));
                }
            }
        }
        Ok(out)
    }
}

fn gsub_type(lookup: &SubstitutionLookup) -> u16 {
    match lookup {
        SubstitutionLookup::Single(_) => 1,
        SubstitutionLookup::Multiple(_) => 2,
        SubstitutionLookup::Alternate(_) => 3,
        SubstitutionLookup::Ligature(_) => 4,
        SubstitutionLookup::Contextual(_) => 5,
        SubstitutionLookup::ChainContextual(_) => 6,
        SubstitutionLookup::Extension(_) => 7,
        SubstitutionLookup::Reverse(_) => 8,
    }
}

fn gpos_type(lookup: &PositionLookup) -> u16 {
    match lookup {
        PositionLookup::Single(_) => 1,
        PositionLookup::Pair(_) => 2,
        PositionLookup::Cursive(_) => 3,
        PositionLookup::MarkToBase(_) => 4,
        PositionLookup::MarkToLig(_) => 5,
        PositionLookup::MarkToMark(_) => 6,
        PositionLookup::Contextual(_) => 7,
        PositionLookup::ChainContextual(_) => 8,
        PositionLookup::Extension(_) => 9,
    }
}

/// The first part where two by-name readings of a layout table differ, for the one line that refuses them.
fn first_difference(written: &normal::Layout, held: &normal::Layout) -> String {
    if written.scripts != held.scripts {
        return "its script and language-system records".to_owned();
    }
    if written.features != held.features {
        return "its feature records".to_owned();
    }
    if written.lookups.len() != held.lookups.len() {
        return format!(
            "{} lookups where Departure Mono's holds {}",
            written.lookups.len(),
            held.lookups.len()
        );
    }
    for (index, (one, other)) in written.lookups.iter().zip(&held.lookups).enumerate() {
        if (one.kind, one.flag, one.filter, one.subtables.len())
            != (other.kind, other.flag, other.filter, other.subtables.len())
        {
            return format!("lookup {index}'s type, flag, mark filtering set or subtable count");
        }
        if let Some(at) = one
            .subtables
            .iter()
            .zip(&other.subtables)
            .position(|(a, b)| a != b)
        {
            return format!("lookup {index} subtable {at}'s glyphs and records");
        }
    }
    "nothing".to_owned()
}

/// Departure Mono's names under the IDs `labeled`, which its features' parameters refer to, each as its Windows Unicode record in US English gives it, or an error for an ID with no such record.
fn labels(font: &FontRef<'_>, labeled: &BTreeSet<u16>) -> Result<Vec<(u16, String)>, String> {
    if labeled.is_empty() {
        return Ok(Vec::new());
    }
    let table = font
        .name()
        .map_err(|error| format!("Departure Mono: name: {error}"))?;
    labeled
        .iter()
        .map(|id| {
            let record = table
                .name_record()
                .iter()
                .find(|record| {
                    (
                        record.platform_id(),
                        record.encoding_id(),
                        record.language_id(),
                        record.name_id().to_u16(),
                    ) == (3, 1, 0x409, *id)
                })
                .ok_or_else(|| {
                    format!(
                        "a feature of Departure Mono is labeled by the name ID {id}, and its name table has no US English Windows name under it"
                    )
                })?;
            let text = record
                .string(table.string_data())
                .map_err(|error| format!("Departure Mono: name ID {id}: {error}"))?;
            Ok((*id, text.chars().collect()))
        })
        .collect()
}

impl Departure {
    /// Departure Mono's GDEF, GSUB and GPOS remapped to Mono's glyph order `order` (the module docs' second section), with the `usMaxContext` they give ([`crate::layout::max_context`]) and the names their stylistic sets' parameters refer to ([`labels`]). Each table the font's directory holds is read glyph by glyph first ([`normal`]), and refused when it does not read whole; what the remap writes is read back the same way and refused unless it holds what the source does.
    pub fn layout(&self, order: &[&str]) -> Result<Layout, String> {
        let remap = Remap::new(&self.names, order)?;
        let mono: Vec<String> = order.iter().map(|name| (*name).to_owned()).collect();
        let font = FontRef::new(&self.data).map_err(|error| format!("Departure Mono: {error}"))?;
        let unwritten = |tag: &str, error: write_fonts::error::Error| {
            format!(
                "Mono's {tag} does not serialize: {}",
                error.to_string().replace('\n', " ")
            )
        };
        let source = |tag: &[u8; 4]| {
            declared(&font, Tag::new(tag)).map_err(|error| format!("Departure Mono: {error}"))
        };
        let departure = |error: String| format!("Departure Mono's {error}");
        let remapped = |tag: &str, error: String| {
            format!(
                "the remapped {tag} written for Mono does not read back ({error}): this is a defect in the remap or in a source structure it does not check"
            )
        };
        let mut tables = Vec::new();
        let mut labeled = BTreeSet::new();
        if let Some(bytes) = source(b"GDEF")? {
            let held = normal::definitions(bytes, &self.names).map_err(departure)?;
            let gdef = read_fonts::tables::gdef::Gdef::read(read_fonts::FontData::new(bytes))
                .map_err(|error| departure(format!("GDEF does not read ({error})")))?;
            let gdef = remap.gdef(&gdef.to_owned_table())?;
            let written =
                write_fonts::dump_table(&gdef).map_err(|error| unwritten("GDEF", error))?;
            if normal::definitions(&written, &mono).map_err(|error| remapped("GDEF", error))?
                != held
            {
                return Err(
                    "Mono's GDEF does not hold Departure Mono's glyph classes and mark glyph sets"
                        .to_owned(),
                );
            }
            tables.push((Tag::new(b"GDEF"), written));
        }
        let mut gsub = None;
        if let Some(bytes) = source(b"GSUB")? {
            let held = normal::layout("GSUB", bytes, &self.names).map_err(departure)?;
            let table = read_fonts::tables::gsub::Gsub::read(read_fonts::FontData::new(bytes))
                .map_err(|error| departure(format!("GSUB does not read ({error})")))?;
            let table = remap.gsub(&table.to_owned_table())?;
            let written =
                write_fonts::dump_table(&table).map_err(|error| unwritten("GSUB", error))?;
            let reading =
                normal::layout("GSUB", &written, &mono).map_err(|error| remapped("GSUB", error))?;
            if reading != held {
                return Err(format!(
                    "Mono's GSUB does not hold what Departure Mono's does: {} differ",
                    first_difference(&reading, &held)
                ));
            }
            tables.push((Tag::new(b"GSUB"), written));
            labeled.extend(held.labels());
            gsub = Some(table);
        }
        let mut gpos = None;
        if let Some(bytes) = source(b"GPOS")? {
            let held = normal::layout("GPOS", bytes, &self.names).map_err(departure)?;
            let table = read_fonts::tables::gpos::Gpos::read(read_fonts::FontData::new(bytes))
                .map_err(|error| departure(format!("GPOS does not read ({error})")))?;
            let table = remap.gpos(&table.to_owned_table())?;
            let written =
                write_fonts::dump_table(&table).map_err(|error| unwritten("GPOS", error))?;
            let reading =
                normal::layout("GPOS", &written, &mono).map_err(|error| remapped("GPOS", error))?;
            if reading != held {
                return Err(format!(
                    "Mono's GPOS does not hold what Departure Mono's does: {} differ",
                    first_difference(&reading, &held)
                ));
            }
            tables.push((Tag::new(b"GPOS"), written));
            labeled.extend(held.labels());
            gpos = Some(table);
        }
        Ok(Layout {
            tables,
            max_context: crate::layout::max_context(gsub.as_ref(), gpos.as_ref())?,
            names: labels(&font, &labeled)?,
        })
    }
}

/// Departure Mono's layout tables read glyph by glyph through read-fonts' own readers, apart from the owned tables the remap writes (whose conversion reads an offset that does not read as an empty table): every lookup, subtable, Coverage, ClassDef, rule, record and anchor the tables hold, each glyph by its name, a covered glyph with what it maps to. The remap reads its source this way and refuses one that does not read whole, and reads what it wrote the same way and refuses one that does not hold what the source does ([`Departure::layout`]).
mod normal {
    use std::collections::{BTreeMap, BTreeSet};

    use read_fonts::tables::gdef::Gdef;
    use read_fonts::tables::gpos::{
        AnchorTable, MarkArray, MarkBasePosFormat1, MarkMarkPosFormat1,
    };
    use read_fonts::tables::gsub::{AlternateSubstFormat1, LigatureSubstFormat1, SingleSubst};
    use read_fonts::tables::layout::{
        ChainedSequenceContext, ClassDef, CoverageTable, FeatureList, FeatureParams, LangSys,
        ScriptList, SequenceLookupRecord,
    };
    use read_fonts::types::{BigEndian, GlyphId16};
    use read_fonts::{FontData, FontRead, ReadError};

    type Fail = String;

    /// An anchor: its format, its coordinates, its contour point (format 2) and whether it has device tables (format 3).
    pub type Anchor = (u16, i16, i16, Option<u16>, bool);
    /// A chained rule: its backtrack, input and lookahead glyphs and its lookup records.
    pub type Rule = (Vec<String>, Vec<String>, Vec<String>, Vec<(u16, u16)>);

    #[derive(Debug, PartialEq, Eq)]
    pub enum Subtable {
        Single(BTreeMap<String, String>),
        Alternate(BTreeMap<String, Vec<String>>),
        Ligature(BTreeMap<String, Vec<(String, Vec<String>)>>),
        Rules(BTreeMap<String, Option<Vec<Rule>>>),
        Coverages([Vec<BTreeSet<String>>; 3], Vec<(u16, u16)>),
        MarkBase(
            u16,
            BTreeMap<String, (u16, Anchor)>,
            BTreeMap<String, Vec<Option<Anchor>>>,
        ),
        MarkMark(
            u16,
            BTreeMap<String, (u16, Anchor)>,
            BTreeMap<String, Vec<Option<Anchor>>>,
        ),
    }

    #[derive(Debug, PartialEq, Eq)]
    pub struct LookupForm {
        pub kind: u16,
        pub flag: u16,
        pub filter: Option<u16>,
        pub subtables: Vec<Subtable>,
    }

    /// A language system: its required feature and its features.
    pub type System = (u16, Vec<u16>);

    /// A script: its tag, its default language system and its tagged ones.
    pub type Script = (String, Option<System>, Vec<(String, System)>);

    /// A feature: its tag, its lookup indices and a stylistic set's parameters (version, UI name ID).
    pub type Feature = (String, Vec<u16>, Option<(u16, u16)>);

    #[derive(Debug, PartialEq, Eq)]
    pub struct Layout {
        pub scripts: Vec<Script>,
        pub features: Vec<Feature>,
        pub lookups: Vec<LookupForm>,
    }

    impl Layout {
        /// The name IDs the features' parameters refer to, each feature's label.
        pub fn labels(&self) -> impl Iterator<Item = u16> + '_ {
            self.features
                .iter()
                .filter_map(|(_, _, params)| params.map(|(_, label)| label))
        }
    }

    #[derive(Debug, PartialEq, Eq)]
    pub struct Definitions {
        pub classes: BTreeMap<String, u16>,
        pub mark_sets: Vec<BTreeSet<String>>,
    }

    fn read<T>(result: Result<T, ReadError>, what: &str) -> Result<T, Fail> {
        result.map_err(|error| format!("{what} does not read ({error})"))
    }

    fn at<'a>(data: FontData<'a>, offset: usize, what: &str) -> Result<FontData<'a>, Fail> {
        data.split_off(offset)
            .ok_or_else(|| format!("{what} lies past the table's end"))
    }

    fn side<'a>(
        coverages: read_fonts::ArrayOfOffsets<'a, CoverageTable<'a>>,
        names: &[String],
        what: &str,
    ) -> Result<Vec<BTreeSet<String>>, Fail> {
        coverages
            .iter()
            .map(|table| set(table, names, what))
            .collect()
    }

    fn format(data: FontData<'_>, what: &str) -> Result<u16, Fail> {
        read(data.read_at::<u16>(0), what)
    }

    fn name(names: &[String], glyph: GlyphId16, what: &str) -> Result<String, Fail> {
        names
            .get(usize::from(glyph.to_u16()))
            .cloned()
            .ok_or_else(|| {
                format!(
                    "{what} names glyph {}, past the font's glyphs",
                    glyph.to_u16()
                )
            })
    }

    fn glyphs(
        names: &[String],
        ids: &[BigEndian<GlyphId16>],
        what: &str,
    ) -> Result<Vec<String>, Fail> {
        ids.iter().map(|id| name(names, id.get(), what)).collect()
    }

    /// A Coverage's glyph ids in coverage-index order.
    fn coverage_ids(
        table: Result<CoverageTable<'_>, ReadError>,
        what: &str,
    ) -> Result<Vec<u16>, Fail> {
        match read(table, what)? {
            CoverageTable::Format1(table) => Ok(table
                .glyph_array()
                .iter()
                .map(|glyph| glyph.get().to_u16())
                .collect()),
            CoverageTable::Format2(table) => {
                let mut ranges: Vec<_> = table.range_records().iter().collect();
                ranges.sort_by_key(|range| range.start_coverage_index());
                let mut found = Vec::new();
                for range in ranges {
                    let (start, end) = (
                        range.start_glyph_id().to_u16(),
                        range.end_glyph_id().to_u16(),
                    );
                    if usize::from(range.start_coverage_index()) != found.len() || end < start {
                        return Err(format!(
                            "{what} is a format-2 Coverage whose ranges do not number its glyphs in order"
                        ));
                    }
                    found.extend(start..=end);
                }
                Ok(found)
            }
            _ => Err(format!("{what} is a Coverage past format 2")),
        }
    }

    /// A Coverage's glyph names in coverage-index order.
    fn coverage(
        table: Result<CoverageTable<'_>, ReadError>,
        names: &[String],
        what: &str,
    ) -> Result<Vec<String>, Fail> {
        coverage_ids(table, what)?
            .into_iter()
            .map(|glyph| name(names, GlyphId16::new(glyph), what))
            .collect()
    }

    fn set(
        table: Result<CoverageTable<'_>, ReadError>,
        names: &[String],
        what: &str,
    ) -> Result<BTreeSet<String>, Fail> {
        Ok(coverage(table, names, what)?.into_iter().collect())
    }

    /// Refuses a chained rule of no input glyph, or one whose lookup records name an input position past its input.
    fn inputs(count: u16, records: &[SequenceLookupRecord], what: &str) -> Result<(), Fail> {
        if count == 0 {
            return Err(format!(
                "{what} holds a chained rule whose input count is 0"
            ));
        }
        if let Some(record) = records
            .iter()
            .find(|record| record.sequence_index() >= count)
        {
            return Err(format!(
                "{what} holds a lookup record at input position {}, past its rule's {count} input glyphs",
                record.sequence_index()
            ));
        }
        Ok(())
    }

    /// Refuses a layout whose feature or lookup indices name a feature or lookup the table does not hold: a language system's features (its required feature among them), a feature's lookups, and the lookups of a chained rule's lookup records.
    fn indices(tag: &str, layout: &Layout) -> Result<(), Fail> {
        let (features, lookups) = (layout.features.len(), layout.lookups.len());
        for (script, default, languages) in &layout.scripts {
            let systems = default
                .iter()
                .map(|system| ("the default".to_owned(), system))
                .chain(
                    languages
                        .iter()
                        .map(|(language, system)| (format!("`{language}`"), system)),
                );
            for (language, (required, listed)) in systems {
                let place = format!("{tag}'s script `{script}`, {language} language system,");
                if *required != 0xFFFF && usize::from(*required) >= features {
                    return Err(format!(
                        "{place} names required feature {required}, past the table's {features} features"
                    ));
                }
                if let Some(index) = listed.iter().find(|index| usize::from(**index) >= features) {
                    return Err(format!(
                        "{place} names feature {index}, past the table's {features} features"
                    ));
                }
            }
        }
        for (at_, (feature, listed, _)) in layout.features.iter().enumerate() {
            if let Some(index) = listed.iter().find(|index| usize::from(**index) >= lookups) {
                return Err(format!(
                    "{tag}'s feature `{feature}` (feature {at_}) names lookup {index}, past the table's {lookups} lookups"
                ));
            }
        }
        for (index, lookup) in layout.lookups.iter().enumerate() {
            for (at_, subtable) in lookup.subtables.iter().enumerate() {
                let named: Vec<u16> = match subtable {
                    Subtable::Rules(rules) => rules
                        .values()
                        .flatten()
                        .flatten()
                        .flat_map(|rule| rule.3.iter().map(|record| record.1))
                        .collect(),
                    Subtable::Coverages(_, records) => {
                        records.iter().map(|record| record.1).collect()
                    }
                    _ => Vec::new(),
                };
                if let Some(named) = named.iter().find(|named| usize::from(**named) >= lookups) {
                    return Err(format!(
                        "{tag} lookup {index} subtable {at_} names lookup {named} in a lookup record, past the table's {lookups} lookups"
                    ));
                }
            }
        }
        Ok(())
    }

    fn records(records: &[SequenceLookupRecord]) -> Vec<(u16, u16)> {
        records
            .iter()
            .map(|record| (record.sequence_index(), record.lookup_list_index()))
            .collect()
    }

    fn keyed<T>(
        keys: Vec<String>,
        values: Vec<T>,
        what: &str,
    ) -> Result<BTreeMap<String, T>, Fail> {
        if keys.len() != values.len() {
            return Err(format!(
                "{what} holds {} records for a Coverage of {} glyphs",
                values.len(),
                keys.len()
            ));
        }
        let count = keys.len();
        let map: BTreeMap<String, T> = keys.into_iter().zip(values).collect();
        if map.len() != count {
            return Err(format!("{what} covers a glyph twice"));
        }
        Ok(map)
    }

    fn anchor(table: Result<AnchorTable<'_>, ReadError>, what: &str) -> Result<Anchor, Fail> {
        Ok(match read(table, what)? {
            AnchorTable::Format1(anchor) => {
                (1, anchor.x_coordinate(), anchor.y_coordinate(), None, false)
            }
            AnchorTable::Format2(anchor) => (
                2,
                anchor.x_coordinate(),
                anchor.y_coordinate(),
                Some(anchor.anchor_point()),
                false,
            ),
            AnchorTable::Format3(anchor) => (
                3,
                anchor.x_coordinate(),
                anchor.y_coordinate(),
                None,
                !anchor.x_device_offset().is_null() || !anchor.y_device_offset().is_null(),
            ),
        })
    }

    /// A mark array's records by their marks' names; refused when a mark's class is not below the subtable's mark class count (`classes`).
    fn marks(
        array: Result<MarkArray<'_>, ReadError>,
        keys: Vec<String>,
        classes: u16,
        what: &str,
    ) -> Result<BTreeMap<String, (u16, Anchor)>, Fail> {
        let array = read(array, what)?;
        let data = array.offset_data();
        let values = array
            .mark_records()
            .iter()
            .map(|record| {
                if record.mark_class() >= classes {
                    return Err(format!(
                        "{what} holds a mark of class {}, past its {classes} mark classes",
                        record.mark_class()
                    ));
                }
                Ok((record.mark_class(), anchor(record.mark_anchor(data), what)?))
            })
            .collect::<Result<Vec<_>, Fail>>()?;
        keyed(keys, values, what)
    }

    fn subtable(
        kind: u16,
        data: FontData<'_>,
        names: &[String],
        what: &str,
    ) -> Result<Subtable, Fail> {
        let form = format(data, what)?;
        Ok(match (kind, form) {
            (1, 1 | 2) => {
                let table: SingleSubst = read(SingleSubst::read(data), what)?;
                let (keys, values) = match &table {
                    SingleSubst::Format1(table) => {
                        let keys = coverage(table.coverage(), names, what)?;
                        let covered = coverage_ids(table.coverage(), what)?;
                        let delta = table.delta_glyph_id() as u16;
                        let values = covered
                            .iter()
                            .map(|glyph| {
                                name(names, GlyphId16::new(glyph.wrapping_add(delta)), what)
                            })
                            .collect::<Result<Vec<_>, _>>()?;
                        (keys, values)
                    }
                    SingleSubst::Format2(table) => (
                        coverage(table.coverage(), names, what)?,
                        glyphs(names, table.substitute_glyph_ids(), what)?,
                    ),
                    _ => return Err(format!("{what} is a single substitution past format 2")),
                };
                Subtable::Single(keyed(keys, values, what)?)
            }
            (3, 1) => {
                let table = read(AlternateSubstFormat1::read(data), what)?;
                let keys = coverage(table.coverage(), names, what)?;
                let values = table
                    .alternate_sets()
                    .iter()
                    .map(|set| glyphs(names, read(set, what)?.alternate_glyph_ids(), what))
                    .collect::<Result<Vec<_>, _>>()?;
                Subtable::Alternate(keyed(keys, values, what)?)
            }
            (4, 1) => {
                let table = read(LigatureSubstFormat1::read(data), what)?;
                let keys = coverage(table.coverage(), names, what)?;
                let values = table
                    .ligature_sets()
                    .iter()
                    .map(|set| {
                        read(set, what)?
                            .ligatures()
                            .iter()
                            .map(|ligature| {
                                let ligature = read(ligature, what)?;
                                if ligature.component_count() == 0 {
                                    return Err(format!(
                                        "{what} holds a ligature whose component count is 0"
                                    ));
                                }
                                Ok((
                                    name(names, ligature.ligature_glyph(), what)?,
                                    glyphs(names, ligature.component_glyph_ids(), what)?,
                                ))
                            })
                            .collect::<Result<Vec<_>, Fail>>()
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                Subtable::Ligature(keyed(keys, values, what)?)
            }
            (6, 1 | 3) => match read(ChainedSequenceContext::read(data), what)? {
                ChainedSequenceContext::Format1(table) => {
                    let keys = coverage(table.coverage(), names, what)?;
                    let values = table
                        .chained_seq_rule_sets()
                        .iter()
                        .map(|set| {
                            set.map(|set| {
                                read(set, what)?
                                    .chained_seq_rules()
                                    .iter()
                                    .map(|rule| {
                                        let rule = read(rule, what)?;
                                        inputs(
                                            rule.input_glyph_count(),
                                            rule.seq_lookup_records(),
                                            what,
                                        )?;
                                        Ok((
                                            glyphs(names, rule.backtrack_sequence(), what)?,
                                            glyphs(names, rule.input_sequence(), what)?,
                                            glyphs(names, rule.lookahead_sequence(), what)?,
                                            records(rule.seq_lookup_records()),
                                        ))
                                    })
                                    .collect::<Result<Vec<_>, Fail>>()
                            })
                            .transpose()
                        })
                        .collect::<Result<Vec<_>, _>>()?;
                    Subtable::Rules(keyed(keys, values, what)?)
                }
                ChainedSequenceContext::Format3(table) => Subtable::Coverages(
                    [
                        {
                            inputs(table.input_glyph_count(), table.seq_lookup_records(), what)?;
                            side(table.backtrack_coverages(), names, what)?
                        },
                        side(table.input_coverages(), names, what)?,
                        side(table.lookahead_coverages(), names, what)?,
                    ],
                    records(table.seq_lookup_records()),
                ),
                _ => {
                    return Err(format!(
                        "{what} is a chained-context substitution of another format"
                    ));
                }
            },
            _ => {
                return Err(format!(
                    "{what} is a type-{kind} subtable of format {form}, which the Mono remap does not handle"
                ));
            }
        })
    }

    fn position(
        kind: u16,
        data: FontData<'_>,
        names: &[String],
        what: &str,
    ) -> Result<Subtable, Fail> {
        let form = format(data, what)?;
        Ok(match (kind, form) {
            (4, 1) => {
                let table = read(MarkBasePosFormat1::read(data), what)?;
                let marks = marks(
                    table.mark_array(),
                    coverage(table.mark_coverage(), names, what)?,
                    table.mark_class_count(),
                    what,
                )?;
                let bases = read(table.base_array(), what)?;
                let data = bases.offset_data();
                let values = bases
                    .base_records()
                    .iter()
                    .map(|record| {
                        read(record, what)?
                            .base_anchors(data)
                            .iter()
                            .map(|anchor_table| {
                                anchor_table.map(|table| anchor(table, what)).transpose()
                            })
                            .collect::<Result<Vec<_>, Fail>>()
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                Subtable::MarkBase(
                    table.mark_class_count(),
                    marks,
                    keyed(coverage(table.base_coverage(), names, what)?, values, what)?,
                )
            }
            (6, 1) => {
                let table = read(MarkMarkPosFormat1::read(data), what)?;
                let marks = marks(
                    table.mark1_array(),
                    coverage(table.mark1_coverage(), names, what)?,
                    table.mark_class_count(),
                    what,
                )?;
                let second = read(table.mark2_array(), what)?;
                let data = second.offset_data();
                let values = second
                    .mark2_records()
                    .iter()
                    .map(|record| {
                        read(record, what)?
                            .mark2_anchors(data)
                            .iter()
                            .map(|anchor_table| {
                                anchor_table.map(|table| anchor(table, what)).transpose()
                            })
                            .collect::<Result<Vec<_>, Fail>>()
                    })
                    .collect::<Result<Vec<_>, _>>()?;
                Subtable::MarkMark(
                    table.mark_class_count(),
                    marks,
                    keyed(coverage(table.mark2_coverage(), names, what)?, values, what)?,
                )
            }
            _ => {
                return Err(format!(
                    "{what} is a type-{kind} subtable of format {form}, which the Mono remap does not handle"
                ));
            }
        })
    }

    fn system(table: Result<LangSys<'_>, ReadError>, what: &str) -> Result<System, Fail> {
        let table = read(table, what)?;
        Ok((
            table.required_feature_index(),
            table
                .feature_indices()
                .iter()
                .map(|index| index.get())
                .collect(),
        ))
    }

    /// A GSUB's or GPOS's (`tag`) bytes read glyph by glyph (the module docs), its glyph names `names`; refused when a part does not read or is of a kind the remap does not handle.
    pub fn layout(tag: &str, bytes: &[u8], names: &[String]) -> Result<Layout, Fail> {
        let data = FontData::new(bytes);
        let what = |part: &str| format!("{tag}'s {part}");
        let (major, minor) = (
            read(data.read_at::<u16>(0), &what("version"))?,
            read(data.read_at::<u16>(2), &what("version"))?,
        );
        if major != 1
            || minor > 1
            || (minor == 1 && read(data.read_at::<u32>(10), &what("feature variations"))? != 0)
        {
            return Err(format!(
                "{tag} is version {major}.{minor}, or holds feature variations, which the Mono remap does not handle"
            ));
        }
        let word =
            |at: usize, part: &str| read(data.read_at::<u16>(at), &what(part)).map(usize::from);
        let scripts = read(
            ScriptList::read(at(data, word(4, "script list")?, &what("script list"))?),
            &what("script list"),
        )?;
        let mut script_forms = Vec::new();
        for record in scripts.script_records() {
            let tag_name = record.script_tag().to_string();
            let script = read(record.script(scripts.offset_data()), &what("script"))?;
            let default = script
                .default_lang_sys()
                .map(|table| system(table, &what("language system")))
                .transpose()?;
            let languages = script
                .lang_sys_records()
                .iter()
                .map(|language| {
                    Ok((
                        language.lang_sys_tag().to_string(),
                        system(
                            language.lang_sys(script.offset_data()),
                            &what("language system"),
                        )?,
                    ))
                })
                .collect::<Result<Vec<_>, Fail>>()?;
            script_forms.push((tag_name, default, languages));
        }
        let features = read(
            FeatureList::read(at(data, word(6, "feature list")?, &what("feature list"))?),
            &what("feature list"),
        )?;
        let mut feature_forms = Vec::new();
        for record in features.feature_records() {
            let feature = read(record.feature(features.offset_data()), &what("feature"))?;
            let params = match feature.feature_params() {
                None => None,
                Some(params) => match read(params, &what("feature parameters"))? {
                    FeatureParams::StylisticSet(params) => {
                        Some((params.version(), params.ui_name_id().to_u16()))
                    }
                    _ => {
                        return Err(format!(
                            "{tag}'s feature {} holds parameters other than a stylistic set's, which the Mono remap does not handle",
                            record.feature_tag()
                        ));
                    }
                },
            };
            feature_forms.push((
                record.feature_tag().to_string(),
                feature
                    .lookup_list_indices()
                    .iter()
                    .map(|index| index.get())
                    .collect(),
                params,
            ));
        }
        let list = at(data, word(8, "lookup list")?, &what("lookup list"))?;
        let count = read(list.read_at::<u16>(0), &what("lookup list"))?;
        let mut lookups = Vec::new();
        for index in 0..usize::from(count) {
            let place = format!("{tag} lookup {index}");
            let offset = read(list.read_at::<u16>(2 + 2 * index), &place)?;
            let lookup = at(list, usize::from(offset), &place)?;
            let word = |at_: usize| read(lookup.read_at::<u16>(at_), &place);
            let (kind, flag, subtable_count) = (word(0)?, word(2)?, word(4)?);
            let mut subtables = Vec::new();
            for at_ in 0..usize::from(subtable_count) {
                let place = format!("{tag} lookup {index} subtable {at_}");
                let sub = at(lookup, usize::from(word(6 + 2 * at_)?), &place)?;
                subtables.push(if tag == "GSUB" {
                    subtable(kind, sub, names, &place)?
                } else {
                    position(kind, sub, names, &place)?
                });
            }
            let filter = (flag & 0x10 != 0)
                .then(|| word(6 + 2 * usize::from(subtable_count)))
                .transpose()?;
            lookups.push(LookupForm {
                kind,
                flag,
                filter,
                subtables,
            });
        }
        let layout = Layout {
            scripts: script_forms,
            features: feature_forms,
            lookups,
        };
        indices(tag, &layout)?;
        Ok(layout)
    }

    /// GDEF's bytes read glyph by glyph: its glyph classes and mark glyph sets; refused when a part does not read, or when it holds attachment points, ligature carets, mark attachment classes or a variation store.
    pub fn definitions(bytes: &[u8], names: &[String]) -> Result<Definitions, Fail> {
        let gdef = read(Gdef::read(FontData::new(bytes)), "GDEF")?;
        if !gdef.attach_list_offset().is_null()
            || !gdef.lig_caret_list_offset().is_null()
            || !gdef.mark_attach_class_def_offset().is_null()
            || gdef
                .item_var_store_offset()
                .is_some_and(|offset| !offset.is_null())
        {
            return Err("GDEF holds attachment points, ligature carets, mark attachment classes or a variation store, which the Mono remap does not handle".to_owned());
        }
        let mut classes = BTreeMap::new();
        if let Some(table) = gdef.glyph_class_def() {
            match read(table, "GDEF's glyph classes")? {
                ClassDef::Format1(table) => {
                    for (at_, class) in table.class_value_array().iter().enumerate() {
                        if class.get() != 0 {
                            classes.insert(
                                name(
                                    names,
                                    GlyphId16::new(table.start_glyph_id().to_u16() + at_ as u16),
                                    "GDEF's glyph classes",
                                )?,
                                class.get(),
                            );
                        }
                    }
                }
                ClassDef::Format2(table) => {
                    for range in table.class_range_records() {
                        for glyph in range.start_glyph_id().to_u16()..=range.end_glyph_id().to_u16()
                        {
                            if range.class() != 0 {
                                classes.insert(
                                    name(names, GlyphId16::new(glyph), "GDEF's glyph classes")?,
                                    range.class(),
                                );
                            }
                        }
                    }
                }
                _ => return Err("GDEF's glyph classes are a ClassDef past format 2".to_owned()),
            }
        }
        let mut mark_sets = Vec::new();
        if let Some(sets) = gdef.mark_glyph_sets_def() {
            let sets = read(sets, "GDEF's mark glyph sets")?;
            for (at_, table) in sets.coverages().iter().enumerate() {
                mark_sets.push(set(table, names, &format!("GDEF's mark glyph set {at_}"))?);
            }
        }
        Ok(Definitions { classes, mark_sets })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use write_fonts::tables::gpos::{AnchorTable, BaseRecord, Mark2Record, MarkRecord};
    use write_fonts::tables::gsub::{AlternateSet, Ligature};
    use write_fonts::tables::layout::{
        ClassDefFormat1, CoverageFormat1, CoverageFormat2, RangeRecord, SequenceLookupRecord,
    };

    /// Departure Mono's glyphs `.notdef`, `a`, `b`, `c`, `d`, which Mono's order holds reversed: `a` 4, `b` 3, `c` 2, `d` 1.
    fn names() -> Vec<String> {
        [".notdef", "a", "b", "c", "d"].map(str::to_owned).to_vec()
    }

    const ORDER: [&str; 6] = [".notdef", "d", "c", "b", "a", "qsPea"];
    const WHAT: &str = "the test's subtable";
    const REFERENCE: &str = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../reference/DepartureMono-Regular.otf"
    );

    fn gids(ids: &[u16]) -> Vec<GlyphId16> {
        ids.iter().copied().map(GlyphId16::new).collect()
    }

    fn cover(ids: &[u16]) -> CoverageTable {
        CoverageTable::Format1(CoverageFormat1::new(gids(ids)))
    }

    fn with<T>(test: impl FnOnce(&Remap<'_>) -> T) -> T {
        let names = names();
        let remap = Remap::new(&names, &ORDER).unwrap();
        test(&remap)
    }

    /// A single substitution that one delta maps in Mono's order stays format 1 with that delta; one that needs a substitute a glyph is format 2, its substitutes in the sorted Coverage's order.
    #[test]
    fn a_single_substitution_is_remapped_in_the_format_fonttools_picks() {
        with(|remap| {
            let delta = SingleSubst::format_1(cover(&[1, 2]), 2);
            assert_eq!(
                remap.single(&delta, WHAT).unwrap(),
                SingleSubst::format_1(cover(&[3, 4]), -2)
            );
            let listed = SingleSubst::format_2(cover(&[1, 3]), gids(&[2, 1]));
            assert_eq!(
                remap.single(&listed, WHAT).unwrap(),
                SingleSubst::format_2(cover(&[2, 4]), gids(&[4, 3]))
            );
        });
    }

    /// Alternate and ligature sets go with their first glyph into the sorted Coverage's order; the alternates' order and the ligatures' order in a set are kept.
    #[test]
    fn alternate_and_ligature_sets_follow_their_glyphs() {
        with(|remap| {
            let alternate = AlternateSubst::format_1(
                cover(&[1, 2]),
                vec![
                    AlternateSet::new(gids(&[3, 4])),
                    AlternateSet::new(gids(&[1])),
                ],
            );
            assert_eq!(
                remap.alternate(&alternate, WHAT).unwrap(),
                AlternateSubst::format_1(
                    cover(&[3, 4]),
                    vec![
                        AlternateSet::new(gids(&[4])),
                        AlternateSet::new(gids(&[2, 1]))
                    ],
                )
            );
            let ligature = LigatureSubst::format_1(
                cover(&[1, 3]),
                vec![
                    LigatureSet::new(vec![
                        Ligature::new(GlyphId16::new(4), gids(&[2])),
                        Ligature::new(GlyphId16::new(2), gids(&[2, 3])),
                    ]),
                    LigatureSet::new(vec![Ligature::new(GlyphId16::new(1), gids(&[4]))]),
                ],
            );
            assert_eq!(
                remap.ligature(&ligature, WHAT).unwrap(),
                LigatureSubst::format_1(
                    cover(&[2, 4]),
                    vec![
                        LigatureSet::new(vec![Ligature::new(GlyphId16::new(4), gids(&[1]))]),
                        LigatureSet::new(vec![
                            Ligature::new(GlyphId16::new(1), gids(&[3])),
                            Ligature::new(GlyphId16::new(3), gids(&[3, 2])),
                        ]),
                    ],
                )
            );
        });
    }

    /// A format-1 chained context's rule sets follow their glyphs, a missing set among them, with every glyph of their rules remapped; a format-3 one's Coverages are each sorted, and the lookup records are kept.
    #[test]
    fn chained_contexts_are_remapped_rule_by_rule_and_coverage_by_coverage() {
        with(|remap| {
            let records = vec![SequenceLookupRecord::new(0, 7)];
            let rules = ChainedSequenceContext::format_1(
                cover(&[1, 2]),
                vec![
                    Some(ChainedSequenceRuleSet::new(vec![ChainedSequenceRule::new(
                        gids(&[3]),
                        gids(&[4]),
                        gids(&[1, 2]),
                        records.clone(),
                    )])),
                    None,
                ],
            );
            assert_eq!(
                remap.chain(&rules, WHAT).unwrap(),
                ChainedSequenceContext::format_1(
                    cover(&[3, 4]),
                    vec![
                        None,
                        Some(ChainedSequenceRuleSet::new(vec![ChainedSequenceRule::new(
                            gids(&[2]),
                            gids(&[1]),
                            gids(&[4, 3]),
                            records.clone(),
                        )])),
                    ],
                )
            );
            let coverages = ChainedSequenceContext::format_3(
                vec![cover(&[1, 2])],
                vec![cover(&[3])],
                vec![cover(&[1, 4])],
                records.clone(),
            );
            assert_eq!(
                remap.chain(&coverages, WHAT).unwrap(),
                ChainedSequenceContext::format_3(
                    vec![cover(&[3, 4])],
                    vec![cover(&[2])],
                    vec![cover(&[1, 4])],
                    records,
                )
            );
        });
    }

    /// Mark records and base or mark-2 records go with their glyphs into the sorted Coverages' order, their classes and anchors as they were.
    #[test]
    fn mark_attachments_keep_each_glyph_s_record() {
        with(|remap| {
            let anchor = |y: i16| AnchorTable::format_1(0, y);
            let marks = || {
                MarkArray::new(vec![
                    MarkRecord::new(0, anchor(1)),
                    MarkRecord::new(1, anchor(2)),
                ])
            };
            let sorted_marks = MarkArray::new(vec![
                MarkRecord::new(1, anchor(2)),
                MarkRecord::new(0, anchor(1)),
            ]);
            let base = MarkBasePos::format_1(
                cover(&[3, 4]),
                cover(&[1, 2]),
                marks(),
                BaseArray::new(vec![
                    BaseRecord::new(vec![Some(anchor(10)), None]),
                    BaseRecord::new(vec![None, Some(anchor(20))]),
                ]),
            );
            assert_eq!(
                remap.mark_base(&base, WHAT).unwrap(),
                MarkBasePos::format_1(
                    cover(&[1, 2]),
                    cover(&[3, 4]),
                    sorted_marks.clone(),
                    BaseArray::new(vec![
                        BaseRecord::new(vec![None, Some(anchor(20))]),
                        BaseRecord::new(vec![Some(anchor(10)), None]),
                    ]),
                )
            );
            let mark = MarkMarkPos::format_1(
                cover(&[3, 4]),
                cover(&[1, 2]),
                marks(),
                Mark2Array::new(vec![
                    Mark2Record::new(vec![Some(anchor(30))]),
                    Mark2Record::new(vec![Some(anchor(40))]),
                ]),
            );
            assert_eq!(
                remap.mark_mark(&mark, WHAT).unwrap(),
                MarkMarkPos::format_1(
                    cover(&[1, 2]),
                    cover(&[3, 4]),
                    sorted_marks,
                    Mark2Array::new(vec![
                        Mark2Record::new(vec![Some(anchor(40))]),
                        Mark2Record::new(vec![Some(anchor(30))]),
                    ]),
                )
            );
        });
    }

    /// GDEF's glyph classes and mark glyph sets are remapped, and a format-2 Coverage is read in its coverage indexes' order however its ranges lie.
    #[test]
    fn gdef_classes_and_sets_are_remapped() {
        with(|remap| {
            let gdef = Gdef {
                glyph_class_def: Some(ClassDef::Format1(ClassDefFormat1::new(
                    GlyphId16::new(1),
                    vec![1, 0, 0, 3],
                )))
                .into(),
                mark_glyph_sets_def: Some(MarkGlyphSets::new(vec![CoverageTable::Format2(
                    CoverageFormat2::new(vec![
                        RangeRecord::new(GlyphId16::new(1), GlyphId16::new(1), 1),
                        RangeRecord::new(GlyphId16::new(4), GlyphId16::new(4), 0),
                    ]),
                )]))
                .into(),
                ..Gdef::default()
            };
            let remapped = remap.gdef(&gdef).unwrap();
            assert_eq!(
                remapped.glyph_class_def.as_ref(),
                Some(&pack_gsub::class_def(
                    &BTreeMap::from([(1, 3), (4, 1)]),
                    false
                ))
            );
            assert_eq!(
                remapped
                    .mark_glyph_sets_def
                    .as_ref()
                    .map(|sets| (*sets.coverages[0]).clone()),
                Some(cover(&[1, 4]))
            );
        });
    }

    /// What the remap does not handle is refused by the table, the lookup and what it holds.
    #[test]
    fn what_departure_mono_does_not_hold_is_refused() {
        let names = names();
        assert_eq!(
            Remap::new(&names, &[".notdef", "a", "b", "c"])
                .err()
                .unwrap(),
            "Departure Mono's glyph d is not in Mono's glyph order"
        );
        with(|remap| {
            assert_eq!(
                remap
                    .single(&SingleSubst::format_2(cover(&[1, 2]), gids(&[3])), WHAT)
                    .unwrap_err(),
                "the test's subtable holds 1 records for a Coverage of 2 glyphs"
            );
            assert_eq!(
                remap
                    .alternate(
                        &AlternateSubst::format_1(
                            cover(&[1, 1]),
                            vec![AlternateSet::new(gids(&[2])), AlternateSet::new(gids(&[3]))],
                        ),
                        WHAT
                    )
                    .unwrap_err(),
                "the test's subtable covers a twice"
            );
            assert_eq!(
                remap
                    .single(&SingleSubst::format_1(cover(&[1]), 9), WHAT)
                    .unwrap_err(),
                "the test's subtable names glyph 10, past Departure Mono's glyphs"
            );
            let unordered = CoverageTable::Format2(CoverageFormat2::new(vec![RangeRecord::new(
                GlyphId16::new(1),
                GlyphId16::new(2),
                1,
            )]));
            assert_eq!(
                remap.coverage(&unordered, WHAT).unwrap_err(),
                "the test's subtable holds a format-2 Coverage whose ranges do not number its glyphs in order"
            );
            let mut gsub = Gsub::default();
            gsub.lookup_list = Some(write_fonts::tables::gsub::SubstitutionLookupList::new(
                vec![SubstitutionLookup::Multiple(
                    write_fonts::tables::layout::Lookup::new(
                        write_fonts::tables::layout::LookupFlag::empty(),
                        Vec::new(),
                    ),
                )],
            ))
            .into();
            assert_eq!(
                remap.gsub(&gsub).unwrap_err(),
                "Departure Mono's GSUB lookup 0 is of type 2, which the Mono remap does not handle"
            );
            let gdef = Gdef {
                mark_attach_class_def: Some(ClassDef::Format1(ClassDefFormat1::new(
                    GlyphId16::new(1),
                    vec![1],
                )))
                .into(),
                ..Gdef::default()
            };
            assert!(remap.gdef(&gdef).unwrap_err().starts_with(
                "Departure Mono's GDEF holds attachment points, ligature carets, mark attachment classes or a variation store"
            ));
        });
    }

    /// The by-name reading holds a remapped table to its source: a GSUB and its remap read alike under their own glyph orders, one that maps a glyph to another substitute is told apart, naming the subtable, and a table cut short is refused by the part past its end.
    #[test]
    fn a_remap_is_held_to_its_source_by_glyph_name() {
        use write_fonts::tables::gsub::{SubstitutionLookup, SubstitutionLookupList};
        use write_fonts::tables::layout::{Lookup, LookupFlag};
        let gsub = |subtable: SingleSubst| {
            Gsub::new(
                Default::default(),
                Default::default(),
                SubstitutionLookupList::new(vec![SubstitutionLookup::Single(Lookup::new(
                    LookupFlag::empty(),
                    vec![subtable],
                ))]),
            )
        };
        let names = names();
        let mono: Vec<String> = ORDER.iter().map(|name| (*name).to_owned()).collect();
        let source = gsub(SingleSubst::format_2(cover(&[1, 3]), gids(&[2, 1])));
        let bytes = write_fonts::dump_table(&source).unwrap();
        let held = normal::layout("GSUB", &bytes, &names).unwrap();
        let remapped = with(|remap| remap.gsub(&source).unwrap());
        let written = write_fonts::dump_table(&remapped).unwrap();
        assert_eq!(normal::layout("GSUB", &written, &mono).unwrap(), held);
        let wrong = gsub(SingleSubst::format_2(cover(&[2, 4]), gids(&[4, 2])));
        let reading =
            normal::layout("GSUB", &write_fonts::dump_table(&wrong).unwrap(), &mono).unwrap();
        assert_ne!(reading, held);
        assert_eq!(
            first_difference(&reading, &held),
            "lookup 0 subtable 0's glyphs and records"
        );
        assert_eq!(
            normal::layout("GSUB", &bytes[..bytes.len() - 4], &names).unwrap_err(),
            "GSUB lookup 0 subtable 0 holds 2 records for a Coverage of 0 glyphs"
        );
    }

    /// A source whose indices name a feature, lookup or input position its table does not hold, a chained rule of no input glyph and a ligature of no component are refused as Departure Mono's, naming the table and where; the same table with its indices in range reads.
    #[test]
    fn a_source_index_past_what_its_table_holds_is_refused() {
        use write_fonts::tables::gsub::{
            SubstitutionChainContext, SubstitutionLookup, SubstitutionLookupList,
        };
        use write_fonts::tables::layout::{
            Feature, FeatureList, FeatureRecord, LangSys, Lookup, LookupFlag, Script, ScriptList,
            ScriptRecord,
        };
        let names = names();
        let read = |gsub: &Gsub| {
            normal::layout("GSUB", &write_fonts::dump_table(gsub).unwrap(), &names).map(|_| ())
        };
        let chained = |context: ChainedSequenceContext| {
            SubstitutionLookup::ChainContextual(Lookup::new(
                LookupFlag::empty(),
                vec![SubstitutionChainContext::from(context)],
            ))
        };
        let single = || {
            SubstitutionLookup::Single(Lookup::new(
                LookupFlag::empty(),
                vec![SingleSubst::format_1(cover(&[1]), 1)],
            ))
        };
        let rule = |records: Vec<SequenceLookupRecord>| {
            ChainedSequenceContext::format_1(
                cover(&[1]),
                vec![Some(ChainedSequenceRuleSet::new(vec![
                    ChainedSequenceRule::new(gids(&[]), gids(&[2]), gids(&[]), records),
                ]))],
            )
        };
        let gsub = |required: u16,
                    system: Vec<u16>,
                    feature: Vec<u16>,
                    lookups: Vec<SubstitutionLookup>| {
            let mut language = LangSys::new(system);
            language.required_feature_index = required;
            Gsub::new(
                ScriptList::new(vec![ScriptRecord::new(
                    Tag::new(b"DFLT"),
                    Script::new(Some(language), Vec::new()),
                )]),
                FeatureList::new(vec![FeatureRecord::new(
                    Tag::new(b"liga"),
                    Feature::new(None, feature),
                )]),
                SubstitutionLookupList::new(lookups),
            )
        };
        let fine = || {
            vec![
                chained(rule(vec![SequenceLookupRecord::new(1, 1)])),
                single(),
            ]
        };
        assert_eq!(read(&gsub(0xFFFF, vec![0], vec![0], fine())), Ok(()));
        for (table, refusal) in [
            (
                gsub(0xFFFF, vec![0], vec![0, 99], fine()),
                "GSUB's feature `liga` (feature 0) names lookup 99, past the table's 2 lookups",
            ),
            (
                gsub(0xFFFF, vec![1], vec![0], fine()),
                "GSUB's script `DFLT`, the default language system, names feature 1, past the table's 1 features",
            ),
            (
                gsub(3, vec![0], vec![0], fine()),
                "GSUB's script `DFLT`, the default language system, names required feature 3, past the table's 1 features",
            ),
            (
                gsub(
                    0xFFFF,
                    vec![0],
                    vec![0],
                    vec![
                        chained(rule(vec![SequenceLookupRecord::new(1, 99)])),
                        single(),
                    ],
                ),
                "GSUB lookup 0 subtable 0 names lookup 99 in a lookup record, past the table's 2 lookups",
            ),
            (
                gsub(
                    0xFFFF,
                    vec![0],
                    vec![0],
                    vec![
                        chained(rule(vec![SequenceLookupRecord::new(2, 1)])),
                        single(),
                    ],
                ),
                "GSUB lookup 0 subtable 0 holds a lookup record at input position 2, past its rule's 2 input glyphs",
            ),
            (
                gsub(
                    0xFFFF,
                    vec![0],
                    vec![0],
                    vec![
                        chained(ChainedSequenceContext::format_3(
                            Vec::new(),
                            Vec::new(),
                            Vec::new(),
                            Vec::new(),
                        )),
                        single(),
                    ],
                ),
                "GSUB lookup 0 subtable 0 holds a chained rule whose input count is 0",
            ),
        ] {
            assert_eq!(read(&table), Err(refusal.to_owned()));
        }
        let ligature = Gsub::new(
            Default::default(),
            Default::default(),
            SubstitutionLookupList::new(vec![SubstitutionLookup::Ligature(Lookup::new(
                LookupFlag::empty(),
                vec![LigatureSubst::format_1(
                    cover(&[1]),
                    vec![LigatureSet::new(vec![Ligature::new(
                        GlyphId16::new(4),
                        gids(&[3]),
                    )])],
                )],
            ))]),
        );
        let mut bytes = write_fonts::dump_table(&ligature).unwrap();
        assert!(normal::layout("GSUB", &bytes, &names).is_ok());
        let at = bytes
            .windows(6)
            .position(|window| window == [0, 4, 0, 2, 0, 3])
            .expect("the ligature's glyph, component count and component");
        bytes[at + 3] = 0;
        assert_eq!(
            normal::layout("GSUB", &bytes, &names).unwrap_err(),
            "GSUB lookup 0 subtable 0 holds a ligature whose component count is 0"
        );
        let anchor = |y: i16| AnchorTable::format_1(0, y);
        let gpos = Gpos::new(
            Default::default(),
            Default::default(),
            write_fonts::tables::gpos::PositionLookupList::new(vec![
                write_fonts::tables::gpos::PositionLookup::MarkToBase(Lookup::new(
                    LookupFlag::empty(),
                    vec![MarkBasePos::format_1(
                        cover(&[3, 4]),
                        cover(&[1]),
                        MarkArray::new(vec![
                            MarkRecord::new(0, anchor(1)),
                            MarkRecord::new(1, anchor(2)),
                        ]),
                        BaseArray::new(vec![BaseRecord::new(vec![
                            Some(anchor(10)),
                            Some(anchor(20)),
                        ])]),
                    )],
                )),
            ]),
        );
        let mut bytes = write_fonts::dump_table(&gpos).unwrap();
        assert!(normal::layout("GPOS", &bytes, &names).is_ok());
        let word =
            |bytes: &[u8], at: usize| usize::from(u16::from_be_bytes([bytes[at], bytes[at + 1]]));
        let list = word(&bytes, 8);
        let lookup = list + word(&bytes, list + 2);
        let subtable = lookup + word(&bytes, lookup + 6);
        assert_eq!(
            word(&bytes, subtable + 6),
            2,
            "the subtable's mark class count"
        );
        bytes[subtable + 7] = 1;
        assert_eq!(
            normal::layout("GPOS", &bytes, &names).unwrap_err(),
            "GPOS lookup 0 subtable 0 holds a mark of class 1, past its 1 mark classes"
        );
    }

    /// Mono's pixels are Departure Mono's, so another `pixel_size` is refused.
    #[test]
    fn a_pixel_size_other_than_the_grid_s_is_refused() {
        assert_eq!(
            read(REFERENCE, 25).err().expect("a refusal"),
            "`metadata.pixel_size` is 25, and Mono bundles Departure Mono's glyphs and layout, which are drawn on a grid of 50 units"
        );
        assert!(read(REFERENCE, PIXEL).is_ok());
    }

    /// A table the directory places past the end of the file is refused, where read-fonts reads no table: GDEF, whose marks the glyphs take, as the font is read, and GSUB and GPOS as the layout is remapped.
    #[test]
    fn a_table_past_the_end_of_the_file_is_no_missing_table() {
        let bytes = std::fs::read(REFERENCE).unwrap();
        for tag in ["GDEF", "GSUB", "GPOS"] {
            let mut bytes = bytes.clone();
            let record = (12..)
                .step_by(16)
                .find(|at| &bytes[*at..at + 4] == tag.as_bytes())
                .unwrap();
            let offset = u32::from_be_bytes(bytes[record + 8..record + 12].try_into().unwrap());
            let past = bytes.len() as u32 + 1 - offset;
            bytes[record + 12..record + 16].copy_from_slice(&past.to_be_bytes());
            let path = std::env::temp_dir().join(format!(
                "ams-build-departure-{}-{tag}.otf",
                std::process::id()
            ));
            std::fs::write(&path, &bytes).unwrap();
            let refusal = read(path.to_str().unwrap(), PIXEL)
                .and_then(|departure| {
                    let order: Vec<&str> = departure.names.iter().map(String::as_str).collect();
                    departure.layout(&order).map(|_| ())
                })
                .unwrap_err();
            let copied = crate::compile::copy_layout(path.to_str().unwrap()).unwrap_err();
            std::fs::remove_file(&path).unwrap();
            for message in [refusal, copied] {
                assert!(
                    message.ends_with(&format!(
                        ": its table directory names a {tag} table at bytes the file does not hold"
                    )),
                    "{message}"
                );
            }
        }
    }

    /// Every label a remapped feature refers to comes with the layout, as Departure Mono's name table gives it, and a feature labeled by an ID with no name is refused.
    #[test]
    fn the_layout_brings_its_features_labels() {
        let read_bytes = |bytes: &[u8]| {
            let path = std::env::temp_dir().join(format!(
                "ams-build-departure-{}-labels.otf",
                std::process::id()
            ));
            std::fs::write(&path, bytes).unwrap();
            let departure = read(path.to_str().unwrap(), PIXEL);
            std::fs::remove_file(&path).unwrap();
            let departure = departure?;
            let order: Vec<&str> = departure.names.iter().map(String::as_str).collect();
            departure.layout(&order).map(|layout| layout.names)
        };
        let mut bytes = std::fs::read(REFERENCE).unwrap();
        assert_eq!(
            read_bytes(&bytes).unwrap(),
            [
                (256, "Classic ampersand".to_owned()),
                (257, "Centered asterisk".to_owned())
            ]
        );
        // Moves the record of name ID 257 to 258.
        let record = (12..)
            .step_by(16)
            .find(|at| &bytes[*at..at + 4] == b"name")
            .unwrap();
        let table = u32::from_be_bytes(bytes[record + 8..record + 12].try_into().unwrap()) as usize;
        let id = (table + 12..)
            .step_by(12)
            .find(|at| bytes[*at..at + 2] == 257u16.to_be_bytes())
            .unwrap();
        bytes[id + 1] = 2;
        assert_eq!(
            read_bytes(&bytes).unwrap_err(),
            "a feature of Departure Mono is labeled by the name ID 257, and its name table has no US English Windows name under it"
        );
    }

    /// The sampling: a filled cell is one whose center lies inside the contours, the bottom row's pixel row is the `y_offset`, and a cell whose inset points disagree with its center is refused, as is a point outside the seven cells.
    #[test]
    fn a_glyph_is_sampled_on_the_pixel_grid() {
        let square =
            |x0: f64, y0: f64, x1: f64, y1: f64| vec![(x0, y0), (x1, y0), (x1, y1), (x0, y1)];
        assert_eq!(
            sample("box", &[square(50.0, -50.0, 150.0, 100.0)], 50).unwrap(),
            (
                vec![
                    " ##    ".to_owned(),
                    " ##    ".to_owned(),
                    " ##    ".to_owned()
                ],
                -1
            )
        );
        assert_eq!(
            sample(
                "hole",
                &[
                    square(0.0, 0.0, 150.0, 150.0),
                    square(50.0, 50.0, 100.0, 100.0)
                ],
                50
            )
            .unwrap()
            .0,
            ["###    ", "# #    ", "###    "].map(str::to_owned)
        );
        assert_eq!(sample("none", &[], 50).unwrap(), (Vec::new(), 0));
        assert_eq!(
            sample("half", &[square(0.0, 0.0, 75.0, 50.0)], 50).unwrap_err(),
            "half: cell (col=1, k=0) is not grid-aligned; center=False, corners=[True, False, True, False]"
        );
        assert_eq!(
            sample("wide", &[square(0.0, 0.0, 400.0, 50.0)], 50).unwrap_err(),
            "wide: contour point x=400 falls outside the 7-cell width [0, 350]"
        );
    }
}
