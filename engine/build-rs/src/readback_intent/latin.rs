//! The Latin features the build intends for Senior Regular, computed from the glyph files' records apart from the compile and its feature text ([`latin`]): the pairs the Latin `kern` rules kern, the `ccmp` substitutions of a dotless letter before a top mark, and the anchors `mark` attaches the combining marks at; and the checks that hold the font's lookups to them ([`check`]). Each compares what the lookups do to a pair or a glyph, both ways, whatever subtables and lookups the feature compiler writes it in: what the font lacks, what it does beside, and what it does by another value.
//!
//! - **`kern`.** A rule adds `value` pixels to the advance of each of its left glyphs before each of its right glyphs, and a pair two rules name takes the sum. The left glyphs are the ones `left_family` reaches (a name reaches the glyph it names and every glyph named with a `.` after it), else the ones `left_stance` reaches, else the ones `left` lists, else every glyph whose record's `kerning` does not list the rule; less the ones `except_left` reaches. The right glyphs are the ones whose name ends in `.` and the `right_group`, else the ones `right_family` reaches, else the ones `right_stance` reaches, else the ones `right` lists; less, unless the rule has a `right_group`, the ones `except_right` reaches.
//! - **`ccmp`.** `i` becomes `dotlessi` and `j` becomes `dotlessj` before a top mark, when the font holds both glyphs of the two and a top mark: a combining mark (`is_mark`) whose `y_offset` is 0 or more, or that gives none.
//! - **`mark`.** A combining mark attaches to every base with an anchor of its side, a top mark at `top_mark_y` and any other at `bottom_mark_y`. A base is a glyph that is no mark and draws or gives an advance. Its anchor stands half its advance right of the origin, the advance before the Senior tightening ([`super::senior`]) and the half rounded down to a font unit, moved right by `top_mark_x` or `bottom_mark_x`. The mark's anchor is on the origin's vertical, at the bottom of its bitmap for a top mark and at the top of it for a bottom one. A mark's `base_x_adjust` and `base_y_adjust` for a base, or in their place its `mark_base_x_adjust` and `mark_base_y_adjust` for that base, move the base's anchor for that mark, the sum cut to a whole font unit toward 0.

use std::collections::{BTreeMap, HashMap, HashSet};

use super::ink::units;
use super::senior::Laid;
use super::sources::{Advance, KernRule, Record};
use crate::otf::{Layout, Lookup, MarkKind, Pair, Subtable, Sym, Value};
use crate::pyjson::{Json, repr_list};
use crate::readback::{Ctx, Font, Indices, Plan, chain_rows, lookup_at, single_mapping};
use crate::readback_gpos::latin_kern;

/// A point in font units.
type Point = (i64, i64);

/// The pairs one Latin kern rule kerns, each left glyph before each right glyph, by `value` font units.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Kern {
    left: Vec<String>,
    right: Vec<String>,
    value: i64,
}

/// A combining mark: its anchor, and the anchor of each base it attaches to.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Attached {
    mark: String,
    anchor: Point,
    bases: Vec<(String, Point)>,
}

/// What the Latin features do, as the module docs give it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Latin {
    kerns: Vec<Kern>,
    /// The top marks, and each letter with the dotless one it becomes before them.
    top_marks: Vec<String>,
    dotless: Vec<(String, String)>,
    attached: Vec<Attached>,
}

/// Whether one of `names` reaches `glyph`: it is the glyph's name, or the name's part before one of its dots.
fn reaches(names: &[String], glyph: &str) -> bool {
    names.iter().any(|name| {
        glyph
            .strip_prefix(name.as_str())
            .is_some_and(|rest| rest.is_empty() || rest.starts_with('.'))
    })
}

fn kern(name: &str, rule: &KernRule, laid: &Laid<'_>) -> Kern {
    let of = |wanted: &dyn Fn(&str, &Record) -> bool| -> Vec<String> {
        laid.records
            .iter()
            .filter(|(glyph, record)| wanted(glyph, record))
            .map(|(glyph, _)| glyph.to_owned())
            .collect()
    };
    let excepted = |names: &Option<Vec<String>>, glyph: &str| {
        names.as_ref().is_some_and(|names| reaches(names, glyph))
    };
    let left = of(&|glyph, record| {
        let named = match (&rule.left_family, &rule.left_stance, &rule.left) {
            (Some(names), ..) | (None, Some(names), _) => reaches(names, glyph),
            (None, None, Some(names)) => names.iter().any(|name| name == glyph),
            (None, None, None) => !record.kerning.iter().any(|carried| carried == name),
        };
        named && !excepted(&rule.except_left, glyph)
    });
    let right = of(&|glyph, _| {
        if let Some(group) = &rule.right_group {
            return glyph
                .strip_suffix(group.as_str())
                .is_some_and(|stem| stem.ends_with('.'));
        }
        let named = match (&rule.right_family, &rule.right_stance, &rule.right) {
            (Some(names), ..) | (None, Some(names), _) => reaches(names, glyph),
            (None, None, names) => names.iter().flatten().any(|name| name == glyph),
        };
        named && !excepted(&rule.except_right, glyph)
    });
    Kern {
        left,
        right,
        value: units(i128::from(rule.value) * laid.pixel),
    }
}

/// The base's advance in pixels before the Senior tightening, or none for a glyph that neither draws nor gives one.
fn full_advance(record: &Record) -> Option<i128> {
    match (&record.advance, &record.bitmap) {
        (Advance::Whole(pixels), _) => Some(i128::from(*pixels)),
        (_, Some(bitmap)) if bitmap.rows > 0 => Some(bitmap.width as i128 + 2),
        _ => None,
    }
}

fn top_mark(record: &Record) -> bool {
    record.is_mark && record.y_offset.unwrap_or(0) >= 0
}

fn attached(mark: &str, record: &Record, laid: &Laid<'_>) -> Attached {
    let pixel = laid.pixel;
    let on_top = top_mark(record);
    let rows = record.bitmap.as_ref().map_or(0, |bitmap| bitmap.rows);
    let height = i128::from(record.y_offset.unwrap_or(0)) + if on_top { 0 } else { rows as i128 };
    let moved =
        |over: &Option<Vec<(String, f64)>>, under: &Option<Vec<(String, i64)>>, base: &str| {
            let over = over.iter().flatten().find(|(name, _)| name == base);
            let under = under.iter().flatten().find(|(name, _)| name == base);
            over.map(|(_, pixels)| *pixels)
                .or(under.map(|(_, pixels)| *pixels as f64))
                .unwrap_or(0.0)
        };
    let at = |units: i128, pixels: f64| (units as f64 + pixels * pixel as f64).trunc() as i64;
    let bases = laid
        .records
        .iter()
        .filter(|(_, base)| !base.is_mark)
        .filter_map(|(name, base)| {
            let (up, right) = if on_top {
                (base.top_mark_y, base.top_mark_x)
            } else {
                (base.bottom_mark_y, base.bottom_mark_x)
            };
            let middle = (full_advance(base)? * pixel).div_euclid(2);
            let x = middle + i128::from(right.unwrap_or(0)) * pixel;
            let y = i128::from(up?) * pixel;
            let point = (
                at(
                    x,
                    moved(&record.mark_base_x_adjust, &record.base_x_adjust, name),
                ),
                at(
                    y,
                    moved(&record.mark_base_y_adjust, &record.base_y_adjust, name),
                ),
            );
            Some((name.to_owned(), point))
        })
        .collect();
    Attached {
        mark: mark.to_owned(),
        anchor: (0, units(height * pixel)),
        bases,
    }
}

/// What the Latin features of the font of `laid`'s records do, with the glyph files' Latin kern rules.
pub fn latin<'k>(laid: &Laid<'_>, kerning: impl Iterator<Item = (&'k str, &'k KernRule)>) -> Latin {
    let top_marks: Vec<String> = laid
        .records
        .iter()
        .filter(|(_, record)| top_mark(record))
        .map(|(name, _)| name.to_owned())
        .collect();
    let holds = |name: &str| laid.records.get(name).is_some();
    let dotless = [("i", "dotlessi"), ("j", "dotlessj")]
        .into_iter()
        .filter(|(letter, dotless)| !top_marks.is_empty() && holds(letter) && holds(dotless))
        .map(|(letter, dotless)| (letter.to_owned(), dotless.to_owned()))
        .collect();
    Latin {
        kerns: kerning.map(|(name, rule)| kern(name, rule, laid)).collect(),
        top_marks,
        dotless,
        attached: laid
            .records
            .iter()
            .filter(|(_, record)| record.is_mark)
            .map(|(name, record)| attached(name, record, laid))
            .collect(),
    }
}

/// What a pair adjustment adds to a pair's first glyph and then its second: x and y placement, x and y advance.
type Moves = [i64; 8];

fn moves(one: Option<Value>, two: Option<Value>) -> Moves {
    let [a, b, c, d] = one.map_or([0; 4], four);
    let [e, f, g, h] = two.map_or([0; 4], four);
    [a, b, c, d, e, f, g, h]
}

fn four(value: Value) -> [i64; 4] {
    [
        value.x_placement,
        value.y_placement,
        value.x_advance,
        value.y_advance,
    ]
    .map(i64::from)
}

fn moves_text(moves: &Moves) -> String {
    let [0, 0, advance, 0, 0, 0, 0, 0] = moves else {
        return format!("by {moves:?} (each glyph's placement and advance)");
    };
    format!("by {advance}")
}

/// Adds what the lookup does to each pair: of the subtables in order, the first that lists the pair decides it, and a subtable of classes lists every pair whose first glyph it covers.
fn add_pairs(
    ctx: &Ctx,
    index: u16,
    lookup: &Lookup,
    pairs: &mut HashMap<(Sym, Sym), Moves>,
) -> Result<(), String> {
    let mut listed: HashSet<(Sym, Sym)> = HashSet::new();
    let mut ended: HashSet<Sym> = HashSet::new();
    let mut add = |pair: (Sym, Sym), by: Moves| {
        let held = pairs.entry(pair).or_default();
        for (sum, by) in held.iter_mut().zip(by) {
            *sum += by;
        }
    };
    for subtable in &lookup.subtables {
        match subtable {
            Subtable::PairPos(Pair::Glyphs { coverage, sets }) => {
                for (&first, set) in coverage.iter().zip(sets) {
                    if ended.contains(&first) {
                        continue;
                    }
                    for (second, one, two) in set {
                        if listed.insert((first, *second)) {
                            add((first, *second), moves(*one, *two));
                        }
                    }
                }
            }
            Subtable::PairPos(Pair::Classes {
                coverage,
                first,
                second,
                moving,
            }) => {
                let order = Sym::try_from(ctx.glyphs.order_len()).expect("a glyph id fits u32");
                let lead: HashMap<Sym, u16> = first.0.iter().copied().collect();
                let follow: HashMap<Sym, u16> = second.0.iter().copied().collect();
                let mut seconds: HashMap<u16, Vec<Sym>> = HashMap::new();
                for glyph in 0..order {
                    let class = follow.get(&glyph).copied().unwrap_or(0);
                    seconds.entry(class).or_default().push(glyph);
                }
                for glyph in coverage {
                    if !ended.insert(*glyph) {
                        continue;
                    }
                    let class = lead.get(glyph).copied().unwrap_or(0);
                    for (_, class2, one, two) in moving.iter().filter(|(held, ..)| *held == class) {
                        for second in seconds.get(class2).into_iter().flatten() {
                            if !listed.contains(&(*glyph, *second)) {
                                add((*glyph, *second), moves(*one, *two));
                            }
                        }
                    }
                }
            }
            other => {
                return Err(format!(
                    "Latin kern: GPOS lookup {index} holds a {} subtable, where the Latin kern rules give pairs alone",
                    other.kind()
                ));
            }
        }
    }
    Ok(())
}

/// The Latin lookups of `kern` move each pair of glyphs as the rules do; returns how many pairs the rules move.
fn check_kern(ctx: &mut Ctx, gpos: Option<&Layout>, plan: &Plan, latin: &Latin) -> usize {
    let mut want: HashMap<(Sym, Sym), Moves> = HashMap::new();
    for kern in &latin.kerns {
        let held = |names: &[String]| -> Vec<Sym> {
            names
                .iter()
                .filter(|name| ctx.glyphs.gid_of(name).is_some())
                .filter_map(|name| ctx.glyphs.find(name))
                .collect()
        };
        let (left, right) = (held(&kern.left), held(&kern.right));
        for first in left {
            for second in &right {
                want.entry((first, *second)).or_default()[2] += kern.value;
            }
        }
    }
    want.retain(|_, moves| *moves != Moves::default());
    let mut have: HashMap<(Sym, Sym), Moves> = HashMap::new();
    for index in gpos.map_or_else(Vec::new, |gpos| latin_kern(ctx, gpos, plan)) {
        let lookup = gpos.and_then(|gpos| lookup_at(&gpos.lookups, i64::from(index)));
        if let Some(lookup) = lookup
            && let Err(line) = add_pairs(ctx, index, lookup, &mut have)
        {
            ctx.diverge(line);
        }
    }
    let mut parted: BTreeMap<(Moves, Moves), Vec<(Sym, Sym)>> = BTreeMap::new();
    for pair in have
        .keys()
        .chain(want.keys().filter(|pair| !have.contains_key(*pair)))
    {
        let of = |held: &HashMap<(Sym, Sym), Moves>| held.get(pair).copied().unwrap_or_default();
        let (have, want) = (of(&have), of(&want));
        if have != want {
            parted.entry((have, want)).or_default().push(*pair);
        }
    }
    for ((have, want), pairs) in parted {
        let mut named: Vec<(&str, &str)> = pairs
            .iter()
            .map(|(first, second)| (ctx.name(*first), ctx.name(*second)))
            .collect();
        named.sort_unstable();
        let some: Vec<String> = named
            .iter()
            .take(5)
            .map(|(first, second)| format!("{first} {second}"))
            .collect();
        let line = format!(
            "Latin kern: the font moves {} pair(s), {}, {}, where the glyph files' rules move them {}",
            pairs.len(),
            repr_list(&some.iter().map(String::as_str).collect::<Vec<_>>()),
            moves_text(&have),
            moves_text(&want)
        );
        ctx.diverge(line);
    }
    want.len()
}

/// The lookups `ccmp` registers substitute what the module docs say and nothing else; returns how many letters lose their dot.
fn check_ccmp(ctx: &mut Ctx, gsub: Option<&Layout>, latin: &Latin) -> Result<usize, String> {
    let slot = |names: &[String]| format!("[{}]", sorted(names.iter().map(String::as_str)));
    let mut want: Vec<String> = latin
        .dotless
        .iter()
        .map(|(letter, dotless)| format!("{letter} to {dotless} before {}", slot(&latin.top_marks)))
        .collect();
    let mut have: Vec<String> = Vec::new();
    for index in gsub.map_or_else(Vec::new, |gsub| Indices::of(gsub).get("ccmp").to_vec()) {
        let Some(lookup) = gsub.and_then(|gsub| lookup_at(&gsub.lookups, i64::from(index))) else {
            continue;
        };
        let (rows, problems) = chain_rows(ctx, lookup)?;
        for problem in problems {
            ctx.diverge(format!("ccmp: GSUB lookup {index} {problem}"));
        }
        for (at, row) in rows.iter().enumerate() {
            let target = match row.records[..] {
                [(0, target)] if row.backtrack.is_empty() && row.input.len() == 1 => {
                    gsub.and_then(|gsub| lookup_at(&gsub.lookups, i64::from(target)))
                }
                _ => None,
            };
            let (Some(mapping), [marks]) = (target.and_then(single_mapping), &row.lookahead[..])
            else {
                ctx.diverge(format!(
                    "ccmp: rule {at} of GSUB lookup {index} is not the substitution of one letter before one mark"
                ));
                continue;
            };
            let marks = sorted(ctx.sets.get(*marks).iter().map(|mark| ctx.name(*mark)));
            for letter in ctx.sets.get(row.input[0]) {
                if let Some((_, dotless)) = mapping.iter().find(|(from, _)| from == letter) {
                    let (letter, dotless) = (ctx.name(*letter), ctx.name(*dotless));
                    have.push(format!("{letter} to {dotless} before [{marks}]"));
                }
            }
        }
    }
    want.sort_unstable();
    have.sort_unstable();
    for line in have.iter().filter(|line| !want.contains(line)) {
        ctx.diverge(format!(
            "ccmp: the font substitutes {line}, which the glyph files do not give"
        ));
    }
    for line in want.iter().filter(|line| !have.contains(line)) {
        ctx.diverge(format!(
            "ccmp: the font does not substitute {line}, which the glyph files give"
        ));
    }
    Ok(want.len())
}

fn sorted<'n>(names: impl Iterator<Item = &'n str>) -> String {
    let mut names: Vec<&str> = names.collect();
    names.sort_unstable();
    names.join(" ")
}

/// What `mark` attaches: each (mark, base) pair's anchors, the mark's and then the base's.
type Attachments = BTreeMap<(Sym, Sym), (Point, Point)>;

/// The lookups `mark` registers attach every combining mark to every base the module docs give, each at the two anchors they give, and nothing else; returns how many pairs that is.
fn check_mark(ctx: &mut Ctx, gpos: Option<&Layout>, latin: &Latin) -> usize {
    let mut want = Attachments::new();
    for attached in &latin.attached {
        let Some(mark) = ctx.glyphs.find(&attached.mark) else {
            continue;
        };
        for (base, anchor) in &attached.bases {
            if let Some(base) = ctx.glyphs.find(base) {
                want.insert((mark, base), (attached.anchor, *anchor));
            }
        }
    }
    let order = ctx.glyphs.order_len();
    want.retain(|(mark, base), _| (*mark as usize) < order && (*base as usize) < order);
    let mut have = Attachments::new();
    for index in gpos.map_or_else(Vec::new, |gpos| Indices::of(gpos).get("mark").to_vec()) {
        let Some(lookup) = gpos.and_then(|gpos| lookup_at(&gpos.lookups, i64::from(index))) else {
            continue;
        };
        // Within a lookup the first subtable that attaches a pair does, and of two lookups the later moves the mark again.
        let mut own = Attachments::new();
        for subtable in &lookup.subtables {
            let Subtable::MarkPos {
                kind: MarkKind::Base,
                marks,
                bases,
                mark_anchors,
                base_anchors,
            } = subtable
            else {
                ctx.diverge(format!(
                    "mark: GPOS lookup {index} holds a {} subtable, where the glyph files give attachments of a mark to a base alone",
                    subtable.kind()
                ));
                continue;
            };
            let wide = |(x, y): (i16, i16)| (i64::from(x), i64::from(y));
            for (mark, (class, anchor)) in marks.iter().zip(mark_anchors) {
                for (base, anchors) in bases.iter().zip(base_anchors) {
                    if let Some(Some(held)) = anchors.get(usize::from(*class)) {
                        own.entry((*mark, *base))
                            .or_insert((wide(*anchor), wide(*held)));
                    }
                }
            }
        }
        have.extend(own);
    }
    // One line for each mark and each way it parts, with the first base in glyph order as the example.
    let mut parted: BTreeMap<(Sym, &str), Vec<Sym>> = BTreeMap::new();
    for pair in have
        .keys()
        .chain(want.keys().filter(|pair| !have.contains_key(*pair)))
    {
        let how = match (have.get(pair), want.get(pair)) {
            (Some(have), Some(want)) if have == want => continue,
            (Some(_), Some(_)) => "elsewhere",
            (Some(_), None) => "beside",
            _ => "not",
        };
        parted.entry((pair.0, how)).or_default().push(pair.1);
    }
    for ((mark, how), mut bases) in parted {
        bases.sort_unstable();
        let pair = (mark, bases[0]);
        let place = |held: &Attachments| {
            held.get(&pair).map_or_else(String::new, |(mark, base)| {
                format!("its anchor {mark:?} on {base:?}")
            })
        };
        let (name, base) = (ctx.name(mark), ctx.name(bases[0]));
        let others = format!("{} base(s), such as {base}", bases.len());
        let line = match how {
            "elsewhere" => format!(
                "mark: {name} attaches to {others} with {}, where the glyph files put {}",
                place(&have),
                place(&want)
            ),
            "beside" => format!(
                "mark: {name} attaches to {others} with {}, where the glyph files attach it to none",
                place(&have)
            ),
            _ => format!(
                "mark: {name} does not attach to {others}, where the glyph files put {}",
                place(&want)
            ),
        };
        ctx.diverge(line);
    }
    want.len()
}

/// Holds the font's Latin lookups to `latin`: the pairs `kern` moves, the letters `ccmp` changes and the pairs `mark` attaches, each counted.
pub fn check(ctx: &mut Ctx, font: &Font<'_>, plan: &Plan, latin: &Latin) -> Result<Json, String> {
    let kern = check_kern(ctx, font.gpos.as_ref(), plan, latin);
    let ccmp = check_ccmp(ctx, font.gsub.as_ref(), latin)?;
    let mark = check_mark(ctx, font.gpos.as_ref(), latin);
    Ok(Json::Object(vec![
        ("kern_pairs".to_owned(), Json::count(kern)),
        ("ccmp_letters".to_owned(), Json::count(ccmp)),
        ("mark_attachments".to_owned(), Json::count(mark)),
    ]))
}
