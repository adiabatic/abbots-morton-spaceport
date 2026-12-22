//! The ink the build intends for each glyph of Senior Regular, computed from the records' bitmaps apart from the compile ([`drawings`]), and the check that holds the font's outlines and left side bearings to it ([`check`]).
//!
//! A pixel is a square of `pixel_size` font units. The rules, in pixels:
//!
//! - A record's bitmap stands with its bottom row at its `y_offset`, 0 when it gives none.
//! - A composite (a record with `base` and no bitmap row) draws its base's bitmap and then its `top` and its `bottom` accent, each part the glyph [`super::senior`]'s composites name. The canvas is as wide as the widest part, and each part is centered on it, the odd pixel to the right. A top accent's bottom sits on the base's `top_mark_y`, and a bottom accent's top on its `bottom_mark_y`; each is moved right by the base's `top_mark_x` or `bottom_mark_x`, as the `mark` feature moves the base's anchor ([`super::latin`]), and right and up by the `base_x_adjust` and `base_y_adjust` for that base of the combining mark whose bitmap is the accent's.
//! - The ink is centered in the advance the glyph has before the Senior tightening ([`super::senior`]): a bitmap stands half the difference of the advance and its width right of the origin, rounded down to a font unit. In a glyph of no advance it is centered on the origin, half its width to the left, that half rounded down.
//! - The left side bearing is the ink's left edge, 0 for a glyph of no advance and for one whose drawing has no row, and the bitmap's left edge for one whose rows hold no ink.
//! - `space` draws nothing, and `.notdef` is a box 4 pixels wide and 5 high, on the baseline, one pixel right of the origin.
//!
//! Both sides are compared as the bands [`crate::readback_bold`] cuts an outline into, so an outline is held to its ink whatever contours draw it. A composite whose parts the compile refuses has no drawing here, so the compile's own message stands.

use std::collections::HashMap;

use super::senior::{Laid, Records};
use super::sources::{Advance, Bitmap, BitmapId, Record, Runs};
use crate::pyjson::Json;
use crate::readback::{Ctx, Font};
use crate::readback_bold::{Band, coalesced, filled_bands};

/// One glyph's ink in font units: its filled bands, bottom first, adjacent equal ones joined, and its left side bearing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Drawing {
    pub name: String,
    pub bands: Vec<Band>,
    pub bearing: i64,
}

impl Drawing {
    /// The ink's bounds as (x min, y min, x max, y max), or none for a glyph with no ink.
    pub fn bounds(&self) -> Option<(i64, i64, i64, i64)> {
        let left = self.bands.iter().map(|(_, _, runs)| runs[0].0).min()?;
        let right = self
            .bands
            .iter()
            .map(|(_, _, runs)| runs[runs.len() - 1].1)
            .max()?;
        Some((left, self.bands[0].0, right, self.bands.last()?.1))
    }
}

/// The combining marks' adjustments on one axis, keyed by the identity of the mark's bitmap; a later mark of one bitmap replaces an earlier one.
type Adjustments<'r> = HashMap<BitmapId, &'r [(String, i64)]>;

/// The field of a combining mark's record that holds its adjustments on one axis.
type Axis = fn(&Record) -> Option<&Vec<(String, i64)>>;

fn adjustments<'r>(records: &Records<'r>, axis: Axis) -> Adjustments<'r> {
    records
        .iter()
        .filter(|(_, record)| record.is_mark)
        .filter_map(|(_, record)| {
            let id = record.bitmap.as_ref()?.id?;
            Some((id, axis(record)?.as_slice()))
        })
        .collect()
}

/// How far the mark whose bitmap is `accent`'s moves over the base `named`, on one axis.
fn moved(adjustments: &Adjustments<'_>, accent: &Record, named: &str) -> i128 {
    accent
        .bitmap
        .as_ref()
        .and_then(|bitmap| bitmap.id)
        .and_then(|id| adjustments.get(&id))
        .and_then(|pairs| pairs.iter().find(|(name, _)| name == named))
        .map_or(0, |(_, pixels)| i128::from(*pixels))
}

/// A run of inked pixels: its row, counted up from the baseline, its first column and the one past its last, counted from the canvas's left edge.
type Run = (i128, i128, i128);

/// A drawing in pixels: how many rows and columns its canvas has, and its ink.
#[derive(Default)]
struct Pixels {
    rows: i128,
    width: i128,
    ink: Vec<Run>,
}

fn sized(bitmap: Option<&Bitmap>) -> (i128, i128, &[Runs]) {
    bitmap.map_or((0, 0, &[]), |bitmap| {
        (bitmap.rows as i128, bitmap.width as i128, &bitmap.ink)
    })
}

/// `bitmap`'s ink with its bottom row at `bottom` and its left edge at `left`.
fn placed(bitmap: Option<&Bitmap>, bottom: i128, left: i128) -> Vec<Run> {
    let (rows, _, ink) = sized(bitmap);
    ink.iter()
        .enumerate()
        .flat_map(|(index, runs)| {
            let row = bottom + rows - 1 - index as i128;
            runs.iter()
                .map(move |(first, end)| (row, left + *first as i128, left + *end as i128))
        })
        .collect()
}

/// A record's own bitmap, its bottom row at its `y_offset`.
fn own(record: &Record) -> Pixels {
    let (rows, width, _) = sized(record.bitmap.as_ref());
    let bottom = i128::from(record.y_offset.unwrap_or(0));
    Pixels {
        rows,
        width,
        ink: placed(record.bitmap.as_ref(), bottom, 0),
    }
}

/// A composite's drawing, or `None` when the compile refuses it.
fn composite(
    record: &Record,
    laid: &Laid<'_>,
    x: &Adjustments<'_>,
    y: &Adjustments<'_>,
) -> Option<Pixels> {
    let stated = record.base.as_deref()?;
    let named = laid.renamed.get(stated).map_or(stated, String::as_str);
    let base = laid.records.part(named)?;
    let mut drawn = own(base);
    let mut bottom = i128::from(base.y_offset.unwrap_or(0));
    for (accent, anchor, aside, on_top) in [
        (&record.top, base.top_mark_y, base.top_mark_x, true),
        (
            &record.bottom,
            base.bottom_mark_y,
            base.bottom_mark_x,
            false,
        ),
    ] {
        let Some(accent) = accent else {
            continue;
        };
        let accent = laid.records.part(accent)?;
        let (rows, width, _) = sized(accent.bitmap.as_ref());
        let anchor = i128::from(anchor?) + moved(y, accent, named);
        let foot = if on_top { anchor } else { anchor - rows };
        let top = (bottom + drawn.rows).max(foot + rows);
        bottom = bottom.min(foot);
        let canvas = drawn.width.max(width);
        let shift = (canvas - drawn.width).div_euclid(2);
        for (_, first, end) in &mut drawn.ink {
            *first += shift;
            *end += shift;
        }
        let left = (canvas - width).div_euclid(2)
            + i128::from(aside.unwrap_or(0))
            + moved(x, accent, named);
        drawn.ink.extend(placed(accent.bitmap.as_ref(), foot, left));
        (drawn.rows, drawn.width) = (top - bottom, canvas);
    }
    Some(drawn)
}

/// A number of font units as the bands hold it; one past 64 bits, which no table field holds, stands at their end.
pub fn units(value: i128) -> i64 {
    i64::try_from(value).unwrap_or(if value < 0 { i64::MIN } else { i64::MAX })
}

/// Pixels as bands in font units, the canvas's left edge `left` units right of the origin.
fn bands(mut ink: Vec<Run>, pixel: i128, left: i128) -> Vec<Band> {
    ink.sort_unstable();
    let mut rows: Vec<Band> = Vec::new();
    for (row, first, end) in ink {
        let (bottom, top) = (units(row * pixel), units((row + 1) * pixel));
        let run = (units(left + first * pixel), units(left + end * pixel));
        match rows.last_mut() {
            Some((held, _, runs)) if *held == bottom => match runs.last_mut() {
                Some(last) if run.0 <= last.1 => last.1 = last.1.max(run.1),
                _ => runs.push(run),
            },
            _ => rows.push((bottom, top, vec![run])),
        }
    }
    coalesced(rows)
}

/// The ink of every glyph the build draws, as the module docs give it, in the records' order after `.notdef`.
pub fn drawings(laid: &Laid<'_>) -> Vec<Drawing> {
    let pixel = laid.pixel;
    let x = adjustments(laid.records, |record| record.base_x_adjust.as_ref());
    let y = adjustments(laid.records, |record| record.base_y_adjust.as_ref());
    let advances: HashMap<&str, i128> = laid
        .computed
        .advances
        .iter()
        .map(|(name, advance)| (name.as_str(), *advance))
        .collect();
    let mut found = vec![Drawing {
        name: ".notdef".to_owned(),
        bands: bands((0..5).map(|row| (row, 1, 5)).collect(), pixel, 0),
        bearing: units(pixel),
    }];
    for (name, record) in laid.records.iter() {
        let Some(&advance) = advances.get(name).filter(|_| name != ".notdef") else {
            continue;
        };
        let rows = sized(record.bitmap.as_ref()).0;
        let drawn = if name == "space" {
            Pixels::default()
        } else if rows == 0 && record.base.is_some() {
            match composite(record, laid, &x, &y) {
                Some(drawn) => drawn,
                None => continue,
            }
        } else {
            own(record)
        };
        if drawn.rows <= 0 {
            found.push(Drawing {
                name: name.to_owned(),
                bands: Vec::new(),
                bearing: 0,
            });
            continue;
        }
        let width = drawn.width * pixel;
        let left = if advance == 0 {
            -width.div_euclid(2)
        } else if record.advance == Advance::Absent {
            pixel
        } else {
            (advance - width).div_euclid(2)
        };
        let edge = drawn.ink.iter().map(|(_, first, _)| *first).min();
        found.push(Drawing {
            name: name.to_owned(),
            bands: bands(drawn.ink, pixel, left),
            bearing: if advance == 0 {
                0
            } else {
                units(left + edge.unwrap_or(0) * pixel)
            },
        });
    }
    found
}

/// The filled x intervals of a band.
type Filled = Vec<(i64, i64)>;

/// Where two drawings part, lowest first: the y above which they fill different intervals, and the intervals of each.
fn parting(one: &[Band], other: &[Band]) -> Option<(i64, Filled, Filled)> {
    let mut edges: Vec<i64> = one
        .iter()
        .chain(other)
        .flat_map(|(bottom, top, _)| [*bottom, *top])
        .collect();
    edges.sort_unstable();
    let filled = |bands: &[Band], y: i64| -> Filled {
        bands
            .iter()
            .find(|(bottom, top, _)| (*bottom..*top).contains(&y))
            .map_or_else(Vec::new, |(_, _, runs)| runs.clone())
    };
    edges.into_iter().find_map(|y| {
        let (have, want) = (filled(one, y), filled(other, y));
        (have != want).then_some((y, have, want))
    })
}

fn filled_text(runs: &[(i64, i64)]) -> String {
    if runs.is_empty() {
        return "nothing".to_owned();
    }
    let parts: Vec<String> = runs
        .iter()
        .map(|(left, right)| format!("{left} to {right}"))
        .collect();
    format!("x {}", parts.join(" and "))
}

/// Every glyph the build draws and the font holds draws the ink the build intends; returns how many glyphs were compared. A glyph on one side alone is [`super::check_glyphs`]' to report.
pub fn check(ctx: &mut Ctx, font: &Font<'_>, drawings: &[Drawing]) -> Result<Json, String> {
    let mut compared = 0;
    for drawing in drawings {
        let name = &drawing.name;
        let Some(gid) = ctx.glyphs.gid_of(name) else {
            continue;
        };
        compared += 1;
        match filled_bands(name, &font.cff.outline(gid)?) {
            Err(error) => ctx.diverge(format!("ink: {error}")),
            Ok(bands) => {
                if let Some((y, have, want)) = parting(&coalesced(bands), &drawing.bands) {
                    ctx.diverge(format!(
                        "ink: {name} fills {} above y {y}, where its bitmap fills {}",
                        filled_text(&have),
                        filled_text(&want)
                    ));
                }
            }
        }
    }
    Ok(Json::count(compared))
}

/// Every glyph the build draws and the font holds has the left side bearing the build intends in the `hmtx` of the `style` of the font whose bearings are given: Regular's, or Bold's, whose pixels grow to the right alone.
pub fn check_bearings(ctx: &mut Ctx, style: &str, bearings: &[i16], drawings: &[Drawing]) {
    for drawing in drawings {
        let Some(gid) = ctx.glyphs.gid_of(&drawing.name) else {
            continue;
        };
        let bearing = bearings.get(gid).copied().map(i64::from);
        if bearing.is_some_and(|bearing| bearing != drawing.bearing) {
            ctx.diverge(format!(
                "ink: {} has the left side bearing {} in {style}'s hmtx, where the build intends {}",
                drawing.name,
                bearings[gid],
                drawing.bearing
            ));
        }
    }
}
