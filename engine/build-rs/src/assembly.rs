//! Glyph assembly: a font's glyph order, cmap, outlines and metrics from the runes' glyph records and the font's non-Quikscript data, for Senior (the glyph chain's compile, [`crate::glyph_chain`]), and Mono and Junior (`build_family.build_mono_and_junior`). [`crate::font_tables`] writes the tables from what this makes.
//!
//! # The glyph data
//!
//! A Senior compile takes the glyph records the glyph chain mints, each with its name, and keys them: a `qs` glyph as `<name>.prop`, so the proportional font draws it, and any other under its name, a later record replacing an earlier one under the same key in its place; it adds `space` (7 pixels wide) and `uni200C` (0 wide) when no record names them. With the non-Quikscript data, every glyph-file record goes first but those whose proportional name (`FontSources.compiled_names`) a rune record's key names less `.prop`, then the rune records. A Junior or Mono compile takes the records `build_family.family_glyphs` makes, each already keyed as the glyph files key a record, after the glyph-file records. Senior and Junior then take each `.prop` record under its base name in place of the plain record of that name. Mono takes the records as keyed, and then Departure Mono's glyphs ([`crate::departure`]), each replacing a record of its name in that record's place or following the others in Departure Mono's order, drawn seven pixels wide.
//!
//! # The glyph order and the cmap
//!
//! `.notdef` and `space` come first, then every other glyph sorted by the code point its name stands for ([`crate::font_data::resolve_codepoint`]), or failing that its name's before the first `.` and the first `_`, or failing that after every glyph that has one, and then by name. The cmap maps `space` at U+0020 and every glyph but a `.prop` record whose name stands for a code point. In Mono a Departure Mono glyph stands for the code point Departure Mono's cmap gives it in place of its name's, and no `.prop` record is a glyph of the font. Two glyphs of the font at one code point are refused, since the cmap maps it to one of them and no text would reach the other: a glyph-file record beside another name of its character (`uni0065` beside `e`), two names the glyph-name map gives one code point, or a glyph of another name at U+0020. A record that takes another's name replaces it before the cmap is made, and is not a second glyph.
//!
//! # Outlines and metrics
//!
//! `.notdef` is a 4-by-5-pixel box one pixel in, 7 pixels wide; `space` draws nothing and is as wide as its record says. Every other glyph draws its bitmap's filled pixels ([`crate::outline`]), a composite's (a record with `base` and no bitmap) being its base's bitmap (its `.prop` record's in Senior and Junior, when there is one) with its `top` and then its `bottom` accent (likewise) laid over it at the base's `top_mark_y` and `bottom_mark_y` ([`compose`]), each accent moved right by the base's `top_mark_x` or `bottom_mark_x`, as the `mark` feature moves the base's anchor ([`crate::latin_fea::mark_fea`]), and by the adjustments of the combining mark whose bitmap is the accent's (an alias of one YAML node, [`crate::font_data::BitmapId`]). A glyph's advance is its record's `advance_width` in pixels, or its bitmap's width plus two pixels (seven pixels in Mono), less one in Senior for a Quikscript glyph (a name that starts with `qs` or `uniE6`, the Senior tightening), whose ink keeps its place; the ink is centered in the advance before the tightening, and on the origin when the advance is 0. Its left side bearing is its leftmost pixel's left edge, 0 for an advance of 0 (a combining mark's ink starts left of the origin), and the centering offset for a glyph whose bitmap fills no pixel. Bold widens every pixel by half a pixel to the right before the union, and changes no advance, bearing or anchor.
//!
//! # What it refuses
//!
//! Each with its message: a rune's glyph record whose bitmap holds a character other than `#` and a space (the glyph files' are refused as they are read, [`crate::font_data`]); two glyphs at one code point; an adjustment (`base_x_adjust`, `base_y_adjust`, `mark_base_x_adjust` or `mark_base_y_adjust`) for a base glyph of a name the font has no glyph of, on a record that is a glyph of the font, so in Mono, which draws no `.prop` record, on none of those; a drawn glyph whose rows are not all one width, or in Mono a Quikscript glyph with a row not five pixels wide; a Quikscript glyph of the wrong number of rows (12 for the angle parentheses, 9 or 12 at a `y_offset` of -3, 6 or 9 otherwise); a composite whose base or accent no record names, whose base or accent is itself a composite, which has no bitmap to lay, or whose base lacks the anchor its accent sits on; in Senior and Junior a combining mark whose advance is not 0, which would move the text after it and set its ink off the anchor the `mark` feature gives it, and in Mono one whose advance is not a full cell, as Departure Mono's marks' are; and, where Python would index past the canvas or wrap an index below it, an accent laid outside its composite's canvas, which a `top_mark_x`, a `bottom_mark_x` or a mark's adjustment can move it to. It refuses too a font with no `space` record or a `space` with no `advance_width`, and a glyph whose advance, bearing or outline does not fit the tables' 16-bit fields.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::rc::Rc;

use ams_spec::ordered::OrderedMap;

use crate::departure::Departure;
use crate::font_data::{
    Bitmap, BitmapId, FontSources, GlyphDef, GlyphNames, Metadata, base_glyph_name,
    is_proportional_glyph, resolve_codepoint,
};
use crate::outline::{Point, Rectangle, parse_row, rectangles, stray_pixel, union_contours};

/// The font a compile makes: one of the two proportional fonts, or Mono, which bundles Departure Mono's glyphs.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Variant {
    Senior,
    Junior,
    Mono,
}

impl Variant {
    /// The suffix the family name takes after the metadata's `font_name`.
    pub fn suffix(self) -> &'static str {
        match self {
            Variant::Senior => " Sans Senior",
            Variant::Junior => " Sans Junior",
            Variant::Mono => " Mono",
        }
    }

    /// The variant's name in a request.
    pub fn label(self) -> &'static str {
        match self {
            Variant::Senior => "senior",
            Variant::Junior => "junior",
            Variant::Mono => "mono",
        }
    }
}

/// One glyph record the request carries: for Senior a minted glyph under its own name, for Junior a record under its key in the glyph data (`<name>.prop` for a proportional drawing). Rows are top first; an empty bitmap draws nothing.
#[derive(Clone, Debug, PartialEq)]
pub struct RuneGlyph {
    pub name: String,
    pub bitmap: Vec<String>,
    pub y_offset: i64,
    pub advance_width: Option<i64>,
}

/// One assembled glyph: its name, advance and left side bearing in font units, and its outline's contours.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Glyph {
    pub name: String,
    pub advance: u16,
    pub lsb: i16,
    pub contours: Vec<Vec<Point>>,
}

impl Glyph {
    /// The outline's bounds as `(x_min, y_min, x_max, y_max)`, or `None` for a glyph that draws nothing.
    pub fn bounds(&self) -> Option<(i64, i64, i64, i64)> {
        let mut points = self.contours.iter().flatten();
        let &(x, y) = points.next()?;
        Some(points.fold((x, y, x, y), |(x0, y0, x1, y1), &(x, y)| {
            (x0.min(x), y0.min(y), x1.max(x), y1.max(y))
        }))
    }
}

/// A font's glyphs in glyph order, with its cmap (code point to glyph index) and the metadata it is named by.
#[derive(Clone, Debug)]
pub struct Assembled {
    pub metadata: Metadata,
    pub glyphs: Vec<Glyph>,
    pub cmap: BTreeMap<u32, u16>,
}

impl Assembled {
    /// The glyph index of each glyph name.
    pub fn glyph_ids(&self) -> HashMap<&str, u16> {
        self.glyphs
            .iter()
            .enumerate()
            .map(|(index, glyph)| (glyph.name.as_str(), index as u16))
            .collect()
    }
}

/// The glyph data a compile of `variant` draws from (the module docs' first section): the records keyed as the glyph files key them, before the proportional records take their base names, and the metadata.
pub fn glyph_data(
    variant: Variant,
    runes: &[RuneGlyph],
    sources: Option<&FontSources>,
) -> (Metadata, OrderedMap<GlyphDef>) {
    let mut records: OrderedMap<GlyphDef> = OrderedMap::new();
    for (index, rune) in runes.iter().enumerate() {
        let key = match variant {
            Variant::Senior if rune.name.starts_with("qs") => format!("{}.prop", rune.name),
            _ => rune.name.clone(),
        };
        let definition = GlyphDef {
            bitmap: (!rune.bitmap.is_empty()).then(|| Bitmap {
                id: BitmapId::Request(index),
                rows: Rc::new(rune.bitmap.clone()),
            }),
            y_offset: (rune.y_offset != 0).then_some(rune.y_offset),
            advance_width: rune.advance_width,
            ..GlyphDef::default()
        };
        records.insert(key, definition);
    }
    if variant == Variant::Senior {
        for (name, width) in [("space", 7), ("uni200C", 0)] {
            records.setdefault(
                name.to_owned(),
                GlyphDef {
                    advance_width: Some(width),
                    ..GlyphDef::default()
                },
            );
        }
    }
    let Some(sources) = sources else {
        return (Metadata::senior_default(), records);
    };
    let mut merged: OrderedMap<GlyphDef> = OrderedMap::new();
    match variant {
        Variant::Senior => {
            let supplied: HashSet<&str> = records
                .keys()
                .map(|key| key.strip_suffix(".prop").unwrap_or(key))
                .collect();
            for (key, name) in compiled_names(&sources.glyphs) {
                if !supplied.contains(name.as_str()) {
                    merged.insert(
                        key.to_owned(),
                        sources.glyphs.get(key).expect("a key").clone(),
                    );
                }
            }
        }
        Variant::Junior | Variant::Mono => {
            for (key, glyph) in sources.glyphs.iter() {
                merged.insert(key.to_owned(), glyph.clone());
            }
        }
    }
    for (key, glyph) in records.iter() {
        merged.insert(key.to_owned(), glyph.clone());
    }
    (sources.metadata.clone(), merged)
}

/// Each glyph-file record's glyph name in the proportional font, keyed by its key (`FontSources.compiled_names`): a `.prop` record takes its base name, and a plain record whose name a `.prop` record also takes is left out.
pub fn compiled_names(glyphs: &OrderedMap<GlyphDef>) -> Vec<(&str, String)> {
    let proportional: HashSet<String> = glyphs
        .keys()
        .filter(|key| is_proportional_glyph(key))
        .map(|key| base_glyph_name(key).into_owned())
        .collect();
    glyphs
        .keys()
        .filter_map(|key| {
            if is_proportional_glyph(key) {
                Some((key, base_glyph_name(key).into_owned()))
            } else if !proportional.contains(key) {
                Some((key, key.to_owned()))
            } else {
                None
            }
        })
        .collect()
}

/// The proportional fonts' records: each `.prop` record under its base name, every other record whose name no `.prop` record takes, and each composite's `base` renamed to the name its base record has.
pub fn proportional_records(glyphs: &OrderedMap<GlyphDef>) -> OrderedMap<GlyphDef> {
    let renames: HashMap<&str, String> = glyphs
        .keys()
        .filter(|key| is_proportional_glyph(key))
        .map(|key| (key, base_glyph_name(key).into_owned()))
        .collect();
    let taken: HashSet<&str> = renames.values().map(String::as_str).collect();
    let renamed = |glyph: &GlyphDef| -> GlyphDef {
        let mut glyph = glyph.clone();
        if let Some(name) = glyph.base.as_deref().and_then(|base| renames.get(base)) {
            glyph.base = Some(name.clone());
        }
        glyph
    };
    let mut prepared: OrderedMap<GlyphDef> = OrderedMap::new();
    for (key, glyph) in glyphs.iter() {
        if let Some(name) = renames.get(key) {
            prepared.insert(name.clone(), renamed(glyph));
        } else if !taken.contains(key) {
            prepared.insert(key.to_owned(), renamed(glyph));
        }
    }
    prepared
}

/// The glyph order and the cmap, as the module docs' second section gives them, or an error for two glyphs at one code point: `departure` is each Departure Mono glyph's code point in Mono, `bundled` whether a name is a glyph Mono takes from Departure Mono, which the error says since no glyph file holds it, and `mono` leaves the `.prop` records out of the glyph order.
fn inventory<'g>(
    glyphs: &'g OrderedMap<GlyphDef>,
    names: &GlyphNames,
    departure: &'g [(String, u32)],
    bundled: &dyn Fn(&str) -> bool,
    mono: bool,
) -> Result<(Vec<String>, BTreeMap<u32, String>), String> {
    let mut codepoints: HashMap<&str, u32> = glyphs
        .keys()
        .filter_map(|name| resolve_codepoint(name, names).map(|codepoint| (name, codepoint)))
        .collect();
    codepoints.extend(
        departure
            .iter()
            .map(|(name, codepoint)| (name.as_str(), *codepoint)),
    );
    let sort_key = |name: &str| -> (u64, String) {
        if let Some(&codepoint) = codepoints.get(name) {
            return (u64::from(codepoint), name.to_owned());
        }
        let mut base = name.split('.').next().unwrap_or("");
        if base.contains('_') {
            base = base.split('_').next().unwrap_or("");
        }
        match codepoints.get(base) {
            Some(&codepoint) => (u64::from(codepoint), name.to_owned()),
            None => (u64::MAX, name.to_owned()),
        }
    };
    let mut rest: Vec<(u64, String)> = glyphs
        .keys()
        .filter(|name| *name != ".notdef" && *name != "space")
        .filter(|name| !mono || !is_proportional_glyph(name))
        .map(sort_key)
        .collect();
    rest.sort();
    let order: Vec<String> = [".notdef".to_owned(), "space".to_owned()]
        .into_iter()
        .chain(rest.into_iter().map(|(_, name)| name))
        .collect();
    let mut cmap: BTreeMap<u32, String> = BTreeMap::new();
    cmap.insert(0x20, "space".to_owned());
    for name in glyphs.keys() {
        if is_proportional_glyph(name) {
            continue;
        }
        if let Some(&codepoint) = codepoints.get(name)
            && let Some(other) = cmap.insert(codepoint, name.to_owned())
            && other != name
        {
            let clash = format!(
                "the glyphs '{other}' and '{name}' both stand for U+{codepoint:04X}, and the cmap maps a code point to one glyph"
            );
            let (theirs, ours) = match (bundled(&other), bundled(name)) {
                (true, false) => (other.as_str(), name),
                (false, true) => (name, other.as_str()),
                _ => {
                    return Err(format!(
                        "{clash}: leave one out, or correct the code point postscript_glyph_names.yaml gives its name"
                    ));
                }
            };
            return Err(format!(
                "{clash}: '{theirs}' is Departure Mono's, which Mono takes whole and no glyph file holds, so key the record of '{ours}' as '{ours}.prop', which Junior and Senior draw and Mono does not, or leave it out"
            ));
        }
    }
    Ok((order, cmap))
}

/// Refuses an adjustment keyed by a name the font has no glyph of, which would move nothing: `glyphs` are the font's records, of which `mono` leaves the `.prop` ones out of the font.
fn check_adjustments(glyphs: &OrderedMap<GlyphDef>, mono: bool) -> Result<(), String> {
    fn names<T>(adjustments: &Option<Vec<(String, T)>>) -> impl Iterator<Item = &str> {
        adjustments.iter().flatten().map(|(name, _)| name.as_str())
    }
    let drawn = |name: &str| !mono || !is_proportional_glyph(name);
    for (name, glyph) in glyphs.iter().filter(|(name, _)| drawn(name)) {
        let keyed = names(&glyph.base_x_adjust)
            .map(|base| ("base_x_adjust", base))
            .chain(names(&glyph.base_y_adjust).map(|base| ("base_y_adjust", base)))
            .chain(names(&glyph.mark_base_x_adjust).map(|base| ("mark_base_x_adjust", base)))
            .chain(names(&glyph.mark_base_y_adjust).map(|base| ("mark_base_y_adjust", base)));
        for (field, base) in keyed {
            if !(glyphs.contains_key(base) && drawn(base)) {
                return Err(format!(
                    "Glyph '{name}' adjusts for the base '{base}' in its `{field}`, and the font has no glyph of that name"
                ));
            }
        }
    }
    Ok(())
}

/// A glyph's pixels: rows top first, each filled or not.
type Grid = Vec<Vec<bool>>;

fn parse_grid(rows: &[String]) -> Grid {
    rows.iter().map(|row| parse_row(row)).collect()
}

fn width_of(grid: &Grid) -> usize {
    grid.iter().map(Vec::len).max().unwrap_or(0)
}

/// The accent laid over the base with its bottom edge (a top accent) or its top edge (a bottom accent) at `mark_y` pixels above the baseline, both centered on the wider of the two and the accent moved `x_adjust` pixels right; the combined grid with its `y_offset`.
fn compose(
    base: &Grid,
    base_y_offset: i64,
    accent: &Grid,
    mark_y: i64,
    is_top: bool,
    x_adjust: i64,
    name: &str,
) -> Result<(Grid, i64), String> {
    let base_height = base.len() as i64;
    let accent_height = accent.len() as i64;
    let canvas_width = width_of(base).max(width_of(accent)) as i64;
    let (accent_bottom, accent_top) = if is_top {
        (mark_y, mark_y + accent_height)
    } else {
        (mark_y - accent_height, mark_y)
    };
    let bottom = base_y_offset.min(accent_bottom);
    let top = (base_y_offset + base_height).max(accent_top);
    let mut canvas = vec![vec![false; canvas_width as usize]; (top - bottom).max(0) as usize];
    let mut blit = |grid: &Grid, grid_bottom: i64, adjust: i64| -> Result<(), String> {
        let x_offset = (canvas_width - width_of(grid) as i64).div_euclid(2) + adjust;
        let height = grid.len() as i64;
        for (row_index, row) in grid.iter().enumerate() {
            let pixel_y = grid_bottom + height - 1 - row_index as i64;
            let canvas_row = (top - 1 - pixel_y) as usize;
            for (column, filled) in row.iter().enumerate() {
                if !filled {
                    continue;
                }
                let x = x_offset + column as i64;
                if !(0..canvas_width).contains(&x) {
                    return Err(format!(
                        "Composite glyph '{name}' lays a pixel at column {x}, outside its {canvas_width}-pixel canvas"
                    ));
                }
                canvas[canvas_row][x as usize] = true;
            }
        }
        Ok(())
    };
    blit(base, base_y_offset, 0)?;
    blit(accent, accent_bottom, x_adjust)?;
    Ok((canvas, bottom))
}

/// The combining marks' adjustments, keyed by the identity of the mark's bitmap, so an accent whose bitmap aliases a mark's finds them.
struct MarkAdjustments<'g> {
    x: HashMap<BitmapId, &'g [(String, i64)]>,
    y: HashMap<BitmapId, &'g [(String, i64)]>,
}

impl<'g> MarkAdjustments<'g> {
    fn new(glyphs: &'g OrderedMap<GlyphDef>) -> Self {
        let mut adjustments = MarkAdjustments {
            x: HashMap::new(),
            y: HashMap::new(),
        };
        for (_, glyph) in glyphs.iter() {
            let (true, Some(bitmap)) = (glyph.is_mark, glyph.bitmap.as_ref()) else {
                continue;
            };
            if let Some(x) = &glyph.base_x_adjust {
                adjustments.x.insert(bitmap.id, x);
            }
            if let Some(y) = &glyph.base_y_adjust {
                adjustments.y.insert(bitmap.id, y);
            }
        }
        adjustments
    }

    fn lookup(map: &HashMap<BitmapId, &[(String, i64)]>, id: Option<BitmapId>, base: &str) -> i64 {
        id.and_then(|id| map.get(&id))
            .and_then(|pairs| pairs.iter().find(|(name, _)| name == base))
            .map_or(0, |(_, value)| *value)
    }
}

/// Whether a record is a composite: one with a `base` and no bitmap of its own.
fn is_composite(glyph: &GlyphDef) -> bool {
    glyph.base.is_some() && glyph.rows().is_empty()
}

/// A composite's grid and `y_offset`.
fn resolve_composite(
    name: &str,
    glyph: &GlyphDef,
    glyphs: &OrderedMap<GlyphDef>,
    adjustments: &MarkAdjustments<'_>,
    proportional: bool,
) -> Result<(Grid, i64), String> {
    let base_name = glyph.base.as_deref().expect("a composite");
    let prop = format!("{base_name}.prop");
    let base_ref = if proportional && glyphs.contains_key(&prop) {
        prop.as_str()
    } else {
        base_name
    };
    let base = glyphs.get(base_ref).ok_or_else(|| {
        format!("Composite glyph '{name}' references base '{base_name}' which doesn't exist")
    })?;
    let drawn = |part: &GlyphDef, part_ref: &str, role: &str| -> Result<(), String> {
        if is_composite(part) {
            return Err(format!(
                "Composite glyph '{name}' has the composite '{part_ref}' as its {role}, and a composite is laid out from glyphs with bitmaps of their own: give '{part_ref}' a bitmap, or name another {role}"
            ));
        }
        Ok(())
    };
    drawn(base, base_ref, "base")?;
    let mut grid = parse_grid(base.rows());
    let mut y_offset = base.y_offset.unwrap_or(0);
    for (position, accent_name, is_top) in [
        ("top", glyph.top.as_deref(), true),
        ("bottom", glyph.bottom.as_deref(), false),
    ] {
        let Some(accent_name) = accent_name else {
            continue;
        };
        let prop = format!("{accent_name}.prop");
        let accent_ref = if proportional && glyphs.contains_key(&prop) {
            prop.as_str()
        } else {
            accent_name
        };
        let accent = glyphs.get(accent_ref).ok_or_else(|| {
            format!(
                "Composite glyph '{name}' references {position} accent '{accent_name}' which doesn't exist"
            )
        })?;
        drawn(accent, accent_ref, &format!("{position} accent"))?;
        let (mark_key, mark_y, mark_x) = if is_top {
            ("top_mark_y", base.top_mark_y, base.top_mark_x)
        } else {
            ("bottom_mark_y", base.bottom_mark_y, base.bottom_mark_x)
        };
        let mark_y = mark_y.ok_or_else(|| {
            format!("Composite glyph '{name}' needs {mark_key} on base '{base_ref}'")
        })?;
        let id = accent.bitmap.as_ref().map(|bitmap| bitmap.id);
        let mark_x = mark_x.unwrap_or(0);
        let mark_adjust = MarkAdjustments::lookup(&adjustments.x, id, base_name);
        // Why an accent reaches past the canvas: what moved it, and that a composite has no room for it.
        let overhangs = |error: String| {
            let field = if is_top {
                "top_mark_x"
            } else {
                "bottom_mark_x"
            };
            let moves: Vec<String> = [
                (mark_x, format!("the `{field}` of its base '{base_ref}'")),
                (
                    mark_adjust,
                    format!(
                        "the `base_x_adjust` for '{base_name}' of the combining mark it is drawn as"
                    ),
                ),
            ]
            .into_iter()
            .filter(|(by, _)| *by != 0)
            .map(|(by, what)| {
                let side = if by > 0 { "right" } else { "left" };
                let plural = if by.abs() == 1 { "" } else { "s" };
                format!("{} pixel{plural} {side} by {what}", by.abs())
            })
            .collect();
            format!(
                "{error}: its {position} accent '{accent_ref}', moved {}, overhangs the wider of the letter and the accent, and a composite is no wider than that: give '{name}' a bitmap of its own",
                moves.join(" and ")
            )
        };
        let y_adjust = MarkAdjustments::lookup(&adjustments.y, id, base_name);
        (grid, y_offset) = compose(
            &grid,
            y_offset,
            &parse_grid(accent.rows()),
            mark_y + y_adjust,
            is_top,
            mark_x + mark_adjust,
            name,
        )
        .map_err(overhangs)?;
    }
    Ok((grid, y_offset))
}

/// The name before a glyph name's first `.`, which decides whether it is a Quikscript glyph.
fn is_quikscript(name: &str) -> bool {
    let base = name.split('.').next().unwrap_or(name);
    base.starts_with("uniE6") || base.starts_with("qs")
}

/// Python's `repr` of a list of integers.
fn int_list(values: &[usize]) -> String {
    let parts: Vec<String> = values.iter().map(usize::to_string).collect();
    format!("[{}]", parts.join(", "))
}

fn units<T: TryFrom<i64>>(value: i64, what: &str, name: &str) -> Result<T, String> {
    T::try_from(value)
        .map_err(|_| format!("glyph '{name}': its {what} {value} does not fit its table field"))
}

/// Mono's records: the glyph data's records as keyed, then Departure Mono's glyphs (the module docs' first section).
fn mono_records(data: OrderedMap<GlyphDef>, departure: &Departure) -> OrderedMap<GlyphDef> {
    let mut records = data;
    for (index, (name, drawing)) in departure.glyphs.iter().enumerate() {
        records.insert(
            name.clone(),
            GlyphDef {
                bitmap: (!drawing.rows.is_empty()).then(|| Bitmap {
                    id: BitmapId::Departure(index),
                    rows: Rc::new(drawing.rows.clone()),
                }),
                y_offset: Some(drawing.y_offset),
                advance_width: Some(crate::departure::CELLS),
                is_mark: drawing.is_mark,
                ..GlyphDef::default()
            },
        );
    }
    records
}

/// Assembles one font: the glyph data of `variant` over `runes` and `sources` (the module docs give the rest), with Departure Mono's glyphs in Mono, which takes `departure` (and no other variant does), drawn in Bold when `bold`.
pub fn assemble(
    variant: Variant,
    runes: &[RuneGlyph],
    sources: Option<&FontSources>,
    names: &GlyphNames,
    bold: bool,
    departure: Option<&Departure>,
) -> Result<Assembled, String> {
    for rune in runes {
        if let Some((_, problem)) = stray_pixel(&rune.bitmap) {
            return Err(format!("Glyph '{}' {problem}", rune.name));
        }
    }
    let (metadata, data) = glyph_data(variant, runes, sources);
    let glyphs = match (variant, departure) {
        (Variant::Mono, Some(departure)) => mono_records(data, departure),
        (Variant::Mono, None) => return Err("a Mono compile reads Departure Mono".to_owned()),
        (_, None) => proportional_records(&data),
        (_, Some(_)) => {
            return Err(format!(
                "a {} compile reads no Departure Mono",
                variant.label()
            ));
        }
    };
    let departure_codepoints = departure.map_or(&[][..], |departure| &departure.codepoints);
    let bundled: HashSet<&str> = departure
        .iter()
        .flat_map(|departure| &departure.glyphs)
        .map(|(name, _)| name.as_str())
        .collect();
    let (order, cmap_names) = inventory(
        &glyphs,
        names,
        departure_codepoints,
        &|name| bundled.contains(name),
        variant == Variant::Mono,
    )?;
    check_adjustments(&glyphs, variant == Variant::Mono)?;
    let pixel_width = metadata.pixel_size;
    let pixel_height = metadata.pixel_size;
    let mono_width = 7 * pixel_width;
    let overstrike = if bold { pixel_width.div_euclid(2) } else { 0 };
    let drawing = Drawing {
        glyphs: &glyphs,
        adjustments: MarkAdjustments::new(&glyphs),
        variant,
        pixel_width,
        pixel_height,
        overstrike,
    };

    let mut assembled: Vec<Glyph> = Vec::with_capacity(order.len());
    for name in &order {
        let glyph = match name.as_str() {
            ".notdef" => Glyph {
                name: name.clone(),
                advance: units(mono_width, "advance", name)?,
                lsb: units(pixel_width, "left side bearing", name)?,
                contours: union_contours(&[(
                    pixel_width,
                    0,
                    4 * pixel_width + overstrike,
                    5 * pixel_height,
                )]),
            },
            "space" => {
                let width = glyphs
                    .get("space")
                    .ok_or("the font has no `space` glyph")?
                    .advance_width
                    .ok_or("the `space` glyph has no `advance_width`")?;
                Glyph {
                    name: name.clone(),
                    advance: units(width * pixel_width, "advance", name)?,
                    lsb: 0,
                    contours: Vec::new(),
                }
            }
            _ => {
                let record = glyphs.get(name).expect("an ordered glyph has a record");
                let glyph = drawing.draw(name, record)?;
                let advance = i64::from(glyph.advance);
                if record.is_mark && variant == Variant::Mono && advance != mono_width {
                    return Err(format!(
                        "the combining mark '{name}' has an advance of {advance} units in Mono, where a mark fills a cell of {mono_width}: leave `advance_width` out of its plain record, and put the `advance_width: 0` that Junior and Senior take on a record of its own, '{name}.prop'"
                    ));
                }
                if record.is_mark && variant != Variant::Mono && advance != 0 {
                    return Err(format!(
                        "the combining mark '{name}' has an advance of {advance} units, where a mark takes none in Junior and Senior: key its record '{name}.prop' and give that `advance_width: 0`; a mark Mono is to have as well takes a plain record too, '{name}', with no `advance_width`"
                    ));
                }
                glyph
            }
        };
        assembled.push(glyph);
    }
    let ids: HashMap<&str, u16> = order
        .iter()
        .enumerate()
        .map(|(index, name)| {
            u16::try_from(index)
                .map(|id| (name.as_str(), id))
                .map_err(|_| format!("the font has {} glyphs, past 65,535", order.len()))
        })
        .collect::<Result<_, _>>()?;
    let cmap = cmap_names
        .iter()
        .map(|(codepoint, name)| (*codepoint, ids[name.as_str()]))
        .collect();
    Ok(Assembled {
        metadata,
        glyphs: assembled,
        cmap,
    })
}

/// What drawing a glyph reads beside its own record: the font's records, the combining marks' adjustments, the variant, a pixel's width and height in font units, and Bold's overstrike (0 in Regular).
struct Drawing<'g> {
    glyphs: &'g OrderedMap<GlyphDef>,
    adjustments: MarkAdjustments<'g>,
    variant: Variant,
    pixel_width: i64,
    pixel_height: i64,
    overstrike: i64,
}

impl Drawing<'_> {
    /// One glyph of the order but `.notdef` and `space`, drawn and measured as the module docs' third section says.
    fn draw(&self, name: &str, glyph: &GlyphDef) -> Result<Glyph, String> {
        let &Drawing {
            glyphs,
            ref adjustments,
            variant,
            pixel_width,
            pixel_height,
            overstrike,
        } = self;
        let mono = variant == Variant::Mono;
        let (grid, y_offset) = if is_composite(glyph) {
            resolve_composite(name, glyph, glyphs, adjustments, !mono)?
        } else {
            (parse_grid(glyph.rows()), glyph.y_offset.unwrap_or(0))
        };
        if grid.is_empty() {
            let width = glyph
                .advance_width
                .map_or(7 * pixel_width, |width| width * pixel_width);
            return Ok(Glyph {
                name: name.to_owned(),
                advance: units(width, "advance", name)?,
                lsb: 0,
                contours: Vec::new(),
            });
        }
        let widths: Vec<usize> = grid.iter().map(Vec::len).collect();
        let quikscript = is_quikscript(name);
        if mono && quikscript {
            if let Some((row, width)) = widths.iter().enumerate().find(|(_, width)| **width != 5) {
                return Err(format!(
                    "Glyph '{name}' row {row} has width {width}, expected 5"
                ));
            }
        } else if widths.iter().any(|width| *width != widths[0]) {
            return Err(format!(
                "Glyph '{name}' has inconsistent row widths: {}",
                int_list(&widths)
            ));
        }
        let rows = grid.len();
        if quikscript {
            if [
                "uniE66E",
                "uniE66F",
                "qsAngleParenLeft",
                "qsAngleParenRight",
            ]
            .contains(&name)
            {
                if rows != 12 {
                    return Err(format!(
                        "Glyph '{name}' has {rows} rows, expected 12 (angled parenthesis)"
                    ));
                }
            } else if y_offset == -3 {
                if rows != 9 && rows != 12 {
                    return Err(format!(
                        "Glyph '{name}' has y_offset=-3 but bitmap has {rows} rows, expected 9 or 12"
                    ));
                }
            } else if rows != 6 && rows != 9 {
                return Err(format!("Glyph '{name}' has {rows} rows, expected 6 or 9"));
            }
        }
        let pixels = rectangles(&grid, pixel_width, pixel_height, y_offset);
        let bitmap_width = width_of(&grid) as i64 * pixel_width;
        let (mut advance, tighten) = match glyph.advance_width {
            Some(width) => (width * pixel_width, false),
            None if mono => (7 * pixel_width, false),
            None => (
                (width_of(&grid) as i64 + 2) * pixel_width,
                variant == Variant::Senior && quikscript,
            ),
        };
        let x_offset = if advance == 0 {
            -bitmap_width.div_euclid(2)
        } else {
            (advance - bitmap_width).div_euclid(2)
        };
        // Trim the right side bearing after centering, so the ink keeps its place on the pixel grid and only the advance shrinks.
        if tighten {
            advance -= pixel_width;
        }
        let lsb = if advance == 0 {
            0
        } else {
            pixels.iter().map(|pixel| pixel.0).min().unwrap_or(0) + x_offset
        };
        let widened: Vec<Rectangle> = pixels
            .iter()
            .map(|&(x, y, w, h)| (x, y, w + overstrike, h))
            .collect();
        let contours: Vec<Vec<Point>> = union_contours(&widened)
            .into_iter()
            .map(|contour| {
                contour
                    .into_iter()
                    .map(|(x, y)| (x + x_offset, y))
                    .collect()
            })
            .collect();
        for &(x, y) in contours.iter().flatten() {
            units::<i16>(x, "outline's x", name)?;
            units::<i16>(y, "outline's y", name)?;
        }
        Ok(Glyph {
            name: name.to_owned(),
            advance: units(advance, "advance", name)?,
            lsb: units(lsb, "left side bearing", name)?,
            contours,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::font_data::{parse_glyph_file, parse_glyph_names};

    fn rune(name: &str, bitmap: &[&str], y_offset: i64, advance: Option<i64>) -> RuneGlyph {
        RuneGlyph {
            name: name.to_owned(),
            bitmap: bitmap.iter().map(|row| (*row).to_owned()).collect(),
            y_offset,
            advance_width: advance,
        }
    }

    fn names() -> GlyphNames {
        parse_glyph_names(
            "space: 0x20\nperiodcentered: 0xB7\nqsPea: 0xE650\nqsTea: 0xE652\nqsOy: 0xE679\nacute: 0xB4\n",
        )
        .unwrap()
    }

    fn six_rows() -> Vec<&'static str> {
        vec!["#  ", "#  ", "#  ", "###", "  #", "  #"]
    }

    /// Runes alone: `.notdef` and `space` first, then by code point, the ZWNJ (from the defaults, as `space` is) before the letters, a ligature after its first letter and a stance after its letter; Senior trims a pixel from a Quikscript glyph's advance after centering its ink.
    #[test]
    fn a_senior_font_of_runes_alone_orders_draws_and_tightens() {
        let runes = vec![
            rune("qsTea_qsOy", &six_rows(), 0, None),
            rune("qsTea", &six_rows(), 0, None),
            rune("qsPea.half", &six_rows(), 0, None),
            rune("qsPea", &six_rows(), 0, None),
            rune("periodcentered", &["#"], 2, None),
        ];
        let font = assemble(Variant::Senior, &runes, None, &names(), false, None).unwrap();
        let order: Vec<&str> = font
            .glyphs
            .iter()
            .map(|glyph| glyph.name.as_str())
            .collect();
        assert_eq!(
            order,
            [
                ".notdef",
                "space",
                "periodcentered",
                "uni200C",
                "qsPea",
                "qsPea.half",
                "qsTea",
                "qsTea_qsOy"
            ]
        );
        let pea = &font.glyphs[4];
        assert_eq!((pea.advance, pea.lsb), (200, 50));
        assert_eq!(
            pea.contours,
            vec![vec![
                (150, 0),
                (200, 0),
                (200, 150),
                (100, 150),
                (100, 300),
                (50, 300),
                (50, 100),
                (150, 100)
            ]]
        );
        let dot = &font.glyphs[2];
        assert_eq!((dot.advance, dot.lsb), (150, 50));
        assert_eq!(
            dot.contours,
            vec![vec![(50, 100), (100, 100), (100, 150), (50, 150)]]
        );
        assert_eq!((font.glyphs[1].advance, font.glyphs[3].advance), (350, 0));
        assert_eq!(
            font.glyphs[0].contours,
            vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]]
        );
        assert_eq!(
            font.cmap,
            BTreeMap::from([(0x20, 1), (0xB7, 2), (0x200C, 3), (0xE650, 4), (0xE652, 6)])
        );
        assert_eq!(font.metadata.font_name, "AbbotsMortonSpaceportSenior");
    }

    /// Bold widens every pixel half a pixel to the right and keeps every advance and bearing.
    #[test]
    fn bold_widens_the_ink_and_keeps_the_metrics() {
        let runes = vec![rune("qsPea", &six_rows(), 0, None)];
        let regular = assemble(Variant::Senior, &runes, None, &names(), false, None).unwrap();
        let bold = assemble(Variant::Senior, &runes, None, &names(), true, None).unwrap();
        for (r, b) in regular.glyphs.iter().zip(&bold.glyphs) {
            assert_eq!((r.advance, r.lsb), (b.advance, b.lsb));
        }
        assert_eq!(
            bold.glyphs[0].contours,
            vec![vec![(50, 0), (275, 0), (275, 250), (50, 250)]]
        );
        assert_eq!(bold.glyphs[3].bounds(), Some((50, 0, 225, 300)));
        assert_eq!(bold.glyphs[2].advance, 0);
    }

    /// A combining mark's ink centers on the origin and its bearing is 0; a composite lays its accent over its base at the base's anchor, moved by the adjustments of the mark whose bitmap the accent aliases.
    #[test]
    fn marks_center_on_the_origin_and_composites_take_their_marks_adjustments() {
        let text = "metadata:\n  font_name: F\n  version: 17.009\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n  strikeout_thickness: 50\n  underline_position: -100\n  underline_thickness: 50\nglyphs:\n  acute.prop:\n    y_offset: 7\n    bitmap: &ACUTE\n      - \" #\"\n      - \"# \"\n  uni0301.prop:\n    advance_width: 0\n    is_mark: true\n    y_offset: 7\n    bitmap: *ACUTE\n    base_x_adjust:\n      E: 1\n  E.prop:\n    top_mark_y: 9\n    bitmap:\n      - \"###\"\n      - \"#  \"\n      - \"###\"\n  Eacute.prop:\n    base: E\n    top: acute\n  space.prop:\n    advance_width: 7\n";
        let file = parse_glyph_file(text, 0).unwrap();
        let sources = FontSources {
            metadata: file.metadata.unwrap(),
            glyphs: file.glyphs,
            kerning: file.kerning,
        };
        let names =
            parse_glyph_names("space: 0x20\nacute: 0xB4\nE: 0x45\nEacute: 0xC9\nuni0301: 0x301\n")
                .unwrap();
        let font = assemble(Variant::Junior, &[], Some(&sources), &names, false, None).unwrap();
        let by_name: HashMap<&str, &Glyph> = font
            .glyphs
            .iter()
            .map(|glyph| (glyph.name.as_str(), glyph))
            .collect();
        let mark = by_name["uni0301"];
        assert_eq!((mark.advance, mark.lsb), (0, 0));
        assert_eq!(mark.bounds(), Some((-50, 350, 50, 450)));
        let composite = by_name["Eacute"];
        assert_eq!(composite.advance, 250);
        // The base's three columns with the acute's two centered on them and moved a pixel right; the acute's top row at the top.
        assert_eq!(composite.bounds(), Some((50, 0, 200, 550)));
        assert!(
            composite
                .contours
                .iter()
                .any(|contour| contour.contains(&(200, 500)))
        );
        assert_eq!(font.metadata.version, 17.009);
    }

    /// The sources of one glyph file's `glyphs` mapping, `glyphs` its body, with the metadata of a font of runes alone.
    fn sources(glyphs: &str) -> FontSources {
        let file = parse_glyph_file(&format!("glyphs:\n{glyphs}"), 0).unwrap();
        FontSources {
            metadata: Metadata::senior_default(),
            glyphs: file.glyphs,
            kerning: file.kerning,
        }
    }

    /// Two glyphs of the font at one code point are refused, naming both and the code point: a second name of a character, two names the glyph-name map gives one code point, or a glyph beside `space` at U+0020. A record that takes another's name is not a second glyph, and a proportional record's plain name is not one in Mono.
    #[test]
    fn two_glyphs_at_one_code_point_are_refused() {
        let space = "  space.prop: {advance_width: 7}\n";
        let junior = |glyphs: &str, names: &GlyphNames| {
            let sources = sources(&format!("{space}{glyphs}"));
            assemble(Variant::Junior, &[], Some(&sources), names, false, None)
        };
        let problem = |one: &str, other: &str, code: &str| {
            format!(
                "the glyphs '{one}' and '{other}' both stand for {code}, and the cmap maps a code point to one glyph: leave one out, or correct the code point postscript_glyph_names.yaml gives its name"
            )
        };
        assert_eq!(
            junior(
                "  e.prop: {bitmap: ['#']}\n  uni0065.prop: {bitmap: ['#']}\n",
                &names()
            )
            .unwrap_err(),
            problem("e", "uni0065", "U+0065")
        );
        assert_eq!(
            junior("  uni0020: {bitmap: ['#']}\n", &names()).unwrap_err(),
            problem("space", "uni0020", "U+0020")
        );
        let runes = [
            rune("qsPea", &six_rows(), 0, None),
            rune("qsTea", &six_rows(), 0, None),
        ];
        let mut one_code = names();
        one_code.insert("qsTea".to_owned(), 0xE650);
        assert_eq!(
            assemble(Variant::Senior, &runes, None, &one_code, false, None).unwrap_err(),
            problem("qsPea", "qsTea", "U+E650")
        );
        let one = junior(
            "  acute: {bitmap: ['#']}\n  acute.prop: {bitmap: ['##']}\n",
            &names(),
        )
        .unwrap();
        assert_eq!(one.glyphs[usize::from(one.cmap[&0xB4])].name, "acute");

        let keyed = sources("  acute: {bitmap: ['#']}\n  uni00B4.prop: {bitmap: ['##']}\n").glyphs;
        let (order, cmap) = inventory(&keyed, &names(), &[], &|_| false, true).unwrap();
        assert_eq!(order, [".notdef", "space", "acute"]);
        assert_eq!(cmap[&0xB4], "acute");
        // A Departure Mono glyph stands where Departure Mono's cmap puts it, whatever its name stands for.
        let keyed = sources("  uni00B4: {bitmap: ['#']}\n  acute: {bitmap: ['#']}\n").glyphs;
        let moved = [("acute".to_owned(), 0x2CA)];
        let (_, cmap) = inventory(&keyed, &names(), &moved, &|name| name == "acute", true).unwrap();
        assert_eq!((&*cmap[&0xB4], &*cmap[&0x2CA]), ("uni00B4", "acute"));
        let met = [("acute".to_owned(), 0xB4)];
        assert_eq!(
            inventory(&keyed, &names(), &met, &|_| false, true).unwrap_err(),
            problem("uni00B4", "acute", "U+00B4")
        );
        // One of the two is Departure Mono's, before the other in the font or after it.
        for (first, second) in [("uni00B4", "acute"), ("acute", "uni00B4")] {
            let keyed = sources(&format!(
                "  {first}: {{bitmap: ['#']}}\n  {second}: {{bitmap: ['#']}}\n"
            ))
            .glyphs;
            assert_eq!(
                inventory(&keyed, &names(), &met, &|name| name == "acute", true).unwrap_err(),
                format!(
                    "the glyphs '{first}' and '{second}' both stand for U+00B4, and the cmap maps a code point to one glyph: 'acute' is Departure Mono's, which Mono takes whole and no glyph file holds, so key the record of 'uni00B4' as 'uni00B4.prop', which Junior and Senior draw and Mono does not, or leave it out"
                )
            );
        }
    }

    /// A composite whose base or accent is itself a composite is refused, naming both, since only a bitmap can be laid.
    #[test]
    fn a_composite_of_a_composite_is_refused() {
        let refused = |glyphs: &str| {
            let sources = sources(&format!(
                "  space.prop: {{advance_width: 7}}\n  a.prop: {{bitmap: ['# #'], top_mark_y: 2, bottom_mark_y: 0}}\n  acute: {{bitmap: ['#']}}\n  aring.prop: {{base: a, top: acute, top_mark_y: 4}}\n{glyphs}"
            ));
            assemble(Variant::Junior, &[], Some(&sources), &names(), false, None).unwrap_err()
        };
        assert_eq!(
            refused("  uni01FB.prop: {base: aring, top: acute}\n"),
            "Composite glyph 'uni01FB' has the composite 'aring' as its base, and a composite is laid out from glyphs with bitmaps of their own: give 'aring' a bitmap, or name another base"
        );
        for side in ["top", "bottom"] {
            assert!(
                refused(&format!("  uni01FB.prop: {{base: a, {side}: aring}}\n")).starts_with(
                    &format!(
                        "Composite glyph 'uni01FB' has the composite 'aring' as its {side} accent,"
                    )
                )
            );
        }
    }

    /// An accent sits over an off-center base where the `mark` feature puts the combining mark of its bitmap: a composite's ink is its base's and the mark's, moved from the mark's anchor to the base's, above and below, with an adjustment of the mark's and without.
    #[test]
    fn an_accent_lands_where_its_mark_attaches() {
        for adjust in ["", ", base_x_adjust: {j: -1}"] {
            let sources = sources(&format!(
                "  space.prop: {{advance_width: 7}}\n  j.prop: {{bitmap: ['    #', '    #', '#####'], top_mark_y: 4, top_mark_x: 1, bottom_mark_y: -1, bottom_mark_x: -1}}\n  asciicircum: {{bitmap: &TOP [' # ', '# #']}}\n  uni0302.prop: {{bitmap: *TOP, is_mark: true, advance_width: 0, y_offset: 6{adjust}}}\n  cedilla: {{bitmap: &LOW ['## ', ' ##']}}\n  uni0327.prop: {{bitmap: *LOW, is_mark: true, advance_width: 0, y_offset: -2}}\n  jhat.prop: {{base: j, top: asciicircum, bottom: cedilla}}\n"
            ));
            let font =
                assemble(Variant::Junior, &[], Some(&sources), &names(), false, None).unwrap();
            let ink = |name: &str| {
                let glyph = font.glyphs.iter().find(|glyph| glyph.name == name);
                glyph.expect("the glyph").contours.clone()
            };
            let text =
                crate::latin_fea::mark_fea(&proportional_records(&sources.glyphs), 50).unwrap();
            // The numbers of the first anchor after `before`.
            let anchor = |before: &str| -> Point {
                let (_, rest) = text.split_once(before).expect(before);
                let (point, _) = rest
                    .trim_start()
                    .strip_prefix("<anchor ")
                    .and_then(|rest| rest.split_once('>'))
                    .expect("an anchor");
                let (x, y) = point.split_once(' ').expect("two numbers");
                (x.parse().unwrap(), y.parse().unwrap())
            };
            let mut whole = ink("j");
            for mark in ["uni0302", "uni0327"] {
                let own = anchor(&format!("markClass {mark}"));
                let class = text
                    .lines()
                    .find(|line| line.contains(&format!("markClass {mark} ")))
                    .and_then(|line| line.split('@').nth(1))
                    .expect("a class")
                    .trim_end_matches(';');
                let base = anchor(&format!("lookup {class} {{\n        pos base j"));
                whole.extend(ink(mark).into_iter().map(|contour| {
                    contour
                        .into_iter()
                        .map(|(x, y)| (x + base.0 - own.0, y + base.1 - own.1))
                        .collect::<Vec<Point>>()
                }));
            }
            whole.sort();
            let mut composite = ink("jhat");
            composite.sort();
            assert_eq!(composite, whole, "{adjust}");
        }
    }

    /// A combining mark whose advance is not 0, drawn or empty, by its bitmap or as given, is refused, naming it.
    #[test]
    fn a_combining_mark_that_advances_is_refused() {
        for (fields, advance) in [
            ("bitmap: ['##']", 200),
            ("bitmap: ['##'], advance_width: 1", 50),
            ("bitmap: []", 350),
        ] {
            let sources = sources(&format!(
                "  space.prop: {{advance_width: 7}}\n  uni0301.prop: {{{fields}, is_mark: true}}\n"
            ));
            assert_eq!(
                assemble(Variant::Junior, &[], Some(&sources), &names(), false, None).unwrap_err(),
                format!(
                    "the combining mark 'uni0301' has an advance of {advance} units, where a mark takes none in Junior and Senior: key its record 'uni0301.prop' and give that `advance_width: 0`; a mark Mono is to have as well takes a plain record too, 'uni0301', with no `advance_width`"
                )
            );
        }
    }

    /// Mono refuses a mark narrower than its cell, and the records the two refusals ask for give a mark of no advance in Junior and one of a full cell in Mono.
    #[test]
    fn a_mark_s_records_are_right_in_mono_and_junior() {
        let departure = crate::departure::read(
            concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/../../reference/DepartureMono-Regular.otf"
            ),
            50,
        )
        .unwrap();
        let advance = |variant: Variant, marks: &str| {
            let sources = sources(&format!(
                "  space.prop: {{advance_width: 7}}\n  space: {{advance_width: 7}}\n{marks}"
            ));
            let bundled = (variant == Variant::Mono).then_some(&departure);
            assemble(variant, &[], Some(&sources), &names(), false, bundled).map(|font| {
                font.glyphs
                    .iter()
                    .find(|glyph| glyph.name == "uni0313")
                    .map(|glyph| glyph.advance)
            })
        };
        assert_eq!(
            advance(
                Variant::Mono,
                "  uni0313: {bitmap: ['##'], is_mark: true, advance_width: 0}\n"
            )
            .unwrap_err(),
            "the combining mark 'uni0313' has an advance of 0 units in Mono, where a mark fills a cell of 350: leave `advance_width` out of its plain record, and put the `advance_width: 0` that Junior and Senior take on a record of its own, 'uni0313.prop'"
        );
        let prop = "  uni0313.prop: {bitmap: ['##'], is_mark: true, advance_width: 0}\n";
        let both = format!("  uni0313: {{bitmap: ['##'], is_mark: true}}\n{prop}");
        assert_eq!(advance(Variant::Mono, &both), Ok(Some(350)));
        assert_eq!(advance(Variant::Junior, &both), Ok(Some(0)));
        assert_eq!(advance(Variant::Mono, prop), Ok(None));
        assert_eq!(advance(Variant::Junior, prop), Ok(Some(0)));
    }

    /// An accent moved past the canvas is refused, saying what moved it and what to do; a composite with a bitmap of its own is drawn.
    #[test]
    fn an_accent_moved_past_the_letter_is_refused_with_its_reason() {
        let drawn = |fields: &str, adjust: &str, composite: &str| {
            let sources = sources(&format!(
                "  space.prop: {{advance_width: 7}}\n  j.prop: {{bitmap: ['  #', '###'], top_mark_y: 3, bottom_mark_y: 0{fields}}}\n  asciicircum: {{bitmap: &TOP [' # ', '# #']}}\n  uni0302.prop: {{bitmap: *TOP, is_mark: true, advance_width: 0{adjust}}}\n  jhat.prop: {{base: j, {composite}}}\n"
            ));
            assemble(Variant::Junior, &[], Some(&sources), &names(), false, None).map(|_| ())
        };
        let top = "top: asciicircum";
        let field = "the `top_mark_x` of its base 'j'";
        let adjusted =
            "the `base_x_adjust` for 'j' of the combining mark it is drawn as".to_owned();
        for (fields, adjust, composite, column, accent, moves) in [
            (
                ", top_mark_x: 1",
                "",
                top,
                3,
                "top",
                format!("1 pixel right by {field}"),
            ),
            (
                ", bottom_mark_x: -2",
                "",
                "bottom: asciicircum",
                -1,
                "bottom",
                "2 pixels left by the `bottom_mark_x` of its base 'j'".to_owned(),
            ),
            (
                "",
                ", base_x_adjust: {j: 1}",
                top,
                3,
                "top",
                format!("1 pixel right by {adjusted}"),
            ),
            (
                ", top_mark_x: 2",
                ", base_x_adjust: {j: -1}",
                top,
                3,
                "top",
                format!("2 pixels right by {field} and 1 pixel left by {adjusted}"),
            ),
        ] {
            assert_eq!(
                drawn(fields, adjust, composite).unwrap_err(),
                format!(
                    "Composite glyph 'jhat' lays a pixel at column {column}, outside its 3-pixel canvas: its {accent} accent 'asciicircum', moved {moves}, overhangs the wider of the letter and the accent, and a composite is no wider than that: give 'jhat' a bitmap of its own"
                )
            );
        }
        let own = "top: asciicircum, bitmap: [' #  ', '# # ', '    ', '  # ', '### ']";
        assert!(drawn(", top_mark_x: 1", "", own).is_ok());
    }

    /// An adjustment for a base the font has no glyph of is refused, naming the mark, the field and the base, whichever field holds it; in Mono only a record that is a glyph of the font is held to it.
    #[test]
    fn an_adjustment_for_no_glyph_of_the_font_is_refused() {
        for (field, by) in [
            ("base_x_adjust", "1"),
            ("base_y_adjust", "1"),
            ("mark_base_x_adjust", "0.5"),
            ("mark_base_y_adjust", "0.5"),
        ] {
            let of = |base: &str| {
                sources(&format!(
                    "  space.prop: {{advance_width: 7}}\n  A.prop: {{bitmap: ['#']}}\n  uni0301.prop: {{bitmap: ['#'], is_mark: true, advance_width: 0, {field}: {{A: {by}, {base}: {by}}}}}\n"
                ))
            };
            let junior = |sources: &FontSources| {
                assemble(Variant::Junior, &[], Some(sources), &names(), false, None)
            };
            assert_eq!(
                junior(&of("AA")).unwrap_err(),
                format!(
                    "Glyph 'uni0301' adjusts for the base 'AA' in its `{field}`, and the font has no glyph of that name"
                )
            );
            // A record's key is not its glyph's name.
            assert!(junior(&of("A.prop")).is_err());
            assert!(junior(&of("space")).is_ok());
            assert_eq!(check_adjustments(&of("AA").glyphs, true), Ok(()));
        }
    }

    #[test]
    fn what_the_compile_cannot_draw_is_refused_by_name() {
        let refused = |runes: Vec<RuneGlyph>| {
            assemble(Variant::Senior, &runes, None, &names(), false, None).unwrap_err()
        };
        for stray in ["$ #", "1 #", ". #"] {
            let mut rows = six_rows();
            rows[2] = stray;
            assert_eq!(
                refused(vec![rune("qsPea", &rows, 0, None)]),
                format!(
                    "Glyph 'qsPea' row 2, {stray:?}, holds {:?}, where a pixel is `#` for ink or a space for blank",
                    stray.chars().next().unwrap()
                )
            );
        }
        assert_eq!(
            refused(vec![rune("qsPea", &["##", "#"], 0, None)]),
            "Glyph 'qsPea' has inconsistent row widths: [2, 1]"
        );
        assert_eq!(
            refused(vec![rune("qsPea", &["#"; 7], 0, None)]),
            "Glyph 'qsPea' has 7 rows, expected 6 or 9"
        );
        assert_eq!(
            refused(vec![rune("qsPea", &["#"; 6], -3, None)]),
            "Glyph 'qsPea' has y_offset=-3 but bitmap has 6 rows, expected 9 or 12"
        );
        assert_eq!(
            refused(vec![rune("qsAngleParenLeft", &["#"; 9], 0, None)]),
            "Glyph 'qsAngleParenLeft' has 9 rows, expected 12 (angled parenthesis)"
        );
    }
}
