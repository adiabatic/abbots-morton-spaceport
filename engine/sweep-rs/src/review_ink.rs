//! The two fonts a review corpus compares, the snapshot's (`before`) and the new build's (`after`), as the corpus build reads them ([`Fonts`]): each text shaped in both under a configuration, each glyph's outline and what it draws, the junctions between adjacent glyphs, the readings of a unit's text in both fonts (whether their ink is identical, and the ink delta under each configuration), and the glyphs whose facts differ ([`Fonts::glyph_changes`]). This module is their specification.
//!
//! **Fonts.** Each font is read whole: its glyph order from its CFF charset ([`crate::layout::glyph_order`], which refuses a font with no CFF table, so every outline here is a CFF charstring), a HarfBuzz shaper at HarfBuzz's default cluster level ([`hb::ClusterLevel::MonotoneGraphemes`]), whose glyph count must be the order's length, and its junction classifier ([`crate::layout::JunctionClassifier`]), or none where the classifier refuses the font. Glyph names are interned once across both fonts ([`Names`]), so a run's glyphs compare across fonts by name, not by glyph id.
//!
//! **Shaping.** A text is shaped in each font with the configuration's features on ([`features_for`]: none for `default`, else each `+`-joined tag once) and `kern` off, or on for a kern unit's readings. A glyph id outside the order, a nonzero y advance and a cluster below the one before it are errors.
//!
//! **Outlines.** A glyph's outline is the sequence fontTools' `DecomposingRecordingPen` records from its charstring ([`crate::review_outline`], which says what it refuses): `moveTo`, `lineTo` and `curveTo` with their points, and `closePath`, every point a whole number. An outline is keyed ([`Fonts::shape_key`]) as its shape (the outline moved so its least x and least y are 0) and that origin; an outline with no point is its own shape at the origin, and a glyph that draws nothing has no shape at all and puts down no ink. Two glyphs draw alike when their shapes and origins are equal.
//!
//! **Ink.** A run's ink is a piece for each glyph with a shape, in run order: its shape, its x (the pen position, which each glyph's x advance moves, plus the glyph's x offset and its shape's origin x), its y (the y offset plus the origin y), and its origin x. A text's ink is identical under a configuration ([`Fonts::ink_identical`]) when both fonts' pieces, read without their origins, are the same multiset and their runs are as wide, so an advance that moves nothing in the text itself, a last glyph's, still differs. [`Fonts::config_diff`] gives the ink delta: the identity delta for identical ink; else, where every piece of both runs has a picture (its shape filled on the 50-unit pixel grid under nonzero winding at a placement on the grid, [`rectilinear_cells`]; a shape that draws no point is an empty picture), the pixel delta of the two runs' unions ([`picture_diff`]), with the longest tail of pieces whose after union is the before union moved by whole columns put back and that move the shift; and otherwise the outline delta, the pieces only one run has once the common prefix and the common uniformly shifted suffix are stripped. A delta's digest is `d-` and the first twelve hexadecimal digits of the SHA-1 of its `repr` ([`Delta::digest`]).
//!
//! **Pictures.** What one run draws ([`Fonts::picture_digest`]) is the SHA-256 of the `repr` of its ink and its width, the sum of its glyphs' x advances: the sorted grid cells its pieces fill together where every piece has a picture, and otherwise its pieces' shapes, each with its x and y, sorted. A run's glyph names, and which glyph draws which cell, are not in it.
//!
//! **Glyph facts.** A glyph's facts are its outline, its `hmtx` advance and left side bearing, and its cursive-attachment records: for each format 1 subtable of every GPOS lookup of type 3, an extension's included, whose lookup the `kern` feature alone does not reach (through the lookups a contextual rule of any format invokes), the entry and exit anchor of each glyph its coverage lists. [`Fonts::one_sided`] lists the glyphs one order alone names, as `added` or `removed`, with no digest on the side that lacks it. [`Fonts::glyph_changes`] lists the glyphs both orders name whose outline, metrics or anchors (each glyph's distinct (entry, exit) pairs, without the lookup each sits in, sorted by `repr`) differ, sorted by name, each with the SHA-256 of the `repr` of its facts in each font; two font files with the same bytes have none.
//!
//! **The character map.** [`Fonts::characters`] and [`Fonts::cmap_texts`] read each font's best character map as `TTFont.getBestCmap` picks it, the first of (3, 10), (0, 6), (0, 4), (3, 1), (0, 3), (0, 2), (0, 1) and (0, 0) the font holds, as fontTools decodes its format 4 or 12 subtable (a format 4 subtable's last segment left out, and a code a glyph index array maps to 0 kept, mapped to `.notdef`). A best subtable of any other format, and a glyph id past the order, are errors. A format 14 subtable gives the variation sequences, each with the glyph it names or, for a default one, none ([`Characters::sequences`]). [`Fonts::character_maps`] reads every other subtable, by its platform and encoding, for the comparison of the fonts' tables ([`crate::review_corpus::rest`]).

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::rc::Rc;

use read_fonts::tables::cmap::CmapSubtable;
use read_fonts::tables::gpos::{CursivePos, PositionSubtables};
use read_fonts::tables::layout::{ChainedSequenceContext, SequenceContext};
use read_fonts::types::{GlyphId, Tag};
use read_fonts::{FontRef, TableProvider};

use crate::hb::{self, ClusterLevel};
use crate::layout::{self, JunctionClassifier};
use crate::pyform::{Py, sha1_hex, sha256_hex};

/// Font units per pixel of the grid a picture is read on, the font's pixel ([`crate::layout::PIXEL_SIZE`]).
pub const PIXEL: i64 = 50;

/// The sides of a comparison, in the order every pair here holds them.
pub const SIDES: [&str; 2] = ["before", "after"];

/// Glyph names, interned once across both fonts.
#[derive(Debug, Default)]
pub struct Names {
    ids: HashMap<String, u32>,
    names: Vec<String>,
}

impl Names {
    pub fn intern(&mut self, name: &str) -> u32 {
        if let Some(id) = self.ids.get(name) {
            return *id;
        }
        let id = u32::try_from(self.names.len()).expect("fewer than 2^32 names");
        self.ids.insert(name.to_owned(), id);
        self.names.push(name.to_owned());
        id
    }

    pub fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }

    pub fn id(&self, name: &str) -> Option<u32> {
        self.ids.get(name).copied()
    }
}

/// An outline's operator, ordered as fontTools spells it (`closePath` < `curveTo` < `lineTo` < `moveTo`), which is how Python orders two outlines that differ in one.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Op {
    ClosePath,
    CurveTo,
    LineTo,
    MoveTo,
}

impl Op {
    fn name(self) -> &'static str {
        match self {
            Self::ClosePath => "closePath",
            Self::CurveTo => "curveTo",
            Self::LineTo => "lineTo",
            Self::MoveTo => "moveTo",
        }
    }
}

/// One step of an outline, as `RecordingPen` records it: its operator and its points.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Seg {
    pub op: Op,
    pub points: Vec<(i64, i64)>,
}

pub type Outline = Vec<Seg>;

/// `repr` of an outline as `tuple((operator, tuple(points)) ...)`.
pub fn outline_py(outline: &[Seg]) -> Py {
    Py::Tuple(
        outline
            .iter()
            .map(|seg| {
                Py::pair(
                    Py::str(seg.op.name()),
                    Py::Tuple(
                        seg.points
                            .iter()
                            .map(|&(x, y)| Py::pair(Py::Int(x), Py::Int(y)))
                            .collect(),
                    ),
                )
            })
            .collect(),
    )
}

fn translate(outline: &[Seg], dx: i64, dy: i64) -> Outline {
    outline
        .iter()
        .map(|seg| Seg {
            op: seg.op,
            points: seg.points.iter().map(|&(x, y)| (x + dx, y + dy)).collect(),
        })
        .collect()
}

/// An interned shape: an outline moved so its least x and least y are 0, or an outline with no point as it is.
pub type ShapeId = u32;

/// Where a glyph's shape sits in its own frame: the shape and its origin, or none for a glyph that draws nothing.
pub type ShapeKey = Option<(ShapeId, i64, i64)>;

/// A shape's filled grid cells ([`rectilinear_cells`]), shared by its placements.
pub type Picture = Rc<BTreeSet<(i64, i64)>>;

/// The shapes both fonts of a comparison share, each held once, with whether it draws a point and its grid cells once they are read.
#[derive(Default)]
struct Intern {
    ids: HashMap<Outline, ShapeId>,
    values: Vec<Outline>,
    draws: Vec<bool>,
    cells: Vec<Option<Option<Picture>>>,
}

impl Intern {
    fn place(&mut self, outline: &[Seg]) -> ShapeKey {
        if outline.is_empty() {
            return None;
        }
        let points: Vec<(i64, i64)> = outline
            .iter()
            .flat_map(|seg| seg.points.iter().copied())
            .collect();
        let (canonical, origin) = match (
            points.iter().map(|point| point.0).min(),
            points.iter().map(|point| point.1).min(),
        ) {
            (Some(x), Some(y)) => (translate(outline, -x, -y), (x, y)),
            _ => (outline.to_vec(), (0, 0)),
        };
        let id = match self.ids.get(&canonical) {
            Some(id) => *id,
            None => {
                let id = ShapeId::try_from(self.values.len()).expect("fewer than 2^32 shapes");
                self.draws.push(!points.is_empty());
                self.ids.insert(canonical.clone(), id);
                self.values.push(canonical);
                self.cells.push(None);
                id
            }
        };
        Some((id, origin.0, origin.1))
    }

    fn cells(&mut self, id: ShapeId) -> Option<Rc<BTreeSet<(i64, i64)>>> {
        let at = id as usize;
        if self.cells[at].is_none() {
            self.cells[at] = Some(rectilinear_cells(&self.values[at]).map(Rc::new));
        }
        self.cells[at].clone().expect("filled above")
    }
}

/// The grid cells a rectilinear outline fills under nonzero winding, or none for a curve, a contour left open, or a vertex off the grid.
pub fn rectilinear_cells(outline: &[Seg]) -> Option<BTreeSet<(i64, i64)>> {
    let mut verticals: Vec<(i64, i64, i64, i64)> = Vec::new();
    let mut rows: BTreeSet<i64> = BTreeSet::new();
    let mut contour: Vec<(i64, i64)> = Vec::new();
    for seg in outline {
        match seg.op {
            Op::MoveTo => contour = vec![seg.points[0]],
            Op::LineTo => contour.push(seg.points[0]),
            Op::ClosePath => {
                for (at, &(x1, y1)) in contour.iter().enumerate() {
                    let (x2, y2) = contour[(at + 1) % contour.len()];
                    if x1.rem_euclid(PIXEL) != 0 || y1.rem_euclid(PIXEL) != 0 {
                        return None;
                    }
                    if x1 == x2 && y1 != y2 {
                        let (low, high) = (y1.min(y2), y1.max(y2));
                        verticals.push((x1, low, high, if y2 > y1 { 1 } else { -1 }));
                        rows.extend(low.div_euclid(PIXEL)..high.div_euclid(PIXEL));
                    }
                }
                contour.clear();
            }
            Op::CurveTo => return None,
        }
    }
    if !contour.is_empty() {
        return None;
    }
    let mut cells = BTreeSet::new();
    for row in rows {
        let center = row * PIXEL + PIXEL / 2;
        let mut crossings: Vec<(i64, i64)> = verticals
            .iter()
            .filter(|&&(_, low, high, _)| low < center && center < high)
            .map(|&(x, _, _, direction)| (x, direction))
            .collect();
        crossings.sort_unstable();
        let mut winding = 0;
        for pair in crossings.windows(2) {
            winding += pair[0].1;
            if winding != 0 {
                for column in pair[0].0.div_euclid(PIXEL)..pair[1].0.div_euclid(PIXEL) {
                    cells.insert((column, row));
                }
            }
        }
    }
    Some(cells)
}

/// One shaped run: each glyph's name, its id in its font, its cluster, and its (x offset, y offset, x advance).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Run {
    pub names: Vec<u32>,
    pub ids: Vec<u32>,
    pub clusters: Vec<u32>,
    pub positions: Vec<(i32, i32, i32)>,
}

/// A shaped text's key: its code points, its configuration and whether `kern` is on.
type RunKey = (Vec<u32>, String, bool);

/// One font of a comparison.
struct Side {
    path: PathBuf,
    data: Vec<u8>,
    order: Vec<String>,
    gid_names: Vec<u32>,
    shaper: RefCell<hb::Shaper>,
    classifier: Option<JunctionClassifier>,
    outlines: Vec<Outline>,
    keys: RefCell<HashMap<u32, ShapeKey>>,
}

/// One placed piece of ink: its shape, its x and y, and its shape's origin x.
pub type Piece = (ShapeId, i64, i64, i64);

/// The two fonts of a comparison.
pub struct Fonts {
    sides: [Side; 2],
    pub names: Names,
    intern: RefCell<Intern>,
    runs: RefCell<HashMap<RunKey, Rc<[Run; 2]>>>,
    features: RefCell<HashMap<(String, bool), Rc<hb::Features>>>,
    facts: RefCell<[Option<SideFacts>; 2]>,
    characters: RefCell<[Option<Rc<Characters>>; 2]>,
}

/// Every glyph's facts in one font, by its name.
type SideFacts = Rc<HashMap<String, Facts>>;

/// What one font's character map gives: each code point's glyph, and each variation sequence's, none for one that keeps its base's.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Characters {
    pub points: BTreeMap<u32, String>,
    pub sequences: BTreeMap<(u32, u32), Option<String>>,
}

/// A font's character maps but the variation sequences, each by its platform and encoding.
pub type CharacterMaps = BTreeMap<(u16, u16), BTreeMap<u32, String>>;

/// The features a configuration turns on: none for `default`, else each `+`-joined tag once, in order.
pub fn features_for(config: &str) -> Vec<String> {
    let mut tags: Vec<String> = Vec::new();
    if config.is_empty() || config == "default" {
        return tags;
    }
    for tag in config.split('+') {
        if !tags.iter().any(|known| known == tag) {
            tags.push(tag.to_owned());
        }
    }
    tags
}

fn open_side(path: &Path, names: &mut Names) -> Result<Side, String> {
    let shown = path.display();
    let data = std::fs::read(path).map_err(|error| format!("{shown}: {error}"))?;
    let (order, classifier) = {
        let font = FontRef::new(&data).map_err(|error| format!("{shown}: not a font: {error}"))?;
        let order = layout::glyph_order(&font).map_err(|error| format!("{shown}: {error}"))?;
        (order, JunctionClassifier::new(&font).ok())
    };
    let mut seen = HashSet::new();
    if let Some(twice) = order.iter().find(|name| !seen.insert(name.as_str())) {
        return Err(format!("{shown}: the glyph order names {twice} twice"));
    }
    let shaper = hb::Shaper::open(path, ClusterLevel::MonotoneGraphemes)?;
    if shaper.glyph_count() as usize != order.len() {
        return Err(format!(
            "{shown}: HarfBuzz counts {} glyphs where the CFF charset names {}",
            shaper.glyph_count(),
            order.len()
        ));
    }
    let gid_names = order.iter().map(|name| names.intern(name)).collect();
    let outlines = draw_all(path, &data, &order)?;
    Ok(Side {
        path: path.to_owned(),
        data,
        order,
        gid_names,
        shaper: RefCell::new(shaper),
        classifier,
        outlines,
        keys: RefCell::new(HashMap::new()),
    })
}

/// Every glyph's outline, in glyph order ([`crate::review_outline::outlines`]).
fn draw_all(path: &Path, data: &[u8], order: &[String]) -> Result<Vec<Outline>, String> {
    crate::review_outline::outlines(data, order)
        .map_err(|error| format!("{}: {error}", path.display()))
}

/// A delta's lost or gained part: grid cells, or outlines placed on the font's units.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DeltaPart {
    Cells(Vec<(i64, i64)>),
    Outlines(Vec<Outline>),
}

impl DeltaPart {
    fn is_empty(&self) -> bool {
        match self {
            Self::Cells(cells) => cells.is_empty(),
            Self::Outlines(outlines) => outlines.is_empty(),
        }
    }

    fn py(&self) -> Py {
        match self {
            Self::Cells(cells) => Py::Tuple(
                cells
                    .iter()
                    .map(|&(column, row)| Py::pair(Py::Int(column), Py::Int(row)))
                    .collect(),
            ),
            Self::Outlines(outlines) => {
                Py::Tuple(outlines.iter().map(|outline| outline_py(outline)).collect())
            }
        }
    }
}

/// One configuration's ink delta ([`Fonts::config_diff`]): what only the before font paints, what only the after font paints, and the shift of the followers that only slid.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Delta {
    pub lost: DeltaPart,
    pub gained: DeltaPart,
    pub shift: i64,
}

impl Delta {
    pub fn identity() -> Self {
        Self {
            lost: DeltaPart::Cells(Vec::new()),
            gained: DeltaPart::Cells(Vec::new()),
            shift: 0,
        }
    }

    /// Whether this is the identity delta: nothing lost, nothing gained, nothing shifted.
    pub fn is_identity(&self) -> bool {
        self.lost.is_empty() && self.gained.is_empty() && self.shift == 0
    }

    pub fn repr(&self) -> Result<String, String> {
        Py::Tuple(vec![self.lost.py(), self.gained.py(), Py::Int(self.shift)]).repr()
    }

    /// The delta's digest: `d-` and the first twelve hexadecimal digits of the SHA-1 of its `repr`.
    pub fn digest(&self) -> Result<String, String> {
        Ok(format!("d-{}", &sha1_hex(self.repr()?.as_bytes())[..12]))
    }
}

impl Fonts {
    /// Opens the two fonts, the snapshot's and the new build's.
    pub fn open(before: &Path, after: &Path) -> Result<Self, String> {
        let mut names = Names::default();
        let sides = [
            open_side(before, &mut names)?,
            open_side(after, &mut names)?,
        ];
        Ok(Self {
            sides,
            names,
            intern: RefCell::new(Intern::default()),
            runs: RefCell::new(HashMap::new()),
            features: RefCell::new(HashMap::new()),
            facts: RefCell::new([None, None]),
            characters: RefCell::new([None, None]),
        })
    }

    pub fn path(&self, side: usize) -> &Path {
        &self.sides[side].path
    }

    /// One font file's bytes.
    pub fn data(&self, side: usize) -> &[u8] {
        &self.sides[side].data
    }

    pub fn order(&self, side: usize) -> &[String] {
        &self.sides[side].order
    }

    pub fn name(&self, id: u32) -> &str {
        self.names.name(id)
    }

    fn features(&self, config: &str, kerning: bool) -> Result<Rc<hb::Features>, String> {
        let key = (config.to_owned(), kerning);
        if let Some(found) = self.features.borrow().get(&key) {
            return Ok(Rc::clone(found));
        }
        let mut on = features_for(config);
        if kerning {
            on.retain(|tag| tag != "kern");
            on.push("kern".to_owned());
        }
        let on: Vec<&str> = on.iter().map(String::as_str).collect();
        let off: &[&str] = if kerning { &[] } else { &["kern"] };
        let features =
            Rc::new(hb::Features::new(&on, off).map_err(|error| format!("{config}: {error}"))?);
        self.features.borrow_mut().insert(key, Rc::clone(&features));
        Ok(features)
    }

    fn shape_side(
        &self,
        side: usize,
        text: &[u32],
        features: &hb::Features,
    ) -> Result<Run, String> {
        let font = &self.sides[side];
        let mut glyphs = Vec::new();
        font.shaper
            .borrow_mut()
            .shape(text, features, &mut glyphs)
            .map_err(|error| {
                format!(
                    "shaping {} in the {} font: {error}",
                    spelled(text),
                    SIDES[side]
                )
            })?;
        let mut run = Run::default();
        for glyph in &glyphs {
            let last = run.clusters.last().copied();
            if let Some(fault) = crate::review_scan::glyph_fault(glyph, last, font.order.len()) {
                return Err(format!(
                    "shaping {} in the {} font: {fault}",
                    spelled(text),
                    SIDES[side]
                ));
            }
            run.names.push(font.gid_names[glyph.id as usize]);
            run.ids.push(glyph.id);
            run.clusters.push(glyph.cluster);
            run.positions
                .push((glyph.x_offset, glyph.y_offset, glyph.x_advance));
        }
        Ok(run)
    }

    /// `text` shaped in both fonts under `config`, with `kern` off, or on when `kerning`, each shaped once.
    pub fn runs(&self, text: &[u32], config: &str, kerning: bool) -> Result<Rc<[Run; 2]>, String> {
        let key = (text.to_vec(), config.to_owned(), kerning);
        if let Some(found) = self.runs.borrow().get(&key) {
            return Ok(Rc::clone(found));
        }
        let features = self.features(config, kerning)?;
        let runs = Rc::new([
            self.shape_side(0, text, &features)
                .map_err(|error| format!("{config}: {error}"))?,
            self.shape_side(1, text, &features)
                .map_err(|error| format!("{config}: {error}"))?,
        ]);
        self.runs.borrow_mut().insert(key, Rc::clone(&runs));
        Ok(runs)
    }

    /// `text` shaped in both fonts as [`Fonts::runs`] shapes it, and not kept, for a probe of many texts.
    pub fn shape(&self, text: &[u32], config: &str, kerning: bool) -> Result<[Run; 2], String> {
        let features = self.features(config, kerning)?;
        Ok([
            self.shape_side(0, text, &features)?,
            self.shape_side(1, text, &features)?,
        ])
    }

    /// Where a run places each glyph: its x and y offset, and its advance less the glyph's own.
    pub fn placement(&self, side: usize, run: &Run) -> Result<Vec<(i64, i64, i64)>, String> {
        let facts = self.side_facts(side)?;
        run.names
            .iter()
            .zip(&run.positions)
            .map(|(&name, &(x, y, advance))| {
                let own = facts
                    .get(self.name(name))
                    .and_then(|facts| facts.metrics)
                    .map_or(0, |(advance, _)| advance);
                Ok((i64::from(x), i64::from(y), i64::from(advance) - own))
            })
            .collect()
    }

    /// How much wider the new font's run of `text` is than the accepted one's.
    pub fn width_delta(&self, text: &[u32], config: &str, kerning: bool) -> Result<i64, String> {
        let runs = self.runs(text, config, kerning)?;
        Ok(width(&runs[1]) - width(&runs[0]))
    }

    /// A glyph's outline in one font.
    pub fn outline(&self, side: usize, gid: u32) -> &[Seg] {
        &self.sides[side].outlines[gid as usize]
    }

    /// The glyph's shape and origin in one font, placed once.
    pub fn shape_key(&self, side: usize, gid: u32) -> Result<ShapeKey, String> {
        if let Some(found) = self.sides[side].keys.borrow().get(&gid) {
            return Ok(*found);
        }
        let key = self.intern.borrow_mut().place(self.outline(side, gid));
        self.sides[side].keys.borrow_mut().insert(gid, key);
        Ok(key)
    }

    /// Every glyph name both fonts have that does not draw alike, sorted.
    pub fn unlike(&self) -> Result<Vec<String>, String> {
        let after: HashMap<&str, usize> = self.sides[1]
            .order
            .iter()
            .enumerate()
            .map(|(at, name)| (name.as_str(), at))
            .collect();
        let mut found = Vec::new();
        for (before, name) in self.sides[0].order.iter().enumerate() {
            let Some(&other) = after.get(name.as_str()) else {
                continue;
            };
            let gids = [before, other]
                .map(|at| u32::try_from(at).expect("an order of fewer than 2^32 glyphs"));
            if self.shape_key(0, gids[0])? != self.shape_key(1, gids[1])? {
                found.push(name.clone());
            }
        }
        found.sort_unstable();
        Ok(found)
    }

    /// The junction between each pair of adjacent glyphs of a run: the lowest height they join at (`y5` of `y5+y8`), or `break`, every pair a break in a font with no classifier.
    pub fn junctions(&self, side: usize, run: &Run) -> Vec<String> {
        run.ids
            .windows(2)
            .map(|pair| match &self.sides[side].classifier {
                Some(classifier) => {
                    let token = classifier.classify(pair[0], pair[1]);
                    token.split('+').next().unwrap_or("").to_owned()
                }
                None => "break".to_owned(),
            })
            .collect()
    }

    /// One run's ink, in run order.
    pub fn run_ink(&self, side: usize, run: &Run) -> Result<Vec<Piece>, String> {
        let mut pieces = Vec::new();
        let mut pen: i64 = 0;
        for (&gid, &(x_offset, y_offset, x_advance)) in run.ids.iter().zip(&run.positions) {
            if let Some((shape, origin_x, origin_y)) = self.shape_key(side, gid)? {
                pieces.push((
                    shape,
                    pen + i64::from(x_offset) + origin_x,
                    i64::from(y_offset) + origin_y,
                    origin_x,
                ));
            }
            pen += i64::from(x_advance);
        }
        Ok(pieces)
    }

    fn sorted_pieces(pieces: &[Piece]) -> Vec<(ShapeId, i64, i64)> {
        let mut placed: Vec<(ShapeId, i64, i64)> = pieces
            .iter()
            .map(|&(shape, x, y, _)| (shape, x, y))
            .collect();
        placed.sort_unstable();
        placed
    }

    fn ink_pair(
        &self,
        text: &[u32],
        config: &str,
        kerning: bool,
    ) -> Result<[Vec<Piece>; 2], String> {
        let runs = self.runs(text, config, kerning)?;
        Ok([self.run_ink(0, &runs[0])?, self.run_ink(1, &runs[1])?])
    }

    /// Whether both fonts put the same ink in the same places, in runs as wide, under every configuration.
    pub fn ink_identical(
        &self,
        text: &[u32],
        configs: &[String],
        kerning: bool,
    ) -> Result<bool, String> {
        for config in configs {
            let [before, after] = self.ink_pair(text, config, kerning)?;
            if Self::sorted_pieces(&before) != Self::sorted_pieces(&after)
                || self.width_delta(text, config, kerning)? != 0
            {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// Whether every configuration's delta is the identity and its runs are as wide.
    pub fn picture_identical(
        &self,
        text: &[u32],
        configs: &[String],
        kerning: bool,
    ) -> Result<bool, String> {
        for config in configs {
            if !self.config_diff(text, config, kerning)?.is_identity()
                || self.width_delta(text, config, kerning)? != 0
            {
                return Ok(false);
            }
        }
        Ok(true)
    }

    fn piece_cells(&self, piece: &Piece) -> Option<Rc<BTreeSet<(i64, i64)>>> {
        let &(shape, x, y, _) = piece;
        let mut intern = self.intern.borrow_mut();
        if !intern.draws[shape as usize] {
            return Some(Rc::new(BTreeSet::new()));
        }
        let cells = intern.cells(shape)?;
        if x.rem_euclid(PIXEL) != 0 || y.rem_euclid(PIXEL) != 0 {
            return None;
        }
        let (column, row) = (x.div_euclid(PIXEL), y.div_euclid(PIXEL));
        Some(Rc::new(
            cells
                .iter()
                .map(|&(dx, dy)| (column + dx, row + dy))
                .collect(),
        ))
    }

    fn run_pictures(&self, pieces: &[Piece]) -> Option<Vec<Picture>> {
        pieces.iter().map(|piece| self.piece_cells(piece)).collect()
    }

    /// The ink delta under one configuration, read as the module doc's **Ink.** paragraph says.
    pub fn config_diff(&self, text: &[u32], config: &str, kerning: bool) -> Result<Delta, String> {
        let [before, after] = self.ink_pair(text, config, kerning)?;
        if Self::sorted_pieces(&before) == Self::sorted_pieces(&after) {
            return Ok(Delta::identity());
        }
        match (self.run_pictures(&before), self.run_pictures(&after)) {
            (Some(before_pictures), Some(after_pictures)) => {
                Ok(picture_diff(&before_pictures, &after_pictures))
            }
            _ => Ok(self.piece_diff(&before, &after)),
        }
    }

    /// What a run in one font draws, as the module doc's **Pictures.** paragraph says.
    pub fn picture_digest(&self, side: usize, run: &Run) -> Result<String, String> {
        let pieces = self.run_ink(side, run)?;
        let ink = match self.run_pictures(&pieces) {
            Some(pictures) => {
                let cells: BTreeSet<(i64, i64)> = pictures
                    .iter()
                    .flat_map(|picture| picture.iter().copied())
                    .collect();
                DeltaPart::Cells(cells.into_iter().collect())
            }
            None => {
                let intern = self.intern.borrow();
                let mut outlines: Vec<Outline> = pieces
                    .iter()
                    .map(|&(shape, x, y, _)| translate(&intern.values[shape as usize], x, y))
                    .collect();
                outlines.sort();
                DeltaPart::Outlines(outlines)
            }
        };
        Ok(sha256_hex(
            Py::pair(ink.py(), Py::Int(width(run))).repr()?.as_bytes(),
        ))
    }

    /// The digest of a glyph's facts in one font, or none where the font has no glyph of that name.
    pub fn facts_digest(&self, side: usize, name: &str) -> Result<Option<String>, String> {
        self.side_facts(side)?
            .get(name)
            .map(Facts::digest)
            .transpose()
    }

    fn piece_diff(&self, before: &[Piece], after: &[Piece]) -> Delta {
        let mut start = 0;
        while start < before.len() && start < after.len() && before[start] == after[start] {
            start += 1;
        }
        let mut stripped = 0;
        let mut shift: Option<i64> = None;
        while before.len() > stripped
            && after.len() > stripped
            && before.len() - 1 - stripped >= start
            && after.len() - 1 - stripped >= start
        {
            let (key_b, x_b, y_b, origin_b) = before[before.len() - 1 - stripped];
            let (key_a, x_a, y_a, origin_a) = after[after.len() - 1 - stripped];
            if key_b != key_a || y_b != y_a || origin_b != origin_a {
                break;
            }
            let dx = x_a - x_b;
            let uniform = *shift.get_or_insert(dx);
            if dx != uniform {
                break;
            }
            stripped += 1;
        }
        let shift = shift.unwrap_or(0);
        let middle = |pieces: &[Piece]| -> Vec<(ShapeId, i64, i64)> {
            pieces[start..pieces.len() - stripped]
                .iter()
                .map(|&(shape, x, y, _)| (shape, x, y))
                .collect()
        };
        let (middle_before, middle_after) = (middle(before), middle(after));
        let only = |ours: &[(ShapeId, i64, i64)], theirs: &[(ShapeId, i64, i64)]| {
            let mut counts: HashMap<(ShapeId, i64, i64), i64> = HashMap::new();
            for piece in theirs {
                *counts.entry(*piece).or_default() += 1;
            }
            let mut left = Vec::new();
            for piece in ours {
                let count = counts.entry(*piece).or_default();
                if *count > 0 {
                    *count -= 1;
                } else {
                    left.push(*piece);
                }
            }
            left
        };
        let before_only = only(&middle_before, &middle_after);
        let after_only = only(&middle_after, &middle_before);
        let empty = || DeltaPart::Outlines(Vec::new());
        if before_only.is_empty() && after_only.is_empty() {
            return Delta {
                lost: empty(),
                gained: empty(),
                shift,
            };
        }
        let intern = self.intern.borrow();
        let Some(x0) = before_only
            .iter()
            .chain(&after_only)
            .filter(|(shape, _, _)| intern.draws[*shape as usize])
            .map(|&(_, x, _)| x)
            .min()
        else {
            return Delta {
                lost: empty(),
                gained: empty(),
                shift,
            };
        };
        let normalize = |pieces: &[(ShapeId, i64, i64)]| {
            let mut outlines: Vec<Outline> = pieces
                .iter()
                .map(|&(shape, x, y)| translate(&intern.values[shape as usize], x - x0, y))
                .collect();
            outlines.sort();
            DeltaPart::Outlines(outlines)
        };
        Delta {
            lost: normalize(&before_only),
            gained: normalize(&after_only),
            shift,
        }
    }

    /// Each glyph name either font's best character map maps a code point to, with those code points, the lowest first.
    pub fn cmap_texts(&self) -> Result<BTreeMap<String, Vec<u32>>, String> {
        let mut found: BTreeMap<String, BTreeSet<u32>> = BTreeMap::new();
        for side in &self.sides {
            for (code, gid) in best_cmap(side)? {
                found
                    .entry(side.order[gid as usize].clone())
                    .or_default()
                    .insert(code);
            }
        }
        Ok(found
            .into_iter()
            .map(|(name, codes)| (name, codes.into_iter().collect()))
            .collect())
    }

    /// Every glyph both fonts name whose facts differ, sorted by name, as the module doc's **Glyph facts** paragraph says.
    pub fn glyph_changes(&self) -> Result<Vec<GlyphChange>, String> {
        if sha256_hex(&self.sides[0].data) == sha256_hex(&self.sides[1].data) {
            return Ok(Vec::new());
        }
        let facts = [self.side_facts(0)?, self.side_facts(1)?];
        let mut names: Vec<&String> = facts[0]
            .keys()
            .filter(|name| facts[1].contains_key(*name))
            .collect();
        names.sort_unstable();
        let mut changes = Vec::new();
        for name in names {
            let (old, new) = (&facts[0][name], &facts[1][name]);
            let mut differs: Vec<&'static str> = Vec::new();
            if old.outline != new.outline {
                differs.push("outline");
            }
            if old.metrics != new.metrics {
                differs.push("metrics");
            }
            if old.anchors != new.anchors {
                differs.push("anchors");
            }
            if !differs.is_empty() {
                changes.push(GlyphChange {
                    name: name.clone(),
                    old: old.digest()?,
                    new: new.digest()?,
                    differs,
                });
            }
        }
        Ok(changes)
    }

    /// Every glyph one font alone names, sorted by name, each `added` or `removed` and with its facts' digest in the font that has it and an empty one for the other.
    pub fn one_sided(&self) -> Result<Vec<GlyphChange>, String> {
        let facts = [self.side_facts(0)?, self.side_facts(1)?];
        let mut changes = Vec::new();
        for (side, kind) in ["removed", "added"].into_iter().enumerate() {
            for (name, held) in facts[side].iter() {
                if facts[1 - side].contains_key(name) {
                    continue;
                }
                let digest = held.digest()?;
                let (old, new) = if side == 0 {
                    (digest, String::new())
                } else {
                    (String::new(), digest)
                };
                changes.push(GlyphChange {
                    name: name.clone(),
                    old,
                    new,
                    differs: vec![kind],
                });
            }
        }
        changes.sort_unstable();
        Ok(changes)
    }

    /// What one font's best character map and its variation sequences give, read once.
    pub fn characters(&self, side: usize) -> Result<Rc<Characters>, String> {
        if let Some(found) = &self.characters.borrow()[side] {
            return Ok(Rc::clone(found));
        }
        let held = &self.sides[side];
        let mut found = Characters::default();
        for (code, gid) in best_cmap(held)? {
            found.points.insert(code, held.order[gid as usize].clone());
        }
        found.sequences = variation_sequences(held)?;
        let found = Rc::new(found);
        self.characters.borrow_mut()[side] = Some(Rc::clone(&found));
        Ok(found)
    }

    /// Every character map of one font but its variation sequences.
    pub fn character_maps(&self, side: usize) -> Result<CharacterMaps, String> {
        let held = &self.sides[side];
        let shown = held.path.display();
        let font = FontRef::new(&held.data).map_err(|error| format!("{shown}: {error}"))?;
        let cmap = font
            .cmap()
            .map_err(|error| format!("{shown}: the cmap table: {error}"))?;
        let mut maps = CharacterMaps::new();
        for record in cmap.encoding_records() {
            let subtable = record
                .subtable(cmap.offset_data())
                .map_err(|error| format!("{shown}: a cmap subtable: {error}"))?;
            if matches!(subtable, CmapSubtable::Format14(_)) {
                continue;
            }
            let mut points = BTreeMap::new();
            for (code, gid) in decoded_cmap(held, &subtable)? {
                points.insert(code, held.order[gid as usize].clone());
            }
            maps.insert((record.platform_id() as u16, record.encoding_id()), points);
        }
        Ok(maps)
    }

    /// Every glyph's facts in one font, read once.
    fn side_facts(&self, side: usize) -> Result<SideFacts, String> {
        if let Some(found) = &self.facts.borrow()[side] {
            return Ok(Rc::clone(found));
        }
        let facts = Rc::new(self.read_facts(side)?);
        self.facts.borrow_mut()[side] = Some(Rc::clone(&facts));
        Ok(facts)
    }

    fn read_facts(&self, side: usize) -> Result<HashMap<String, Facts>, String> {
        let font_side = &self.sides[side];
        let shown = font_side.path.display();
        let font = FontRef::new(&font_side.data).map_err(|error| format!("{shown}: {error}"))?;
        let hmtx = font
            .hmtx()
            .map_err(|error| format!("{shown}: the hmtx table: {error}"))?;
        let anchors = cursive_anchors(&font, &font_side.order)
            .map_err(|error| format!("{shown}: {error}"))?;
        let mut facts = HashMap::new();
        for (at, name) in font_side.order.iter().enumerate() {
            let gid = u32::try_from(at).expect("an order of fewer than 2^32 glyphs");
            let glyph = GlyphId::new(gid);
            let metrics = hmtx
                .advance(glyph)
                .zip(hmtx.side_bearing(glyph))
                .map(|(advance, bearing)| (i64::from(advance), i64::from(bearing)));
            let mut keyed = Vec::new();
            for pair in anchors.get(name).cloned().unwrap_or_default() {
                keyed.push((anchor_py(&pair).repr()?, pair));
            }
            keyed.sort();
            keyed.dedup();
            let pairs: Vec<AnchorPair> = keyed.into_iter().map(|(_, pair)| pair).collect();
            facts.insert(
                name.clone(),
                Facts {
                    outline: self.outline(side, gid).to_vec(),
                    metrics,
                    anchors: pairs,
                },
            );
        }
        Ok(facts)
    }
}

/// `text` as its code points, for a message.
pub fn spelled(text: &[u32]) -> String {
    let parts: Vec<String> = text.iter().map(|point| format!("{point:04X}")).collect();
    parts.join(" ")
}

/// One glyph that draws differently, or that one font alone has: its name, its facts' digest in each font, empty for a font without it, and what differs, of `outline`, `metrics` and `anchors`, in that order, or `added` or `removed` alone.
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct GlyphChange {
    pub name: String,
    pub old: String,
    pub new: String,
    pub differs: Vec<&'static str>,
}

type Anchor = Option<(i64, i64)>;
type AnchorPair = (Anchor, Anchor);

fn anchor_py(pair: &AnchorPair) -> Py {
    let one = |anchor: &Anchor| anchor.map_or(Py::None, |(x, y)| Py::pair(Py::Int(x), Py::Int(y)));
    Py::pair(one(&pair.0), one(&pair.1))
}

/// A glyph's facts in one font, its anchor pairs distinct and sorted by `repr`.
struct Facts {
    outline: Outline,
    metrics: Option<(i64, i64)>,
    anchors: Vec<AnchorPair>,
}

impl Facts {
    /// The SHA-256 of the `repr` of the facts as one (outline, metrics, anchors) tuple.
    fn digest(&self) -> Result<String, String> {
        let metrics = self.metrics.map_or(Py::None, |(advance, bearing)| {
            Py::pair(Py::Int(advance), Py::Int(bearing))
        });
        let anchors = Py::Tuple(self.anchors.iter().map(anchor_py).collect());
        Ok(sha256_hex(
            Py::Tuple(vec![outline_py(&self.outline), metrics, anchors])
                .repr()?
                .as_bytes(),
        ))
    }
}

/// What a contextual subtable in a format fontTools does not read (4 and up) is refused with.
const UNREAD_CONTEXT: &str =
    "a contextual GPOS subtable is in a format past 3, which fontTools and this reader do not read";

/// The lookups a contextual rule of `lookup` invokes, in formats 1 to 3.
fn invoked(lookup: &read_fonts::tables::gpos::PositionLookup<'_>) -> Result<Vec<u16>, String> {
    let error = |error: read_fonts::ReadError| error.to_string();
    let mut found = Vec::new();
    let mut take = |records: &[read_fonts::tables::layout::SequenceLookupRecord]| {
        found.extend(records.iter().map(|record| record.lookup_list_index()));
    };
    match lookup.subtables().map_err(error)? {
        PositionSubtables::Contextual(subtables) => {
            for subtable in subtables.iter() {
                match subtable.map_err(error)? {
                    SequenceContext::Format1(table) => {
                        for set in table.seq_rule_sets().iter().flatten() {
                            for rule in set.map_err(error)?.seq_rules().iter() {
                                take(rule.map_err(error)?.seq_lookup_records());
                            }
                        }
                    }
                    SequenceContext::Format2(table) => {
                        for set in table.class_seq_rule_sets().iter().flatten() {
                            for rule in set.map_err(error)?.class_seq_rules().iter() {
                                take(rule.map_err(error)?.seq_lookup_records());
                            }
                        }
                    }
                    SequenceContext::Format3(table) => take(table.seq_lookup_records()),
                    _ => return Err(UNREAD_CONTEXT.to_owned()),
                }
            }
        }
        PositionSubtables::ChainContextual(subtables) => {
            for subtable in subtables.iter() {
                match subtable.map_err(error)? {
                    ChainedSequenceContext::Format1(table) => {
                        for set in table.chained_seq_rule_sets().iter().flatten() {
                            for rule in set.map_err(error)?.chained_seq_rules().iter() {
                                take(rule.map_err(error)?.seq_lookup_records());
                            }
                        }
                    }
                    ChainedSequenceContext::Format2(table) => {
                        for set in table.chained_class_seq_rule_sets().iter().flatten() {
                            for rule in set.map_err(error)?.chained_class_seq_rules().iter() {
                                take(rule.map_err(error)?.seq_lookup_records());
                            }
                        }
                    }
                    ChainedSequenceContext::Format3(table) => take(table.seq_lookup_records()),
                    _ => return Err(UNREAD_CONTEXT.to_owned()),
                }
            }
        }
        _ => {}
    }
    Ok(found)
}

/// Each glyph's cursive anchor pairs, from every cursive lookup the `kern` feature alone does not reach, without the lookup each sits in.
///
/// This walk restates part of `layout.rs`'s `JunctionClassifier`, a pin checker file, which `fingerprint.PIN_CHECKER_FILES` puts in the build's `pipeline_code` stamp; sharing the code would put the review corpus's in that stamp, so each keeps its own.
fn cursive_anchors(
    font: &FontRef<'_>,
    order: &[String],
) -> Result<HashMap<String, Vec<AnchorPair>>, String> {
    let mut anchors: HashMap<String, Vec<AnchorPair>> = HashMap::new();
    let Ok(gpos) = font.gpos() else {
        return Ok(anchors);
    };
    fn error(what: &str) -> impl Fn(read_fonts::ReadError) -> String + '_ {
        move |error| format!("{what}: {error}")
    }
    let lookups = gpos.lookup_list().map_err(error("the GPOS lookup list"))?;
    let lookups: Vec<_> = lookups
        .lookups()
        .iter()
        .map(|lookup| lookup.map_err(error("a GPOS lookup")))
        .collect::<Result<_, _>>()?;
    let features = gpos
        .feature_list()
        .map_err(error("the GPOS feature list"))?;
    let kern = Tag::new(b"kern");
    let (mut kern_roots, mut other_roots) = (Vec::new(), Vec::new());
    for record in features.feature_records() {
        let feature = record
            .feature(features.offset_data())
            .map_err(error("a GPOS feature"))?;
        let roots = if record.feature_tag() == kern {
            &mut kern_roots
        } else {
            &mut other_roots
        };
        roots.extend(
            feature
                .lookup_list_indices()
                .iter()
                .map(|index| index.get()),
        );
    }
    let reached = |roots: &[u16]| -> Result<HashSet<u16>, String> {
        let mut seen = HashSet::new();
        let mut queue = roots.to_vec();
        while let Some(index) = queue.pop() {
            if usize::from(index) >= lookups.len() || !seen.insert(index) {
                continue;
            }
            queue.extend(invoked(&lookups[usize::from(index)])?);
        }
        Ok(seen)
    };
    let others = reached(&other_roots)?;
    let dropped: HashSet<u16> = reached(&kern_roots)?
        .into_iter()
        .filter(|index| !others.contains(index))
        .collect();
    for (index, lookup) in lookups.iter().enumerate() {
        if dropped.contains(&u16::try_from(index).unwrap_or(u16::MAX)) {
            continue;
        }
        let PositionSubtables::Cursive(subtables) = lookup
            .subtables()
            .map_err(error("a GPOS lookup's subtables"))?
        else {
            continue;
        };
        for subtable in subtables.iter() {
            let CursivePos::Format1(subtable) = subtable.map_err(error("a cursive subtable"))?
            else {
                return Err(
                    "a cursive lookup has a format 2 subtable, which this reader does not read"
                        .to_owned(),
                );
            };
            let coverage = subtable.coverage().map_err(error("a cursive coverage"))?;
            let data = subtable.offset_data();
            for (glyph, record) in coverage.iter().zip(subtable.entry_exit_record()) {
                let anchor = |found: Option<
                    Result<read_fonts::tables::gpos::AnchorTable<'_>, read_fonts::ReadError>,
                >|
                 -> Result<Anchor, String> {
                    found
                        .transpose()
                        .map(|anchor| {
                            anchor.map(|anchor| {
                                (
                                    i64::from(anchor.x_coordinate()),
                                    i64::from(anchor.y_coordinate()),
                                )
                            })
                        })
                        .map_err(error("a cursive anchor"))
                };
                let name = order.get(glyph.to_u32() as usize).ok_or_else(|| {
                    format!(
                        "a cursive coverage lists glyph {}, past the glyph order",
                        glyph.to_u32()
                    )
                })?;
                anchors.entry(name.clone()).or_default().push((
                    anchor(record.entry_anchor(data))?,
                    anchor(record.exit_anchor(data))?,
                ));
            }
        }
    }
    Ok(anchors)
}

/// A run's width, the sum of its advances.
fn width(run: &Run) -> i64 {
    run.positions
        .iter()
        .map(|&(_, _, advance)| i64::from(advance))
        .sum()
}

/// The variation sequences of a font's format 14 subtables: a default one keeps its base's glyph, and any other names its own.
fn variation_sequences(side: &Side) -> Result<BTreeMap<(u32, u32), Option<String>>, String> {
    let shown = side.path.display();
    let font = FontRef::new(&side.data).map_err(|error| format!("{shown}: {error}"))?;
    let cmap = font
        .cmap()
        .map_err(|error| format!("{shown}: the cmap table: {error}"))?;
    let error = |error: read_fonts::ReadError| format!("{shown}: a cmap subtable: {error}");
    let mut found = BTreeMap::new();
    for record in cmap.encoding_records() {
        let CmapSubtable::Format14(table) = record.subtable(cmap.offset_data()).map_err(error)?
        else {
            continue;
        };
        for selector in table.var_selector() {
            let code = selector.var_selector().to_u32();
            if let Some(ranges) = selector.default_uvs(table.offset_data()) {
                for range in ranges.map_err(error)?.ranges() {
                    let start = range.start_unicode_value().to_u32();
                    for base in start..=start + u32::from(range.additional_count()) {
                        found.insert((base, code), None);
                    }
                }
            }
            if let Some(mappings) = selector.non_default_uvs(table.offset_data()) {
                for mapping in mappings.map_err(error)?.uvs_mapping() {
                    let gid = mapping.glyph_id();
                    let name = side.order.get(usize::from(gid)).ok_or_else(|| {
                        format!(
                            "{shown}: a variation sequence names glyph {gid}, past the glyph order"
                        )
                    })?;
                    found.insert((mapping.unicode_value().to_u32(), code), Some(name.clone()));
                }
            }
        }
    }
    Ok(found)
}

/// The best character map's (code, glyph id) pairs, as fontTools decodes it ([`Fonts::cmap_texts`]); a later pair for a code overrides an earlier one.
fn best_cmap(side: &Side) -> Result<Vec<(u32, u32)>, String> {
    const PREFERENCES: [(u16, u16); 8] = [
        (3, 10),
        (0, 6),
        (0, 4),
        (3, 1),
        (0, 3),
        (0, 2),
        (0, 1),
        (0, 0),
    ];
    let shown = side.path.display();
    let font = FontRef::new(&side.data).map_err(|error| format!("{shown}: {error}"))?;
    let cmap = font
        .cmap()
        .map_err(|error| format!("{shown}: the cmap table: {error}"))?;
    let records = cmap.encoding_records();
    let Some(record) = PREFERENCES.iter().find_map(|&(platform, encoding)| {
        records.iter().find(|record| {
            record.platform_id() as u16 == platform && record.encoding_id() == encoding
        })
    }) else {
        return Ok(Vec::new());
    };
    let subtable = record
        .subtable(cmap.offset_data())
        .map_err(|error| format!("{shown}: a cmap subtable: {error}"))?;
    decoded_cmap(side, &subtable)
}

/// A format 4 or 12 subtable's (code, glyph id) pairs, by code.
fn decoded_cmap(side: &Side, subtable: &CmapSubtable<'_>) -> Result<Vec<(u32, u32)>, String> {
    let shown = side.path.display();
    let mut codes: BTreeMap<u32, u32> = BTreeMap::new();
    match subtable {
        CmapSubtable::Format4(table) => {
            let (ends, starts, deltas, offsets, glyphs) = (
                table.end_code(),
                table.start_code(),
                table.id_delta(),
                table.id_range_offsets(),
                table.glyph_id_array(),
            );
            let segments = starts.len();
            for at in 0..segments.saturating_sub(1) {
                let start = u32::from(starts[at].get());
                let end = u32::from(ends[at].get());
                let delta = i64::from(deltas[at].get());
                let offset = i64::from(offsets[at].get());
                for code in start..=end {
                    let gid = if offset == 0 {
                        (i64::from(code) + delta) & 0xFFFF
                    } else {
                        let index = offset / 2 - i64::from(start)
                            + i64::try_from(at).expect("a segment count fits")
                            - i64::try_from(segments).expect("a segment count fits")
                            + i64::from(code);
                        let value = usize::try_from(index)
                            .ok()
                            .and_then(|index| glyphs.get(index))
                            .ok_or_else(|| format!("{shown}: a format 4 cmap segment reads past its glyph index array"))?
                            .get();
                        if value == 0 {
                            0
                        } else {
                            (i64::from(value) + delta) & 0xFFFF
                        }
                    };
                    codes.insert(code, u32::try_from(gid).expect("masked to 16 bits"));
                }
            }
        }
        CmapSubtable::Format12(table) => {
            for group in table.groups() {
                let (start, end, first) = (
                    group.start_char_code(),
                    group.end_char_code(),
                    group.start_glyph_id(),
                );
                for code in start..=end {
                    codes.insert(code, first + (code - start));
                }
            }
        }
        _ => {
            return Err(format!(
                "{shown}: a cmap subtable the review corpus reads is in a format it does not read"
            ));
        }
    }
    let mut pairs = Vec::with_capacity(codes.len());
    for (code, gid) in codes {
        if gid as usize >= side.order.len() {
            return Err(format!(
                "{shown}: the cmap maps U+{code:04X} to glyph {gid}, past the glyph order"
            ));
        }
        pairs.push((code, gid));
    }
    Ok(pairs)
}

/// The pixel delta of two runs' pictures: the longest tail of pieces whose after union is the before union moved by whole columns is put back by that move, which is the shift, and the cells only the before union and only the after union fill are moved so the least column of either is 0.
fn picture_diff(before: &[Rc<BTreeSet<(i64, i64)>>], after: &[Rc<BTreeSet<(i64, i64)>>]) -> Delta {
    let (mut tail, mut shift) = (0usize, 0i64);
    let mut before_tail: BTreeSet<(i64, i64)> = BTreeSet::new();
    let mut after_tail: BTreeSet<(i64, i64)> = BTreeSet::new();
    for k in 1..=before.len().min(after.len()) {
        before_tail.extend(before[before.len() - k].iter().copied());
        after_tail.extend(after[after.len() - k].iter().copied());
        let (Some(after_min), Some(before_min)) = (
            after_tail.iter().map(|cell| cell.0).min(),
            before_tail.iter().map(|cell| cell.0).min(),
        ) else {
            continue;
        };
        let dx = after_min - before_min;
        let moved: BTreeSet<(i64, i64)> = after_tail
            .iter()
            .map(|&(column, row)| (column - dx, row))
            .collect();
        if moved == before_tail {
            (tail, shift) = (k, dx);
        }
    }
    let before_picture: BTreeSet<(i64, i64)> = before
        .iter()
        .flat_map(|cells| cells.iter().copied())
        .collect();
    let head = after.len() - tail;
    let mut after_picture: BTreeSet<(i64, i64)> = after[..head]
        .iter()
        .flat_map(|cells| cells.iter().copied())
        .collect();
    after_picture.extend(
        after[head..]
            .iter()
            .flat_map(|cells| cells.iter().map(|&(column, row)| (column - shift, row))),
    );
    let lost: Vec<(i64, i64)> = before_picture.difference(&after_picture).copied().collect();
    let gained: Vec<(i64, i64)> = after_picture.difference(&before_picture).copied().collect();
    let Some(x0) = lost.iter().chain(&gained).map(|cell| cell.0).min() else {
        return Delta {
            lost: DeltaPart::Cells(Vec::new()),
            gained: DeltaPart::Cells(Vec::new()),
            shift,
        };
    };
    let moved = |cells: Vec<(i64, i64)>| {
        let mut cells: Vec<(i64, i64)> = cells
            .into_iter()
            .map(|(column, row)| (column - x0, row))
            .collect();
        cells.sort_unstable();
        DeltaPart::Cells(cells)
    };
    Delta {
        lost: moved(lost),
        gained: moved(gained),
        shift,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn square(x: i64, y: i64, side: i64) -> Outline {
        let point = |x, y| vec![(x, y)];
        vec![
            Seg {
                op: Op::MoveTo,
                points: point(x, y),
            },
            Seg {
                op: Op::LineTo,
                points: point(x + side, y),
            },
            Seg {
                op: Op::LineTo,
                points: point(x + side, y + side),
            },
            Seg {
                op: Op::LineTo,
                points: point(x, y + side),
            },
            Seg {
                op: Op::ClosePath,
                points: Vec::new(),
            },
        ]
    }

    /// A pixel square fills its one cell, a two-pixel one its four, a contour left open, a curve and an off-grid vertex none.
    #[test]
    fn a_rectilinear_outline_fills_its_cells() {
        assert_eq!(
            rectilinear_cells(&square(50, 100, 50)),
            Some(BTreeSet::from([(1, 2)]))
        );
        assert_eq!(
            rectilinear_cells(&square(-50, 0, 100)),
            Some(BTreeSet::from([(-1, 0), (0, 0), (-1, 1), (0, 1)]))
        );
        let mut open = square(0, 0, 50);
        open.pop();
        assert_eq!(rectilinear_cells(&open), None);
        assert_eq!(rectilinear_cells(&square(25, 0, 50)), None);
        let curve = vec![
            Seg {
                op: Op::MoveTo,
                points: vec![(0, 0)],
            },
            Seg {
                op: Op::CurveTo,
                points: vec![(0, 50), (50, 50), (50, 0)],
            },
            Seg {
                op: Op::ClosePath,
                points: Vec::new(),
            },
        ];
        assert_eq!(rectilinear_cells(&curve), None);
    }

    /// The picture delta puts a slid tail back: a follower that moved one column right with nothing else changed is the shift alone, and a lost pixel before it stays in the delta, its leftmost column at 0.
    #[test]
    fn a_slid_tail_is_a_shift_and_a_lost_pixel_stays() {
        let cells = |list: &[(i64, i64)]| Rc::new(list.iter().copied().collect::<BTreeSet<_>>());
        let before = [cells(&[(0, 0), (1, 0)]), cells(&[(3, 0)])];
        let after = [cells(&[(0, 0)]), cells(&[(4, 0)])];
        let delta = picture_diff(&before, &after);
        assert_eq!(delta.repr().as_deref(), Ok("(((0, 0),), (), 1)"));
        let slid = picture_diff(
            &[cells(&[(0, 0)]), cells(&[(3, 0)])],
            &[cells(&[(0, 0)]), cells(&[(5, 0)])],
        );
        assert_eq!(slid.repr().as_deref(), Ok("((), (), 2)"));
        assert!(!slid.is_identity());
        assert_eq!(Delta::identity().repr().as_deref(), Ok("((), (), 0)"));
        assert_eq!(Delta::identity().digest().as_deref(), Ok("d-f923c43ec75a"));
    }

    /// An outline's `repr` is that of fontTools' `RecordingPen.value` made a tuple.
    #[test]
    fn an_outline_reprs_as_the_recording_pen_records_it() {
        assert_eq!(
            outline_py(&square(0, 0, 50)[..2]).repr().as_deref(),
            Ok("(('moveTo', ((0, 0),)), ('lineTo', ((50, 0),)))")
        );
        assert_eq!(outline_py(&[]).repr().as_deref(), Ok("()"));
    }

    /// `default` turns on no feature, and any other configuration each of its `+`-joined tags once, in order.
    #[test]
    fn a_configuration_names_its_features() {
        assert!(features_for("default").is_empty());
        assert_eq!(features_for("ss03+ss05"), ["ss03", "ss05"]);
        assert_eq!(features_for("ss03+ss03"), ["ss03"]);
    }

    /// The outline of closed contours, each a `moveTo`, a `lineTo` to each later point and a `closePath`.
    fn closed(contours: &[&[(i64, i64)]]) -> Outline {
        let mut outline = Vec::new();
        for contour in contours {
            outline.push(Seg {
                op: Op::MoveTo,
                points: vec![contour[0]],
            });
            outline.extend(contour[1..].iter().map(|&point| Seg {
                op: Op::LineTo,
                points: vec![point],
            }));
            outline.push(Seg {
                op: Op::ClosePath,
                points: Vec::new(),
            });
        }
        outline
    }

    fn cells(list: &[(i64, i64)]) -> Option<BTreeSet<(i64, i64)>> {
        Some(list.iter().copied().collect())
    }

    /// A two-column, three-row block fills its six cells.
    #[test]
    fn a_block_fills_its_six_cells() {
        let outline = closed(&[&[(0, 0), (100, 0), (100, 150), (0, 150)]]);
        assert_eq!(
            rectilinear_cells(&outline),
            cells(&[(0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2)])
        );
    }

    /// A single concave contour, as a stroke turning a corner compiles to, fills the cells its outline encloses, not its bounding box.
    #[test]
    fn an_l_shape_fills_its_outline_not_its_bounding_box() {
        let outline = closed(&[&[(0, 0), (100, 0), (100, 50), (50, 50), (50, 150), (0, 150)]]);
        assert_eq!(
            rectilinear_cells(&outline),
            cells(&[(0, 0), (1, 0), (0, 1), (0, 2)])
        );
    }

    /// Two contours wound in opposite directions, as a closed loop's counter is drawn: the winding number cancels inside the hole, so the cells are the ring.
    #[test]
    fn a_donuts_hole_stays_empty() {
        let outer: &[(i64, i64)] = &[(0, 0), (200, 0), (200, 200), (0, 200)];
        let hole: &[(i64, i64)] = &[(50, 50), (50, 150), (150, 150), (150, 50)];
        let ring: BTreeSet<(i64, i64)> = (0..4)
            .flat_map(|column| (0..4).map(move |row| (column, row)))
            .filter(|&(column, row)| !((1..=2).contains(&column) && (1..=2).contains(&row)))
            .collect();
        assert_eq!(rectilinear_cells(&closed(&[outer, hole])), Some(ring));
    }

    /// Two contours wound in the same direction: the overlap has winding number two and stays filled, so crossing strokes leave no hole, and the shared column is filled once.
    #[test]
    fn two_overlapping_rectangles_fill_their_union() {
        let left: &[(i64, i64)] = &[(0, 0), (100, 0), (100, 100), (0, 100)];
        let right: &[(i64, i64)] = &[(50, 0), (150, 0), (150, 100), (50, 100)];
        assert_eq!(
            rectilinear_cells(&closed(&[left, right])),
            cells(&[(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)])
        );
    }

    /// An outline with anything but straight grid edges has no cells, which leaves its window to a human.
    #[test]
    fn a_curve_has_no_cells() {
        let outline = vec![
            Seg {
                op: Op::MoveTo,
                points: vec![(0, 0)],
            },
            Seg {
                op: Op::CurveTo,
                points: vec![(50, 100), (100, 100), (100, 0)],
            },
            Seg {
                op: Op::ClosePath,
                points: Vec::new(),
            },
        ];
        assert_eq!(rectilinear_cells(&outline), None);
    }

    /// A rectangle three and a half pixels tall is rectilinear but off the grid, so a cell center could lie on an edge: it has no cells rather than rounded ones.
    #[test]
    fn an_off_grid_height_has_no_cells() {
        let outline = closed(&[&[(0, 0), (100, 0), (100, 175), (0, 175)]]);
        assert_eq!(rectilinear_cells(&outline), None);
    }

    /// A contour that is never closed has no cells rather than an empty picture: a CFF outline has no open contour, so an open one is not the kind of outline the grid reading handles.
    #[test]
    fn an_unclosed_contour_has_no_cells() {
        let mut outline = closed(&[&[(0, 0), (100, 0), (100, 150)]]);
        outline.pop();
        assert_eq!(rectilinear_cells(&outline), None);
    }

    /// The repository's root, two directories above the crate.
    fn repo() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
    }

    /// The frozen `before` font beside the review fixtures (`engine/review/fixtures/README.md`).
    fn before_font() -> PathBuf {
        repo().join("engine/review/fixtures/ink/before.otf")
    }

    /// The frozen mini bundle's font.
    fn mini_font() -> PathBuf {
        repo().join("engine/review/fixtures/mini/Senior-Regular.otf")
    }

    /// A font `engine/sweep-rs/tests/fixtures/make_review_ink.py` writes, whose docstring says what each holds.
    fn ink_font(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/review-ink")
            .join(name)
    }

    fn open(before: &Path, after: &Path) -> Fonts {
        Fonts::open(before, after).unwrap_or_else(|error| panic!("{error}"))
    }

    fn configs(list: &[&str]) -> Vec<String> {
        list.iter().map(|&config| config.to_owned()).collect()
    }

    /// The cells one font paints for the whole text under a configuration, the union of every piece's picture, or none when a piece has no picture.
    fn run_cells(
        fonts: &Fonts,
        side: usize,
        text: &[u32],
        config: &str,
    ) -> Option<BTreeSet<(i64, i64)>> {
        let runs = fonts.runs(text, config, false).expect("the text shapes");
        let ink = fonts.run_ink(side, &runs[side]).expect("the run is inked");
        let pictures = fonts.run_pictures(&ink)?;
        Some(
            pictures
                .iter()
                .flat_map(|cells| cells.iter().copied())
                .collect(),
        )
    }

    /// The reference picture reading of one configuration: the pieces are the same, or both fonts' whole-run cell unions are.
    fn picture_equal(fonts: &Fonts, text: &[u32], config: &str) -> bool {
        if fonts
            .ink_identical(text, &configs(&[config]), false)
            .expect("the text shapes")
        {
            return true;
        }
        let before = run_cells(fonts, 0, text, config);
        before.is_some() && before == run_cells(fonts, 1, text, config)
    }

    /// The marker text: the space, then ·A and the inset ·B.
    const MARKER_TEXT: [u32; 3] = [0x20, 0xE001, 0xE002];

    /// A run's names are the whole shaped run, the inkless space included, so a caller can compare it with a recorded glyph list, while its ink holds a piece only for ·A and ·B, each at its placed position with the own-frame origin that tells two glyphs drawing the same strokes from different frames apart.
    #[test]
    fn a_run_keeps_the_inkless_markers_its_ink_leaves_out() {
        let marker = ink_font("marker.otf");
        let fonts = open(&marker, &marker);
        let runs = fonts
            .runs(&MARKER_TEXT, "default", false)
            .expect("the text shapes");
        let names: Vec<&str> = runs[0].names.iter().map(|&id| fonts.name(id)).collect();
        assert_eq!(names, ["space", "qsA", "qsB"]);
        let ink = fonts.run_ink(0, &runs[0]).expect("the run is inked");
        let placed: Vec<(i64, i64, i64)> = ink
            .iter()
            .map(|&(_, x, y, origin)| (x, y, origin))
            .collect();
        assert_eq!(placed, [(100, 0, 0), (250, 0, 50)]);
    }

    /// A run's ink holds one piece for each of the run's glyphs with a shape, in run order, each piece that glyph's shape and no name, which keeps glyph names out of every piece comparison: the marker run's inked glyphs are ·A and ·B, and its pieces are their shapes.
    #[test]
    fn a_runs_ink_is_its_inked_glyphs_without_their_names() {
        let marker = ink_font("marker.otf");
        let fonts = open(&marker, &marker);
        let runs = fonts
            .runs(&MARKER_TEXT, "default", false)
            .expect("the text shapes");
        let mut inked = Vec::new();
        for (&name, &gid) in runs[0].names.iter().zip(&runs[0].ids) {
            if let Some((shape, _, _)) = fonts.shape_key(0, gid).expect("a glyph is keyed") {
                inked.push((fonts.name(name), shape));
            }
        }
        let ink = fonts.run_ink(0, &runs[0]).expect("the run is inked");
        assert_eq!(
            inked.iter().map(|&(name, _)| name).collect::<Vec<_>>(),
            ["qsA", "qsB"]
        );
        assert_eq!(
            ink.iter().map(|piece| piece.0).collect::<Vec<_>>(),
            inked.iter().map(|&(_, shape)| shape).collect::<Vec<_>>()
        );
    }

    /// ·A and ·C draw the same outline at the same advance under different names, so in each font they put down the same ink.
    #[test]
    fn a_runs_ink_is_blind_to_the_glyph_name() {
        let marker = ink_font("marker.otf");
        let fonts = open(&marker, &marker);
        let a = fonts.runs(&[0xE001], "default", false).expect("·A shapes");
        let c = fonts.runs(&[0xE003], "default", false).expect("·C shapes");
        for side in 0..2 {
            assert_ne!(a[side].names, c[side].names);
            assert_eq!(
                fonts.run_ink(side, &a[side]).expect("·A is inked"),
                fonts.run_ink(side, &c[side]).expect("·C is inked")
            );
        }
    }

    /// A shape's cells are indexed from its own leftmost, lowest point, not from where it is placed, so one reading serves every placement of the shape in both fonts: ·B, inset 50 units in its own frame, fills the two-column, three-row block from cell (0, 0).
    #[test]
    fn the_intern_reads_a_shape_in_its_own_frame() {
        let marker = ink_font("marker.otf");
        let fonts = open(&marker, &marker);
        let runs = fonts.runs(&[0xE002], "default", false).expect("·B shapes");
        let ink = fonts.run_ink(0, &runs[0]).expect("·B is inked");
        let [(shape, x, _, origin)] = ink[..] else {
            panic!("·B is one piece: {ink:?}");
        };
        assert_eq!((x, origin), (50, 50));
        assert_eq!(
            fonts.intern.borrow_mut().cells(shape).as_deref(),
            cells(&[(0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2)]).as_ref()
        );
    }

    /// The overlap fonts' text, ·A then ·B.
    const OVERLAP_TEXT: [u32; 2] = [0xE001, 0xE002];

    /// The case picture identity is for: before, ·A's second column is drawn again by ·B's first; after, ·A keeps it and ·B drops its overlapping half. The pieces differ, but both fonts paint the same nine cells, so the delta is the identity and the picture check approves: the column ·B gives up is one ·A still paints, and the delta is read over the window's union, not over the pieces that changed.
    #[test]
    fn picture_identity_sees_through_an_overlap_removal() {
        let fonts = open(
            &ink_font("overlap-before.otf"),
            &ink_font("overlap-after.otf"),
        );
        let default = configs(&["default"]);
        assert!(
            !fonts
                .ink_identical(&OVERLAP_TEXT, &default, false)
                .expect("shapes")
        );
        assert!(
            fonts
                .config_diff(&OVERLAP_TEXT, "default", false)
                .expect("shapes")
                .is_identity()
        );
        assert!(
            fonts
                .picture_identical(&OVERLAP_TEXT, &default, false)
                .expect("shapes")
        );
        let picture: BTreeSet<(i64, i64)> = (0..3)
            .flat_map(|column| (0..3).map(move |row| (column, row)))
            .collect();
        for side in 0..2 {
            assert_eq!(
                run_cells(&fonts, side, &OVERLAP_TEXT, "default").as_ref(),
                Some(&picture)
            );
        }
    }

    /// The same picture in a wider run is a change: what follows ·B lands a column later, so neither check approves it, though the delta is the identity.
    #[test]
    fn neither_identity_holds_for_a_run_that_is_wider() {
        let default = configs(&["default"]);
        for before in ["overlap-before.otf", "overlap-after.otf"] {
            let fonts = open(&ink_font(before), &ink_font("overlap-wider.otf"));
            assert!(
                fonts
                    .config_diff(&OVERLAP_TEXT, "default", false)
                    .expect("shapes")
                    .is_identity(),
                "{before}"
            );
            assert_eq!(
                fonts.width_delta(&OVERLAP_TEXT, "default", false),
                Ok(PIXEL)
            );
            assert_eq!(
                fonts.ink_identical(&OVERLAP_TEXT, &default, false),
                Ok(false)
            );
            assert_eq!(
                fonts.picture_identical(&OVERLAP_TEXT, &default, false),
                Ok(false)
            );
        }
    }

    /// A placement or an outline off the grid has no picture, so the picture check does not approve it: an advance a half pixel off and an edge a half pixel off each leave the window to a human, and the delta is the outline delta, which is never the identity for pieces that differ.
    #[test]
    fn picture_identity_fails_closed_off_the_grid() {
        let default = configs(&["default"]);
        for after in ["overlap-slid.otf", "overlap-torn.otf"] {
            let fonts = open(&ink_font("overlap-before.otf"), &ink_font(after));
            assert_eq!(
                run_cells(&fonts, 1, &OVERLAP_TEXT, "default"),
                None,
                "{after}"
            );
            assert!(
                !fonts
                    .picture_identical(&OVERLAP_TEXT, &default, false)
                    .expect("shapes"),
                "{after}"
            );
            let delta = fonts
                .config_diff(&OVERLAP_TEXT, "default", false)
                .expect("shapes");
            assert!(!delta.is_identity(), "{after}");
            assert!(
                matches!(
                    (&delta.lost, &delta.gained),
                    (DeltaPart::Outlines(_), DeltaPart::Outlines(_))
                ),
                "{after}: {delta:?}"
            );
        }
    }

    /// The tuck fonts' ·At·J'ai.
    const TUCK_ALONE: [u32; 2] = [0xE002, 0xE003];
    /// ·Fee·At·J'ai.
    const TUCKED_WINDOW: [u32; 3] = [0xE001, 0xE002, 0xE003];
    /// ·Fee, the plain ·At, ·J'ai.
    const PLAIN_WINDOW: [u32; 3] = [0xE001, 0xE004, 0xE003];
    /// The delta of ·Fee a column shorter: its lost column, and the tail after it pulled back one column.
    const FEE_SHORTENED: &str = "(((0, 0), (0, 1), (0, 2)), (), -1)";

    /// ·At·J'ai alone: the pieces differ and the picture does not, so the delta is the identity and the picture check approves the window.
    #[test]
    fn a_tuck_alone_is_the_identity_delta() {
        let fonts = open(&ink_font("tuck-before.otf"), &ink_font("tuck-after.otf"));
        let default = configs(&["default"]);
        assert!(
            !fonts
                .ink_identical(&TUCK_ALONE, &default, false)
                .expect("shapes")
        );
        assert!(
            fonts
                .config_diff(&TUCK_ALONE, "default", false)
                .expect("shapes")
                .is_identity()
        );
        assert!(
            fonts
                .picture_identical(&TUCK_ALONE, &default, false)
                .expect("shapes")
        );
    }

    /// ·Fee is a column shorter, and the ·At·J'ai tuck is in the tail after it. The after tail is the before tail one column left with no pixel different, so it is pulled back, and what remains is the shortened ·Fee: the same delta and digest as the window with the plain ·At, so both windows share one cluster.
    #[test]
    fn a_tuck_beside_a_real_change_keeps_the_real_changes_digest() {
        let fonts = open(&ink_font("tuck-before.otf"), &ink_font("tuck-after.otf"));
        let tucked = fonts
            .config_diff(&TUCKED_WINDOW, "default", false)
            .expect("shapes");
        let plain = fonts
            .config_diff(&PLAIN_WINDOW, "default", false)
            .expect("shapes");
        assert_eq!(tucked.repr().as_deref(), Ok(FEE_SHORTENED));
        assert_eq!(tucked, plain);
        assert_eq!(tucked.digest(), plain.digest());
        assert!(
            !fonts
                .picture_identical(&TUCKED_WINDOW, &configs(&["default"]), false)
                .expect("shapes")
        );
    }

    /// The same change to ·At beside a ·J'ai that no longer reaches the column leaves a real hole, and the delta is that hole, a column lost with no shift, not the shortened ·Fee: the delta is read from the window's painted union, so a change that is usually invisible shows where it leaves a hole.
    #[test]
    fn a_change_the_neighbor_no_longer_covers_stays_in_the_delta() {
        let fonts = open(&ink_font("tuck-before.otf"), &ink_font("tuck-hole.otf"));
        let delta = fonts
            .config_diff(&TUCKED_WINDOW, "default", false)
            .expect("shapes");
        assert_ne!(delta.repr().as_deref(), Ok(FEE_SHORTENED));
        assert_eq!(
            delta.repr().as_deref(),
            Ok("(((0, 0), (0, 1), (0, 2)), (), 0)")
        );
        assert!(
            !fonts
                .picture_identical(&TUCK_ALONE, &configs(&["default"]), false)
                .expect("shapes")
        );
    }

    /// ◊ZWNJ ·May·Oy·Pea puts down the same ink in the `before` font and the mini font with `kern` off, and the `before` font kerns it: the same glyphs take other positions with `kern` on.
    #[test]
    fn u_0126_is_ink_identical_only_because_kerning_is_off() {
        let fonts = open(&before_font(), &mini_font());
        let text = [0x200C, 0xE665, 0xE679, 0xE650];
        assert!(
            fonts
                .ink_identical(&text, &configs(&["default"]), false)
                .expect("shapes")
        );
        let kerned = fonts.runs(&text, "default", true).expect("shapes");
        let neutral = fonts.runs(&text, "default", false).expect("shapes");
        assert_eq!(kerned[0].names, neutral[0].names);
        assert_ne!(kerned[0].positions, neutral[0].positions);
    }

    /// The workload's first window, ␣·Pea·Pea, puts down the same ink in both fonts.
    #[test]
    fn u_0000_is_ink_identical() {
        let fonts = open(&before_font(), &mini_font());
        assert!(
            fonts
                .ink_identical(&[0x20, 0xE650, 0xE650], &configs(&["default"]), false)
                .expect("shapes")
        );
    }

    /// The letters of [`mini_windows`]: ·Pea, ·Tea, ·Day and ·Roe.
    const WINDOW_LETTERS: [u32; 4] = [0xE650, 0xE652, 0xE653, 0xE668];
    /// The boundaries of [`mini_windows`]: the space, ZWNJ and the namer dot.
    const WINDOW_BOUNDARIES: [u32; 3] = [0x20, 0x200C, 0xB7];
    /// `engine.pipeline.conform.ACCEPTANCE_CONFIGS` other than `default`, in its order.
    const OTHER_CONFIGS: [&str; 8] = [
        "ss03",
        "ss04",
        "ss05",
        "ss03+ss05",
        "ss07",
        "ss10",
        "ss06",
        "ss06+ss07",
    ];

    /// Every window of two to four slots over the letters and boundaries that holds a letter, the shorter first and each length in `itertools.product` order (the last slot turning fastest), each with `default` and one other acceptance configuration, taken in turn.
    fn mini_windows() -> Vec<(Vec<u32>, Vec<String>)> {
        let alphabet: Vec<u32> = WINDOW_LETTERS
            .iter()
            .chain(&WINDOW_BOUNDARIES)
            .copied()
            .collect();
        let mut windows = Vec::new();
        for length in 2..=4u32 {
            for number in 0..alphabet.len().pow(length) {
                let mut rest = number;
                let mut window = vec![0; length as usize];
                for slot in window.iter_mut().rev() {
                    *slot = alphabet[rest % alphabet.len()];
                    rest /= alphabet.len();
                }
                if window.iter().any(|value| WINDOW_LETTERS.contains(value)) {
                    windows.push(window);
                }
            }
        }
        windows
            .into_iter()
            .enumerate()
            .map(|(at, window)| {
                let other = OTHER_CONFIGS[at % OTHER_CONFIGS.len()];
                (window, configs(&["default", other]))
            })
            .collect()
    }

    /// Two openings of the same fonts reach the same ink verdict on a sample of about a hundred windows, so what the fonts cache cannot change an answer.
    #[test]
    fn verdicts_agree_across_two_openings_of_the_fonts() {
        let windows = mini_windows();
        let first = open(&before_font(), &mini_font());
        let again = open(&before_font(), &mini_font());
        let verdicts = |fonts: &Fonts| -> Vec<bool> {
            windows
                .iter()
                .step_by((windows.len() / 100).max(1))
                .map(|(text, configs)| fonts.ink_identical(text, configs, false).expect("shapes"))
                .collect()
        };
        assert_eq!(verdicts(&first), verdicts(&again));
    }

    /// From the `before` font to the mini font, ·Pea·May drops ·May's one-pixel baseline entry extension. Followers after the pair add no cell to the delta: ·Low and ·Low·Fee paint the same picture moved left by the dropped column, so the delta is the same with either follower and both share one cluster, and only the shift tells a window with followers (-1) from the bare pair (0).
    #[test]
    fn the_delta_is_localized_to_the_changed_region() {
        let fonts = open(&before_font(), &mini_font());
        let diff = |text: &[u32]| fonts.config_diff(text, "default", false).expect("shapes");
        let pair = diff(&[0xE650, 0xE665]);
        let one = diff(&[0xE650, 0xE665, 0xE667]);
        let two = diff(&[0xE650, 0xE665, 0xE667, 0xE658]);
        assert_eq!(two, one);
        assert_eq!((&two.lost, &two.gained), (&pair.lost, &pair.gained));
        assert!(!two.lost.is_empty() && !two.gained.is_empty());
        assert_eq!((pair.shift, two.shift), (0, -1));
    }

    /// ·Pea·Tea·Eight·Roe differs by a single pixel that no neighbor paints, so the picture check does not approve it.
    #[test]
    fn a_real_one_pixel_change_is_not_picture_identical() {
        let fonts = open(&before_font(), &mini_font());
        assert!(
            !fonts
                .picture_identical(
                    &[0xE650, 0xE652, 0xE673, 0xE668],
                    &configs(&["default"]),
                    false
                )
                .expect("shapes")
        );
    }

    /// Over every fifth window, with real compiled outlines, the delta is the identity exactly when the reference picture reading holds, and always when the pieces are the same, so the build's picture flag, read from the deltas it digests, agrees with the picture reading.
    #[test]
    fn the_identity_delta_is_the_picture_reading_over_a_sample() {
        let fonts = open(&before_font(), &mini_font());
        for (text, configs) in mini_windows().iter().step_by(5) {
            for config in configs {
                let identity = fonts
                    .config_diff(text, config, false)
                    .expect("shapes")
                    .is_identity();
                let shown = spelled(text);
                assert_eq!(
                    identity,
                    picture_equal(&fonts, text, config),
                    "{shown} {config}"
                );
                if fonts
                    .ink_identical(text, std::slice::from_ref(config), false)
                    .expect("shapes")
                {
                    assert!(identity, "{shown} {config}");
                }
            }
        }
    }

    /// A digest is `d-` and twelve lowercase hexadecimal digits, for a real delta and for one with nothing lost or gained alike, the check a unit's shape is held to.
    #[test]
    fn a_digest_is_d_and_twelve_hex_digits() {
        let fonts = open(&before_font(), &mini_font());
        let slid = Delta {
            shift: -50,
            ..Delta::identity()
        };
        for delta in [
            fonts
                .config_diff(&[0xE650, 0xE665], "default", false)
                .expect("shapes"),
            Delta::identity(),
            slid,
        ] {
            let digest = delta.digest().expect("a delta digests");
            assert_eq!(digest.len(), 14, "{digest}");
            let hex = digest.strip_prefix("d-").expect("a digest starts d-");
            assert!(
                hex.chars()
                    .all(|digit| matches!(digit, '0'..='9' | 'a'..='f')),
                "{digest}"
            );
        }
    }

    /// The identity delta is `((), (), 0)`, whether its empty parts are cells or outlines, and its digest is pinned, because a change to the recipe moves every cluster id. A shift alone is another delta with another digest.
    #[test]
    fn the_identity_delta_digests_to_a_pinned_constant() {
        let outlines = Delta {
            lost: DeltaPart::Outlines(Vec::new()),
            gained: DeltaPart::Outlines(Vec::new()),
            shift: 0,
        };
        for identity in [Delta::identity(), outlines] {
            assert!(identity.is_identity());
            assert_eq!(identity.repr().as_deref(), Ok("((), (), 0)"));
            assert_eq!(identity.digest().as_deref(), Ok("d-f923c43ec75a"));
        }
        let shifted = Delta {
            shift: 1,
            ..Delta::identity()
        };
        assert_ne!(shifted.digest(), Delta::identity().digest());
    }

    /// With `kern` on, a run the `before` font kerns, ·Day·Pea under ss03, takes the same glyphs at other positions than with `kern` off, and `kern` stays off when it is off even where the configuration names it.
    #[test]
    fn kerning_on_moves_what_the_font_kerns_and_off_keeps_it_off() {
        let fonts = open(&before_font(), &before_font());
        let text = [0xE653, 0xE650];
        let kerned = fonts.runs(&text, "ss03", true).expect("shapes");
        let neutral = fonts.runs(&text, "ss03", false).expect("shapes");
        assert_eq!(kerned[0].names, neutral[0].names);
        assert_ne!(kerned[0].positions, neutral[0].positions);
        let named = |kerning: bool| fonts.runs(&text, "ss03+kern", kerning).expect("shapes");
        assert_eq!(*named(false), *neutral);
        assert_eq!(*named(true), *kerned);
    }

    /// A glyph's anchor facts leave out the lookup each anchor sits in: a lookup added in front of ·A's two cursive lookups renumbers them and moves no anchor of ·A's, so only ·B, whose anchors the added lookup holds, changes.
    #[test]
    fn an_anchors_lookup_is_not_among_its_facts() {
        let fonts = open(
            &ink_font("lookups.otf"),
            &ink_font("lookups-renumbered.otf"),
        );
        let changes = fonts.glyph_changes().expect("the facts read");
        let found: Vec<(&str, &[&str])> = changes
            .iter()
            .map(|change| (change.name.as_str(), change.differs.as_slice()))
            .collect();
        assert_eq!(found, [("qsB", &["anchors"][..])]);
        let pairs: Vec<AnchorPair> = vec![(Some((50, 100)), None), (None, Some((200, 250)))];
        let facts = [
            fonts.side_facts(0).expect("the facts read"),
            fonts.side_facts(1).expect("the facts read"),
        ];
        assert_eq!(facts[0]["qsA"].anchors, pairs);
        assert_eq!(facts[1]["qsA"].anchors, pairs);
        assert_eq!(facts[0]["qsA"].digest(), facts[1]["qsA"].digest());
    }

    /// With ·A's exit at y5 and ·B's entry at y5 both raised 50 units, the two glyphs are glyph changes in their anchors, yet they draw alike: neither is among the glyphs that draw unlike, which are the glyphs whose outline or origin differs. The join still pulls ·B onto ·A's exit, a pixel left of ·A's advance, and places it as before, so ·A·B puts down the same ink in both fonts.
    #[test]
    fn a_glyph_whose_anchors_alone_move_draws_alike() {
        let fonts = open(&ink_font("anchors.otf"), &ink_font("anchors-raised.otf"));
        let changes = fonts.glyph_changes().expect("the facts read");
        let found: Vec<(&str, &[&str])> = changes
            .iter()
            .map(|change| (change.name.as_str(), change.differs.as_slice()))
            .collect();
        assert_eq!(
            found,
            [("qsA", &["anchors"][..]), ("qsB", &["anchors"][..])]
        );
        assert!(changes.iter().all(|change| change.old != change.new));
        assert_eq!(
            fonts.unlike().expect("the shapes read"),
            Vec::<String>::new()
        );
        let text = [0xE001, 0xE002];
        let runs = fonts.runs(&text, "default", false).expect("shapes");
        assert_eq!(runs[0].positions, runs[1].positions);
        assert_eq!(runs[0].positions[0].2, 50);
        assert!(
            fonts
                .ink_identical(&text, &configs(&["default"]), false)
                .expect("shapes")
        );
    }
}
