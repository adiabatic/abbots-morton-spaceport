//! Read-back of Bold against Regular, of the boundary glyphs' ink, and of the glyph-facts sidecar against the glyph order ([`crate::readback`]).
//!
//! Bold holds Regular's layout tables and cmap byte for byte, its `usMaxContext`, glyph order and advances, and draws every glyph as Regular's outline with each filled run widened by the overstrike to the right. An outline is compared as horizontal bands, each with its filled x intervals ([`filled_bands`]): the outline's own y coordinates cut it into bands, and the nonzero winding of the vertical edges at a band's middle gives the intervals, of which one with no width is no ink and is left out; Regular's are widened ([`overstruck`]), and runs of adjacent bands with equal intervals are joined ([`coalesced`]), so outlines cut at different y coordinates compare alike. A boundary glyph's ink is the bounds of its outline's points ([`bounds`]), which no pixel outline draws with a curve.

use crate::cff::{Cff, PathOp};
use crate::otf::{self, Sfnt};
use crate::pyjson::{Json, repr_list};
use crate::readback::{Ctx, PIXEL};

/// The tables Bold must hold byte for byte as Regular does.
const SHARED_TABLES: [&[u8; 4]; 4] = [b"GDEF", b"GSUB", b"GPOS", b"cmap"];

/// What read-back reads of a font for the Bold check.
pub struct Bold<'a> {
    tables: Vec<Option<&'a [u8]>>,
    max_context: u16,
    advances: Vec<u16>,
    cff: Cff<'a>,
}

impl<'a> Bold<'a> {
    pub fn read(data: &'a [u8]) -> Result<Self, String> {
        let sfnt = Sfnt::parse(data)?;
        let cff = Cff::parse(sfnt.required(b"CFF ")?)?;
        let advances = otf::advances(sfnt.font())?;
        if advances.len() != cff.glyph_order().len() {
            return Err(format!(
                "its maxp counts {} glyphs where its CFF table holds {}",
                advances.len(),
                cff.glyph_order().len()
            ));
        }
        Ok(Self {
            tables: SHARED_TABLES.iter().map(|tag| sfnt.table(tag)).collect(),
            max_context: otf::max_context(sfnt.font())?,
            advances,
            cff,
        })
    }

    pub fn advances(&self) -> &[u16] {
        &self.advances
    }

    pub fn cff(&self) -> &Cff<'a> {
        &self.cff
    }
}

/// A band of an outline: its bottom, its top, and its filled x intervals.
pub type Band = (i64, i64, Vec<(i64, i64)>);

/// The outline's bands, or the message of a segment no pixel outline draws.
pub fn filled_bands(name: &str, ops: &[PathOp]) -> Result<Vec<Band>, String> {
    let mut edges: Vec<(i64, i64, i64, i64)> = Vec::new();
    let mut start: Option<(i64, i64)> = None;
    let mut current: Option<(i64, i64)> = None;
    let mut edge = |from: (i64, i64), to: (i64, i64)| -> Result<(), String> {
        let ((x0, y0), (x1, y1)) = (from, to);
        if x0 != x1 && y0 != y1 {
            return Err(format!(
                "{name}: the outline holds a diagonal line, which no pixel outline draws"
            ));
        }
        if x0 == x1 && y0 != y1 {
            edges.push((x0, y0.min(y1), y0.max(y1), if y1 > y0 { 1 } else { -1 }));
        }
        Ok(())
    };
    for op in ops {
        match (op, current, start) {
            (PathOp::MoveTo(point), _, _) => {
                start = Some(*point);
                current = Some(*point);
            }
            (PathOp::LineTo(point), Some(from), _) => {
                edge(from, *point)?;
                current = Some(*point);
            }
            (PathOp::ClosePath, Some(from), Some(to)) => {
                edge(from, to)?;
                current = Some(to);
            }
            (other, _, _) => {
                let operator = match other {
                    PathOp::MoveTo(_) => "moveTo",
                    PathOp::LineTo(_) => "lineTo",
                    PathOp::CurveTo(..) => "curveTo",
                    PathOp::ClosePath => "closePath",
                };
                return Err(format!(
                    "{name}: the outline holds a {operator}, which no pixel outline draws"
                ));
            }
        }
    }
    let mut ys: Vec<i64> = edges
        .iter()
        .flat_map(|(_, bottom, top, _)| [*bottom, *top])
        .collect();
    ys.sort_unstable();
    ys.dedup();
    let mut bands = Vec::with_capacity(ys.len().saturating_sub(1));
    for pair in ys.windows(2) {
        let (bottom, top) = (pair[0], pair[1]);
        let middle = bottom + top;
        let mut crossings: Vec<(i64, i64)> = edges
            .iter()
            .filter(|(_, low, high, _)| 2 * low < middle && middle < 2 * high)
            .map(|(x, _, _, direction)| (*x, *direction))
            .collect();
        crossings.sort_unstable();
        let (mut intervals, mut winding, mut left) = (Vec::new(), 0, 0);
        for (x, direction) in crossings {
            let before = winding;
            winding += direction;
            if before == 0 && winding != 0 {
                left = x;
            } else if before != 0 && winding == 0 && left < x {
                intervals.push((left, x));
            }
        }
        bands.push((bottom, top, intervals));
    }
    Ok(bands)
}

/// Every interval widened by `overstrike` to the right, overlapping ones merged.
fn overstruck(bands: Vec<Band>, overstrike: i64) -> Vec<Band> {
    bands
        .into_iter()
        .map(|(bottom, top, intervals)| {
            let mut merged: Vec<(i64, i64)> = Vec::new();
            for (left, right) in intervals {
                match merged.last_mut() {
                    Some(last) if left <= last.1 => last.1 = last.1.max(right + overstrike),
                    _ => merged.push((left, right + overstrike)),
                }
            }
            (bottom, top, merged)
        })
        .collect()
}

/// Runs of adjacent bands with equal intervals joined, empty bands left out.
pub fn coalesced(bands: Vec<Band>) -> Vec<Band> {
    let mut joined: Vec<Band> = Vec::new();
    for (bottom, top, intervals) in bands {
        if intervals.is_empty() {
            continue;
        }
        match joined.last_mut() {
            Some(last) if last.1 == bottom && last.2 == intervals => last.1 = top,
            _ => joined.push((bottom, top, intervals)),
        }
    }
    joined
}

/// Bold against Regular, as the module docs say, its divergences added to `ctx`'s: the report's `bold`.
pub fn verify_bold(ctx: &mut Ctx, regular: &Bold<'_>, bold: &Bold<'_>) -> Result<Json, String> {
    let stage = "bold";
    let overstrike = PIXEL / 2;
    for ((tag, one), other) in SHARED_TABLES.iter().zip(&regular.tables).zip(&bold.tables) {
        let tag = otf::tag_text(**tag);
        match (one, other) {
            (Some(_), None) | (None, Some(_)) => {
                ctx.diverge(format!("{stage}: {tag} is in one font and not the other"));
            }
            (Some(one), Some(other)) if one != other => {
                ctx.diverge(format!(
                    "{stage}: Bold's {tag} is not byte for byte Regular's"
                ));
            }
            _ => {}
        }
    }
    if regular.max_context != bold.max_context {
        ctx.diverge(format!(
            "{stage}: Bold's usMaxContext {} is not Regular's {}",
            bold.max_context, regular.max_context
        ));
    }
    let order = regular.cff.glyph_order();
    if bold.cff.glyph_order() != order {
        ctx.diverge(format!("{stage}: Bold's glyph order is not Regular's"));
        return Ok(Json::Object(vec![("glyphs".to_owned(), Json::count(0))]));
    }
    let mut widened = 0;
    for (gid, name) in order.iter().enumerate() {
        let (regular_advance, bold_advance) = (regular.advances[gid], bold.advances[gid]);
        if regular_advance != bold_advance {
            ctx.diverge(format!(
                "{stage}: {name} advances {bold_advance} in Bold and {regular_advance} in Regular"
            ));
        }
        let bands = filled_bands(name, &regular.cff.outline(gid)?).and_then(|expected| {
            let drawn = filled_bands(name, &bold.cff.outline(gid)?)?;
            Ok((
                coalesced(overstruck(expected, overstrike)),
                coalesced(drawn),
            ))
        });
        match bands {
            Err(error) => ctx.diverge(format!("{stage}: {error}")),
            Ok((expected, drawn)) => {
                if drawn != expected {
                    ctx.diverge(format!(
                        "{stage}: Bold's {name} is not Regular's outline widened {overstrike} units to the right"
                    ));
                } else if !expected.is_empty() {
                    widened += 1;
                }
            }
        }
    }
    Ok(Json::Object(vec![
        ("glyphs".to_owned(), Json::count(order.len())),
        ("overstruck".to_owned(), Json::count(widened)),
        ("overstrike".to_owned(), Json::Int(overstrike)),
    ]))
}

/// The bounds `BoundsPen` gives the glyph `gid`'s outline, as (x min, y min, x max, y max), or none for an empty one. Every point a move or a line reaches counts; a curve, whose bounds `BoundsPen` computes from its extrema, is refused, since no pixel outline draws one.
pub fn bounds(cff: &Cff<'_>, gid: usize) -> Result<Option<(i64, i64, i64, i64)>, String> {
    let mut found: Option<(i64, i64, i64, i64)> = None;
    for op in cff.outline(gid)? {
        let (x, y) = match op {
            PathOp::MoveTo(point) | PathOp::LineTo(point) => point,
            PathOp::ClosePath => continue,
            PathOp::CurveTo(..) => {
                return Err(format!(
                    "the outline of {} holds a curve, which no pixel outline draws",
                    cff.glyph_order()[gid]
                ));
            }
        };
        found = Some(found.map_or((x, y, x, y), |(x0, y0, x1, y1)| {
            (x0.min(x), y0.min(y), x1.max(x), y1.max(y))
        }));
    }
    Ok(found)
}

/// The coverage check: the `glyph_facts.GlyphFactsError` message unless the sidecar names every glyph of the font that draws a rune (its name up to the first dot is one of `runes`) and only glyphs the font holds.
pub fn check_coverage(order: &[String], named: &[String], runes: &[String]) -> Option<String> {
    let mut missing: Vec<&str> = order
        .iter()
        .filter(|name| {
            let rune = name.split('.').next().unwrap_or_default();
            runes.iter().any(|held| held == rune) && !named.contains(name)
        })
        .map(String::as_str)
        .collect();
    missing.sort_unstable();
    missing.dedup();
    let mut extra: Vec<&str> = named
        .iter()
        .filter(|name| !order.contains(name))
        .map(String::as_str)
        .collect();
    extra.sort_unstable();
    extra.dedup();
    if missing.is_empty() && extra.is_empty() {
        return None;
    }
    let mut parts = Vec::new();
    if !missing.is_empty() {
        parts.push(format!(
            "no facts for {} rune glyph(s) of the font, {}",
            missing.len(),
            repr_list(&missing[..missing.len().min(5)])
        ));
    }
    if !extra.is_empty() {
        parts.push(format!(
            "facts for {} glyph(s) the font lacks, {}",
            extra.len(),
            repr_list(&extra[..extra.len().min(5)])
        ));
    }
    Some(format!(
        "the glyph-facts sidecar does not cover the font: {}",
        parts.join("; ")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn square(x: i64, y: i64, size: i64) -> Vec<PathOp> {
        vec![
            PathOp::MoveTo((x, y)),
            PathOp::LineTo((x + size, y)),
            PathOp::LineTo((x + size, y + size)),
            PathOp::LineTo((x, y + size)),
            PathOp::ClosePath,
        ]
    }

    /// Two squares side by side make one band of two intervals; widened by the overstrike they touch and merge, and the bands of two stacked squares with equal runs join.
    #[test]
    fn bands_widen_merge_and_join() {
        let mut ops = square(0, 0, 50);
        ops.extend(square(75, 0, 50));
        let bands = filled_bands("g", &ops).unwrap();
        assert_eq!(bands, [(0, 50, vec![(0, 50), (75, 125)])]);
        assert_eq!(overstruck(bands, 25), [(0, 50, vec![(0, 150)])]);
        let mut stacked = square(0, 0, 50);
        stacked.extend(square(0, 50, 50));
        assert_eq!(
            coalesced(filled_bands("g", &stacked).unwrap()),
            [(0, 100, vec![(0, 50)])]
        );
    }

    /// A path that retraces its own vertical line fills nothing, so widening it gives no ink, by itself or against a square's edge.
    #[test]
    fn a_retraced_line_is_no_ink_to_widen() {
        let line = |x: i64| {
            vec![
                PathOp::MoveTo((x, 0)),
                PathOp::LineTo((x, 50)),
                PathOp::ClosePath,
            ]
        };
        let bands = filled_bands("g", &line(0)).unwrap();
        assert_eq!(bands, [(0, 50, vec![])]);
        assert_eq!(coalesced(overstruck(bands, 25)), []);
        for x in [0, 25, 50, 100] {
            let mut ops = line(x);
            ops.extend(square(0, 0, 50));
            let bands = filled_bands("g", &ops).unwrap();
            assert_eq!(overstruck(bands, 25), [(0, 50, vec![(0, 75)])], "{x}");
        }
    }

    /// A diagonal line and a curve are named as Python names them.
    #[test]
    fn a_segment_no_pixel_outline_draws_is_named() {
        let diagonal = [
            PathOp::MoveTo((0, 0)),
            PathOp::LineTo((10, 10)),
            PathOp::ClosePath,
        ];
        assert_eq!(
            filled_bands("g", &diagonal).unwrap_err(),
            "g: the outline holds a diagonal line, which no pixel outline draws"
        );
        let curve = [
            PathOp::MoveTo((0, 0)),
            PathOp::CurveTo((0, 1), (1, 1), (1, 0)),
        ];
        assert_eq!(
            filled_bands("g", &curve).unwrap_err(),
            "g: the outline holds a curveTo, which no pixel outline draws"
        );
    }

    /// The sidecar's coverage message names the missing rune glyphs and the glyphs the font lacks, five of each.
    #[test]
    fn the_sidecar_covers_the_rune_glyphs_alone() {
        let order: Vec<String> = ["space", "qsPea", "qsPea.half", "qsTea"]
            .map(String::from)
            .to_vec();
        let runes: Vec<String> = vec!["qsPea".into(), "qsTea".into()];
        let named: Vec<String> = ["qsPea", "qsTea"].map(String::from).to_vec();
        assert_eq!(
            check_coverage(&order, &named, &runes).as_deref(),
            Some(
                "the glyph-facts sidecar does not cover the font: no facts for 1 rune glyph(s) of the font, ['qsPea.half']"
            )
        );
        let named: Vec<String> = ["qsPea", "qsPea.half", "qsTea", "qsGone"]
            .map(String::from)
            .to_vec();
        assert_eq!(
            check_coverage(&order, &named, &runes).as_deref(),
            Some(
                "the glyph-facts sidecar does not cover the font: facts for 1 glyph(s) the font lacks, ['qsGone']"
            )
        );
    }
}
