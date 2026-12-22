//! The build's intent for Senior Regular, computed apart from the font and its compile: every glyph's advance, the cmap's mapping of code points to glyphs, and the GDEF glyph class of each glyph the build classes, from the records the glyph chain minted, the glyph files and the glyph-name map as [`super::sources`] reads them, and the runes' code points. [`senior`] restates the rules the font compile follows, and calls no function of the compile and reads none of its records, so a compile that departs from the rules, or a font whose tables were edited after it, diverges in read-back ([`super`]'s checks). A rule changed on purpose in the compile changes here too: a red build's message names this file when a divergence is the intent's (`after_tables/read_back.rs`'s `INTENT_NOTE`). `tests/intent_compile.rs` compiles small glyph stores that reach every rule below, and generated ones, and holds the intent to the fonts, and `tests/intent.rs` holds it to goldens.
//!
//! - **The glyphs.** The rune records, each under the key the compile files it by, a `qs` glyph's name with `.prop` after it and any other name as it is, a later record of one key replacing an earlier one, with `space` (7 pixels wide) and `uni200C` (0 wide) when no rune record has their key, as the compile adds them. Each takes its key's proportional name: a key that ends in `.prop`, or holds `.prop.`, names the glyph its key less that `.prop`, in place of the record its plain key names, and every other key names itself. So a `qs` rune record's glyph is named as the record, and the glyph of one the request names `a.prop` is `a`; of two rune records' proportional keys that name one glyph the later in the merged records is kept, as the compile keeps it. In the whole Senior, before them, the glyph-file records under their proportional names, by the same rule; a name a rune record's glyph takes, or a rune record's key less the `.prop` it ends in, is left to the rune record, which stands where a proportional glyph-file record of the glyph's name stood, and a rune record keyed as a glyph-file record the compile keeps takes that record's place in the merged records, before the rune records with no such place, whatever the request's order; and a record that is null, which the compile refuses, is left out, though a null proportional record still takes its name from the plain one. Two proportional keys of glyph-file records that name one glyph are refused, since the compile keeps only the later. `.notdef` is always there.
//! - **Advances.** `.notdef` is 7 pixels wide and `space` is its record's `advance_width`. Every other glyph draws its bitmap, or, for a composite (a record with `base` and no bitmap row), the canvas its base's own bitmap and its `top` and then its `bottom` accent compose to: a part being the glyph its name with `.prop` after it names when there is one (a `x.prop.prop` key names `x.prop`), each accent sits on the base's `top_mark_y` or `bottom_mark_y`, moved by the `base_y_adjust` of the combining mark whose bitmap is the accent's (one YAML node), and the canvas runs from the lower of the two drawings' bottoms to the higher of their tops, as wide as the wider; a base that is itself a composite gives its own bitmap, which it lacks. A glyph whose drawing has no row is its `advance_width` in pixels, or 7 pixels when it gives none. A drawn glyph is its `advance_width` in pixels, or its drawing's width plus a blank pixel each side, less one pixel, the Senior tightening, for a Quikscript glyph (one whose name before its first `.` starts with `qs` or `uniE6`). An advance is a whole number of pixels: any other `advance_width` is refused.
//! - **The cmap.** `space` at U+0020, and each glyph at the code point its name stands for ([`code_point`]), but a glyph whose own name is still proportional (it ends in `.prop` or holds `.prop.`, as the glyph of a `x.prop.prop` key does), which is mapped at no code point, as the compile maps none: a rune's bare glyph, which is named as the rune, at the code point its rune file gives it, or at none for a rune of no code point; any other name of one character at that character, `uniXXXX` at U+XXXX, `uXXXXX` past U+FFFF at U+XXXXX, and a name the glyph-name map holds at its code point. Two glyphs at one code point are refused, as the compile refuses them.
//! - **GDEF glyph classes.** Those of the `mark` feature the glyph data gives: each combining mark (`is_mark`) is class 3 (mark), and each glyph that is no mark, draws or gives an advance, and carries a mark anchor (`top_mark_y`, `bottom_mark_y`) of a side some mark sits on (a mark whose `y_offset` is 0 or more sits on top) is class 1 (base). No glyph is classed when there is no mark or no anchored glyph of either side, since no `mark` feature is written then. The feature text holds no `table GDEF` block, so the feature compiler infers the classes from mark classes and mark attachment lookups, and the rune features hold neither; it infers none from a ligature substitution, so no glyph is of class 2.
//!
//! A font of runes alone holds the rune records and no glyph-file record, at [`RUNES_ALONE_PIXEL_SIZE`] font units a pixel, and classes nothing.
//!
//! # What it refuses
//!
//! Each of these with a message naming the glyph and its glyph file relative to the request's `root`, in this order: among the merged glyph-file records in their order, a record that is neither null nor a mapping (`<file>: glyph <key> is a <type>, where a glyph record is a mapping`, the type named as Python names it, `an int`) and a second proportional key of one name (`<file>: glyph <key> and <file>: glyph <key> both name <name> in the proportional fonts, of which the compile keeps only the later; rename one`); then, among the glyph-file records and then the rune records, an `advance_width` that is no integer (`<file>: glyph <key>'s advance_width is <value>, where an advance is a whole number of pixels`, the value as Python's `repr` writes it, and for a rune record `the glyph chain` in the file's place and the record's name in the request in its key's); then two glyphs at one code point (`<file>: glyph <key> and <file>: glyph <key> both stand for U+<code>, and the cmap maps a code point to one glyph`, a rune record named the same way). Data the compile itself refuses, a composite whose base or accent no record names among them, gets no advance here, so the compile's own message stands.
//!
//! The arithmetic is exact: an advance that does not fit the intent's 16 bits reaches [`super::RawIntent::parse`] as the number it is, which refuses it as it refuses a given intent's.

use std::collections::{BTreeMap, HashMap, HashSet};

use serde_json::{Map, Number, Value};

use super::sources::{Advance, Bitmap, BitmapId, Entry, FontSources, GlyphNames, Minted, Record};

/// The pixel size a compile of runes alone writes its font with.
pub const RUNES_ALONE_PIXEL_SIZE: i64 = 50;
/// The width in pixels of `.notdef`, and of a glyph whose drawing has no row and that gives no advance.
const DEFAULT_PIXELS: i128 = 7;
/// The widths in pixels of `space` and `uni200C` when no rune record names them.
const BOUNDARY_PIXELS: [(&str, i64); 2] = [("space", 7), ("uni200C", 0)];
const GDEF_BASE: u8 = 1;
const GDEF_MARK: u8 = 3;
const PROPORTIONAL: &str = ".prop";

/// The computed intent: each glyph's advance in font units, in the records' order after `.notdef`; each code point's glyph; and each glyph the build gives a GDEF glyph class, with its class.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Computed {
    pub advances: Vec<(String, i128)>,
    pub cmap: BTreeMap<i64, String>,
    pub glyph_classes: Vec<(String, u8)>,
}

impl Computed {
    /// The intent as the request's `intent` carries one (`crate::readback`'s module docs): `advances` and `glyph_classes` as mappings in their order, `cmap` as `[code point, glyph]` pairs in code point order. An advance outside 64 bits is written as a float, which the intent's reader refuses as no integer.
    pub fn document(&self) -> Value {
        let advances: Map<String, Value> = self
            .advances
            .iter()
            .map(|(name, advance)| {
                let number = match i64::try_from(*advance) {
                    Ok(advance) => Number::from(advance),
                    Err(_) => Number::from_f64(*advance as f64).expect("a finite number"),
                };
                (name.clone(), Value::Number(number))
            })
            .collect();
        let cmap: Vec<Value> = self
            .cmap
            .iter()
            .map(|(code, name)| serde_json::json!([code, name]))
            .collect();
        let glyph_classes: Map<String, Value> = self
            .glyph_classes
            .iter()
            .map(|(name, class)| (name.clone(), Value::from(*class)))
            .collect();
        serde_json::json!({"advances": advances, "cmap": cmap, "glyph_classes": glyph_classes})
    }
}

/// The name a proportional key gives its glyph, or `None` for a plain key.
pub fn proportional_name(key: &str) -> Option<String> {
    if let Some(stem) = key.strip_suffix(PROPORTIONAL) {
        return Some(stem.to_owned());
    }
    key.contains(".prop.")
        .then(|| key.replacen(".prop.", ".", 1))
}

/// `text` read as hexadecimal digits alone.
fn hexadecimal(text: &str) -> Option<u32> {
    (!text.is_empty() && text.bytes().all(|byte| byte.is_ascii_hexdigit()))
        .then(|| u32::from_str_radix(text, 16).ok())
        .flatten()
}

/// The code point a glyph name stands for: a one-character name is its character, `uniXXXX` its four hexadecimal digits, `uXXXXX` its five when they are past U+FFFF, and any other name the code point the glyph-name map gives it, if any. A `uni` name whose four characters are not hexadecimal digits alone stands for none, and a `u` name whose five are not is looked up in the map.
pub fn code_point(name: &str, names: &GlyphNames) -> Option<u32> {
    let mut characters = name.chars();
    if let (Some(only), None) = (characters.next(), characters.next()) {
        return Some(u32::from(only));
    }
    let length = name.chars().count();
    if name.starts_with("uni") && length == 7 {
        return hexadecimal(&name[3..]);
    }
    if name.starts_with('u') && !name.starts_with("uni") && length == 6 {
        return match hexadecimal(&name[1..]) {
            Some(code) => (code > 0xFFFF).then_some(code),
            None => names.get(name).copied(),
        };
    }
    names.get(name).copied()
}

/// The records the font is made of, under their glyph names, in their order, a later record of one name replacing an earlier one in its place.
#[derive(Default)]
pub(super) struct Records<'r> {
    order: Vec<(String, &'r Record)>,
    index: HashMap<String, usize>,
}

impl<'r> Records<'r> {
    fn insert(&mut self, name: &str, record: &'r Record) {
        match self.index.get(name) {
            Some(&position) => self.order[position].1 = record,
            None => {
                self.index.insert(name.to_owned(), self.order.len());
                self.order.push((name.to_owned(), record));
            }
        }
    }

    pub(super) fn get(&self, name: &str) -> Option<&'r Record> {
        self.index.get(name).map(|&position| self.order[position].1)
    }

    /// The record of `name` with `.prop` after it when there is one, and of `name` otherwise.
    pub(super) fn part(&self, name: &str) -> Option<&'r Record> {
        self.get(&format!("{name}{PROPORTIONAL}"))
            .or_else(|| self.get(name))
    }

    /// Every glyph's name and record, in order.
    pub(super) fn iter(&self) -> impl Iterator<Item = (&str, &'r Record)> {
        self.order
            .iter()
            .map(|(name, record)| (name.as_str(), *record))
    }
}

/// The font's records as [`senior`] lays them out, which [`super::ink`], [`super::latin`] and [`super::face`] compute the rest of what the build means from: the records under their glyph names, the glyph name each proportional key gives, a pixel's size in font units, and the intent.
pub(super) struct Laid<'r> {
    pub records: &'r Records<'r>,
    pub renamed: &'r HashMap<String, String>,
    pub pixel: i128,
    pub computed: &'r Computed,
}

fn rows(record: &Record) -> usize {
    record.bitmap.as_ref().map_or(0, |bitmap| bitmap.rows)
}

fn width(record: &Record) -> usize {
    record.bitmap.as_ref().map_or(0, |bitmap| bitmap.width)
}

/// The combining marks' `base_y_adjust`, keyed by the identity of the mark's bitmap, so an accent whose bitmap aliases a mark's finds them; a later mark of one bitmap replaces an earlier one.
type Adjustments<'r> = HashMap<BitmapId, &'r [(String, i64)]>;

fn adjustments<'r>(records: &Records<'r>) -> Adjustments<'r> {
    let mut found: Adjustments<'r> = HashMap::new();
    for (_, record) in &records.order {
        if let (true, Some(Bitmap { id: Some(id), .. }), Some(adjust)) =
            (record.is_mark, &record.bitmap, &record.base_y_adjust)
        {
            found.insert(*id, adjust);
        }
    }
    found
}

/// A composite's canvas as the compile composes it, as (rows, width), or `None` when a part it names, or the anchor an accent sits on, is missing, which the compile refuses. A part is the glyph named as the composite names it with `.prop` after it when one is, and the glyph of that name otherwise.
fn composed(
    record: &Record,
    records: &Records<'_>,
    renamed: &HashMap<String, String>,
    adjustments: &Adjustments<'_>,
) -> Option<(i128, usize)> {
    let named = record.base.as_deref()?;
    let base_name = renamed.get(named).map_or(named, String::as_str);
    let base = records.part(base_name)?;
    let mut height = rows(base) as i128;
    let mut drawn = width(base);
    let mut bottom = i128::from(base.y_offset.unwrap_or(0));
    for (accent, anchor, is_top) in [
        (record.top.as_deref(), base.top_mark_y, true),
        (record.bottom.as_deref(), base.bottom_mark_y, false),
    ] {
        let Some(accent) = accent else {
            continue;
        };
        let (accent, anchor) = (records.part(accent)?, anchor?);
        let adjust = accent
            .bitmap
            .as_ref()
            .and_then(|bitmap| bitmap.id)
            .and_then(|id| adjustments.get(&id))
            .and_then(|pairs| pairs.iter().find(|(name, _)| name == base_name))
            .map_or(0, |(_, pixels)| *pixels);
        let mark_y = i128::from(anchor) + i128::from(adjust);
        let accent_height = rows(accent) as i128;
        let (accent_bottom, accent_top) = if is_top {
            (mark_y, mark_y + accent_height)
        } else {
            (mark_y - accent_height, mark_y)
        };
        let top = (bottom + height).max(accent_top);
        bottom = bottom.min(accent_bottom);
        height = top - bottom;
        drawn = drawn.max(width(accent));
        if height <= 0 {
            (height, drawn) = (0, 0);
        }
    }
    Some((height, drawn))
}

/// The GDEF glyph classes, as the module docs give them, in the order the anchored glyphs of each side a mark sits on come, the bottom side's first, and then the marks.
fn glyph_classes(records: &Records<'_>) -> Vec<(String, u8)> {
    let marks: Vec<&(String, &Record)> = records
        .order
        .iter()
        .filter(|(_, record)| record.is_mark)
        .collect();
    let anchored = |top: bool| -> Vec<&str> {
        records
            .order
            .iter()
            .filter(|(_, record)| {
                !record.is_mark
                    && (record.advance != Advance::Absent || rows(record) > 0)
                    && if top {
                        record.top_mark_y.is_some()
                    } else {
                        record.bottom_mark_y.is_some()
                    }
            })
            .map(|(name, _)| name.as_str())
            .collect()
    };
    let (on_top, below) = (anchored(true), anchored(false));
    if marks.is_empty() || (on_top.is_empty() && below.is_empty()) {
        return Vec::new();
    }
    let sits_on_top = |record: &Record| record.y_offset.unwrap_or(0) >= 0;
    let mut classes: Vec<(String, u8)> = Vec::new();
    let mut classed: HashSet<&str> = HashSet::new();
    for (side, held) in [(false, &below), (true, &on_top)] {
        if !marks.iter().any(|(_, mark)| sits_on_top(mark) == side) {
            continue;
        }
        for name in held {
            if classed.insert(name) {
                classes.push(((*name).to_owned(), GDEF_BASE));
            }
        }
    }
    // No mark is among the anchored glyphs, so each is classed once.
    classes.extend(marks.iter().map(|(name, _)| (name.clone(), GDEF_MARK)));
    classes
}

/// One record of the merged glyph data: its key, the name a refusal gives it (a glyph-file record's key, or a rune record's name in the request), whether the glyph chain minted it, and the record, `None` for a null one.
struct Merged<'r> {
    key: &'r str,
    stated: &'r str,
    minted: bool,
    record: Option<&'r Record>,
}

/// The intent for the Senior Regular compiled from the rune records `minted` and, for the whole font, `sources`, as the module docs give it: `names` is the glyph-name map, `rune_codepoints` maps each modeled rune's name to its rune file's code point, `None` for a rune of no code point, and `root` is the checkout the glyph files lie under, which a refusal names them relative to.
#[cfg(test)]
pub fn senior(
    minted: &[Minted],
    sources: Option<&FontSources>,
    names: &GlyphNames,
    rune_codepoints: &HashMap<String, Option<i64>>,
    root: &str,
) -> Result<Computed, String> {
    senior_with(minted, sources, names, rune_codepoints, root, |_| ())
        .map(|(computed, ())| computed)
}

/// [`senior`]'s intent, and what `rest` makes of the records it was computed from.
pub(super) fn senior_with<T>(
    minted: &[Minted],
    sources: Option<&FontSources>,
    names: &GlyphNames,
    rune_codepoints: &HashMap<String, Option<i64>>,
    root: &str,
    rest: impl FnOnce(&Laid<'_>) -> T,
) -> Result<(Computed, T), String> {
    // Each rune record under its key, with the name the request gives it: a `qs` glyph's name with `.prop` after it, and any other name as it is.
    let mut keyed: Vec<(String, &str, Record)> = Vec::new();
    let mut at_key: HashMap<String, usize> = HashMap::new();
    for rune in minted {
        let key = if rune.name.starts_with("qs") {
            format!("{}{PROPORTIONAL}", rune.name)
        } else {
            rune.name.clone()
        };
        let record = Record {
            bitmap: Some(rune.bitmap.clone()),
            y_offset: Some(rune.y_offset),
            advance: rune.advance.clone(),
            ..Record::default()
        };
        match at_key.get(&key) {
            Some(&at) => keyed[at] = (key, &rune.name, record),
            None => {
                at_key.insert(key.clone(), keyed.len());
                keyed.push((key, &rune.name, record));
            }
        }
    }
    for (name, pixels) in BOUNDARY_PIXELS {
        if !at_key.contains_key(name) {
            let record = Record {
                bitmap: Some(Bitmap::of::<&str>(&[], None)),
                advance: Advance::Whole(pixels),
                ..Record::default()
            };
            keyed.push((name.to_owned(), name, record));
        }
    }
    // The names whose glyph-file records the compile leaves out: each key less the `.prop` it ends in.
    let supplied: HashSet<String> = keyed
        .iter()
        .map(|(key, ..)| key.strip_suffix(PROPORTIONAL).unwrap_or(key).to_owned())
        .collect();
    // The records under their keys as the compile merges them: the glyph files' that it keeps, then the rune records, one keyed as a glyph-file record standing in that record's place.
    let mut merged: Vec<Merged> = Vec::new();
    let pixel = match sources {
        Some(sources) => {
            let mut taken: HashMap<String, &str> = HashMap::new();
            for (key, held) in sources.glyphs.iter() {
                if let Entry::Other(kind) = &held.entry {
                    let article = if kind.starts_with(['a', 'e', 'i', 'o', 'u']) {
                        "an"
                    } else {
                        "a"
                    };
                    return Err(format!(
                        "{}: glyph {key} is {article} {kind}, where a glyph record is a mapping",
                        sources.file_of(key, root)
                    ));
                }
                let Some(name) = proportional_name(key) else {
                    continue;
                };
                if let Some(first) = taken.get(&name) {
                    return Err(format!(
                        "{}: glyph {first} and {}: glyph {key} both name {name} in the proportional fonts, of which the compile keeps only the later; rename one",
                        sources.file_of(first, root),
                        sources.file_of(key, root)
                    ));
                }
                taken.insert(name, key);
            }
            for (key, held) in sources.glyphs.iter() {
                let proportional = proportional_name(key);
                if proportional.is_none() && taken.contains_key(key) {
                    continue;
                }
                if supplied.contains(proportional.as_deref().unwrap_or(key)) {
                    continue;
                }
                merged.push(Merged {
                    key,
                    stated: key,
                    minted: false,
                    record: match &held.entry {
                        Entry::Record(record) => Some(record),
                        _ => None,
                    },
                });
            }
            sources.pixel_size
        }
        None => RUNES_ALONE_PIXEL_SIZE,
    };
    let pixel = i128::from(pixel);
    let places: HashMap<&str, usize> = merged
        .iter()
        .enumerate()
        .map(|(at, held)| (held.key, at))
        .collect();
    for (key, stated, record) in &keyed {
        let rune = Merged {
            key,
            stated,
            minted: true,
            record: Some(record),
        };
        match places.get(key.as_str()) {
            Some(&at) => merged[at] = rune,
            None => merged.push(rune),
        }
    }
    let renamed: HashMap<String, String> = merged
        .iter()
        .filter_map(|held| Some((held.key.to_owned(), proportional_name(held.key)?)))
        .collect();
    let taken: HashSet<&str> = renamed.values().map(String::as_str).collect();
    let mut records = Records::default();
    // The merged record each glyph is made of.
    let mut origins: HashMap<&str, &Merged> = HashMap::new();
    for held in &merged {
        let name = match renamed.get(held.key) {
            Some(name) => name.as_str(),
            None if taken.contains(held.key) => continue,
            None => held.key,
        };
        if let Some(record) = held.record {
            records.insert(name, record);
            origins.insert(name, held);
        }
    }
    // A glyph's record as a refusal names it: its file, or the glyph chain for a rune record, and its key.
    let placed = |name: &str| -> String {
        match (origins.get(name), sources) {
            (Some(origin), Some(sources)) if !origin.minted => format!(
                "{}: glyph {}",
                sources.file_of(origin.stated, root),
                origin.stated
            ),
            (Some(origin), _) => format!("the glyph chain: glyph {}", origin.stated),
            (None, _) => format!("the glyph chain: glyph {name}"),
        }
    };
    for (name, record) in &records.order {
        if let Advance::Other(value) = &record.advance {
            return Err(format!(
                "{}'s advance_width is {value}, where an advance is a whole number of pixels",
                placed(name)
            ));
        }
    }
    let adjustments = adjustments(&records);
    let mut advances: Vec<(String, i128)> = vec![(".notdef".to_owned(), DEFAULT_PIXELS * pixel)];
    let mut cmap: BTreeMap<i64, String> = BTreeMap::from([(0x20, "space".to_owned())]);
    for (name, record) in &records.order {
        let code = match rune_codepoints.get(name) {
            Some(code) => *code,
            None => code_point(name, names).map(i64::from),
        };
        if let (Some(code), None) = (code, proportional_name(name))
            && let Some(other) = cmap.insert(code, name.clone())
            && other != *name
        {
            return Err(format!(
                "{} and {} both stand for U+{code:04X}, and the cmap maps a code point to one glyph",
                placed(&other),
                placed(name)
            ));
        }
        if name == ".notdef" {
            continue;
        }
        let given = match record.advance {
            Advance::Whole(pixels) => Some(i128::from(pixels)),
            _ => None,
        };
        if name == "space" {
            if let Some(pixels) = given {
                advances.push((name.clone(), pixels * pixel));
            }
            continue;
        }
        let (mut height, mut drawn) = (rows(record) as i128, width(record));
        if record.base.is_some() && height == 0 {
            match composed(record, &records, &renamed, &adjustments) {
                Some(canvas) => (height, drawn) = canvas,
                None => continue,
            }
        }
        let pixels = match (height, given) {
            (0, None) => DEFAULT_PIXELS,
            (_, Some(pixels)) => pixels,
            (_, None) => {
                let stem = name.split('.').next().unwrap_or("");
                let tightened = stem.starts_with("qs") || stem.starts_with("uniE6");
                drawn as i128 + 2 - i128::from(tightened)
            }
        };
        advances.push((name.clone(), pixels * pixel));
    }
    let computed = Computed {
        advances,
        cmap,
        glyph_classes: glyph_classes(&records),
    };
    let rest = rest(&Laid {
        records: &records,
        renamed: &renamed,
        pixel,
        computed: &computed,
    });
    Ok((computed, rest))
}

#[cfg(test)]
mod tests {
    use super::super::sources::{read_sources, written};
    use super::*;

    const METADATA: &str = "metadata:\n  pixel_size: 50\n";

    fn names() -> GlyphNames {
        [
            ("periodcentered", 0xB7),
            ("qsPea", 0xE650),
            ("space", 0x20),
            ("d.alt", 0xF020),
            ("g.alt", 0xF021),
        ]
        .into_iter()
        .map(|(name, code)| (name.to_owned(), code))
        .collect()
    }

    fn minted(name: &str, rows: &[&str], advance: Option<i64>) -> Minted {
        Minted {
            name: name.to_owned(),
            bitmap: Bitmap::of(rows, None),
            y_offset: 0,
            advance: advance.map_or(Advance::Absent, Advance::Whole),
        }
    }

    /// The intent over one glyph file of `glyphs`, the body of its `glyphs` mapping, with `runes` and their code points, written under a scratch directory of this module's tests (`senior-<name>`), which run beside the tests of [`super::super::sources`].
    fn intent(
        name: &str,
        glyphs: &str,
        runes: &[Minted],
        codepoints: &[(&str, Option<i64>)],
    ) -> Result<Computed, String> {
        let (root, paths) = written(
            &format!("senior-{name}"),
            &[("store.yaml", &format!("{METADATA}glyphs:\n{glyphs}"))],
        );
        let sources = read_sources(&paths)?;
        let codepoints = codepoints
            .iter()
            .map(|(name, code)| ((*name).to_owned(), *code))
            .collect();
        senior(runes, Some(&sources), &names(), &codepoints, &root)
    }

    fn advances(computed: &Computed) -> Vec<(&str, i128)> {
        computed
            .advances
            .iter()
            .map(|(name, advance)| (name.as_str(), *advance))
            .collect()
    }

    /// A `.prop` key names the glyph its key less `.prop`, in place of the plain record of that name; a `.prop.` key drops its first `.prop`; a rune record takes its name from a glyph-file record of either key; and a null proportional record takes its name and leaves no glyph.
    #[test]
    fn a_proportional_record_takes_its_plain_name() {
        let computed = intent(
            "proportional",
            "  b: {bitmap: ['#']}\n  b.prop: {bitmap: ['###']}\n  d: {bitmap: ['##']}\n  f.prop.alt: {bitmap: ['####']}\n  f: {bitmap: ['#']}\n  f.alt: {bitmap: ['#']}\n  g: {bitmap: ['#']}\n  g.prop:\n  periodcentered.prop: {bitmap: ['####']}\n  qsPea: {bitmap: ['#']}\n",
            &[
                minted("periodcentered", &["##"], None),
                minted("qsPea", &["#####"], None),
            ],
            &[("qsPea", Some(0xE650))],
        )
        .unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("b", 250),
                ("d", 200),
                ("f.alt", 300),
                ("f", 150),
                ("periodcentered", 200),
                ("qsPea", 300),
                ("space", 350),
                ("uni200C", 0),
            ]
        );
        assert_eq!(proportional_name("a.prop").as_deref(), Some("a"));
        assert_eq!(proportional_name("a.prop.sc").as_deref(), Some("a.sc"));
        assert_eq!(proportional_name("a.prop.prop").as_deref(), Some("a.prop"));
        assert_eq!(
            proportional_name("a.prop.x.prop.y").as_deref(),
            Some("a.x.prop.y")
        );
        assert_eq!(proportional_name("a.sc"), None);
        assert_eq!(proportional_name("prop"), None);
    }

    /// A composite's part is the glyph its name with `.prop` after it names when there is one, which a `x.prop.prop` key makes, and the glyph of its name otherwise.
    #[test]
    fn a_composite_s_part_is_the_glyph_named_with_prop_after_it() {
        let computed = intent(
            "parts",
            "  a.prop.prop: {bitmap: ['#####'], top_mark_y: 1}\n  a.prop: {bitmap: ['#'], top_mark_y: 1}\n  acute: {bitmap: ['#']}\n  acute.prop.prop: {bitmap: ['#######']}\n  aacute: {base: a, top: acute}\n  o: {bitmap: ['###'], top_mark_y: 1}\n  oacute: {base: o}\n",
            &[],
            &[],
        )
        .unwrap();
        let advance = |name: &str| {
            computed
                .advances
                .iter()
                .find(|(held, _)| held == name)
                .map(|(_, advance)| *advance)
        };
        assert_eq!(advance("a"), Some(150));
        assert_eq!(advance("a.prop"), Some(350));
        assert_eq!(advance("aacute"), Some(450));
        assert_eq!(advance("oacute"), Some(250));
    }

    /// A rune record takes its name from a glyph-file record of it and comes after every glyph-file record, as the compile lays the glyph data out.
    #[test]
    fn a_rune_record_takes_its_name_and_comes_after_the_glyph_files() {
        let computed = intent(
            "rune-takes-name",
            "  periodcentered: {bitmap: ['####']}\n  uni00B8: {bitmap: ['#']}\n",
            &[minted("periodcentered", &["##"], None)],
            &[],
        )
        .unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("uni00B8", 150),
                ("periodcentered", 200),
                ("space", 350),
                ("uni200C", 0),
            ]
        );
        assert_eq!(computed.cmap[&0xB7], "periodcentered");
    }

    /// Two glyphs at one code point are refused, each named by its file and key or by the glyph chain, whichever of them the glyph-name map, a `uni` name, a rune's file or the seed of U+0020 puts there; a rune record in a glyph-file record's place is the one glyph.
    #[test]
    fn two_glyphs_at_one_code_point_are_refused() {
        let pea = [minted("qsPea", &["#"], None)];
        let refused = |name: &str, glyphs: &str, codepoints: &[(&str, Option<i64>)]| {
            intent(name, glyphs, &pea, codepoints).unwrap_err()
        };
        assert_eq!(
            refused(
                "twice-by-rule",
                "  e.prop: {bitmap: ['#']}\n  uni0065.prop: {bitmap: ['#']}\n",
                &[]
            ),
            "store.yaml: glyph e.prop and store.yaml: glyph uni0065.prop both stand for U+0065, and the cmap maps a code point to one glyph"
        );
        assert_eq!(
            refused(
                "twice-by-the-rune-file",
                "  d.alt: {bitmap: ['#']}\n",
                &[("qsPea", Some(0xF020))]
            ),
            "store.yaml: glyph d.alt and the glyph chain: glyph qsPea both stand for U+F020, and the cmap maps a code point to one glyph"
        );
        assert_eq!(
            refused("twice-at-space", "  uni0020: {bitmap: ['#']}\n", &[]),
            "the glyph chain: glyph space and store.yaml: glyph uni0020 both stand for U+0020, and the cmap maps a code point to one glyph"
        );
        let replaced = intent(
            "one-in-its-place",
            "  qsPea: {bitmap: ['##']}\n",
            &pea,
            &[("qsPea", Some(0xE650))],
        )
        .unwrap();
        assert_eq!(replaced.cmap[&0xE650], "qsPea");
    }

    /// A rune record is filed under the key the compile files it by and takes that key's proportional name, as a glyph-file record does: a record the request names `a.prop` makes the glyph `a`, and one named `c.prop` or `e.prop` makes `c` or `e` in place of the rune record of the plain name, whichever comes first; `b.prop` makes `b` in place of the glyph-file record `b`; `d.prop.alt` makes `d.alt` in place of the glyph-file record `d.alt.prop`, where that record stood, before the glyph-file record `g.alt`, and a composite still names its base by that record's key, and leaves out the glyph-file record whose glyph its key names, `d.prop.alt`; and `space.prop` makes `space`, so no boundary `space` is added. The refusal of a rune record's advance names the record as the request does.
    #[test]
    fn a_rune_record_takes_its_key_s_proportional_name() {
        let alone = senior(
            &[minted("a.prop", &["#"], None)],
            None,
            &names(),
            &HashMap::new(),
            "/checkout",
        )
        .unwrap();
        assert_eq!(
            advances(&alone),
            [(".notdef", 350), ("a", 150), ("space", 350), ("uni200C", 0)]
        );
        assert_eq!(alone.cmap[&0x61], "a");
        let computed = intent(
            "rune-proportional",
            "  b: {bitmap: ['#']}\n  d.alt.prop: {bitmap: ['#']}\n  d.prop.alt.prop: {bitmap: ['#']}\n  uni00F0: {base: d.alt.prop}\n  g: {bitmap: ['##']}\n  g.alt: {bitmap: ['##']}\n",
            &[
                minted("a.prop", &["###"], None),
                minted("b.prop", &["##"], None),
                minted("c", &["#"], None),
                minted("c.prop", &["####"], None),
                minted("e.prop", &["##"], None),
                minted("e", &["#"], None),
                minted("d.prop.alt", &["#####"], None),
                minted("space.prop", &[], Some(5)),
            ],
            &[],
        )
        .unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("d.alt", 350),
                ("uni00F0", 350),
                ("g", 200),
                ("g.alt", 200),
                ("a", 250),
                ("b", 200),
                ("c", 300),
                ("e", 200),
                ("space", 250),
                ("uni200C", 0),
            ]
        );
        let cmap: Vec<(i64, &str)> = computed
            .cmap
            .iter()
            .map(|(code, name)| (*code, name.as_str()))
            .collect();
        assert_eq!(
            cmap,
            [
                (0x20, "space"),
                (0x61, "a"),
                (0x62, "b"),
                (0x63, "c"),
                (0x65, "e"),
                (0x67, "g"),
                (0xF0, "uni00F0"),
                (0x200C, "uni200C"),
                (0xF020, "d.alt"),
                (0xF021, "g.alt"),
            ]
        );
        let rune = Minted {
            name: "a.prop".to_owned(),
            bitmap: Bitmap::of(&["#"], None),
            y_offset: 0,
            advance: Advance::Other("6.0".to_owned()),
        };
        assert_eq!(
            senior(&[rune], None, &names(), &HashMap::new(), "/checkout").unwrap_err(),
            "the glyph chain: glyph a.prop's advance_width is 6.0, where an advance is a whole number of pixels"
        );
    }

    /// The advances of drawn, tightened, composite, empty and rune records: a Quikscript glyph with no advance of its own is its drawing's width plus two pixels less one, a `uniE6` glyph among them; any other is its drawing's width plus two, or its own advance; a composite is its composed canvas, its parts their `.prop` records when there are ones; and a record that draws nothing and gives no advance is 7 pixels.
    #[test]
    fn advances_follow_the_records_the_tightening_and_the_composites() {
        let computed = intent(
            "advances",
            "  a.prop: {bitmap: ['###'], top_mark_y: 1}\n  a: {bitmap: ['#####']}\n  acute: {bitmap: ['#'], is_mark: true, advance_width: 0}\n  aacute.prop: {base: a, top: acute}\n  abase: {base: space}\n  anull: {base: aacute}\n  uniE6F0: {bitmap: ['####']}\n  blank: {advance_width: 3}\n  nothing: {}\n  periodcentered.prop: {bitmap: ['####']}\n",
            &[
                minted("qsPea", &["#####"], None),
                minted("qsPea.half", &["##"], None),
                minted("periodcentered", &["#"], None),
            ],
            &[("qsPea", Some(0xE650))],
        )
        .unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("a", 250),
                ("acute", 0),
                ("aacute", 250),
                ("abase", 350),
                ("anull", 350),
                ("uniE6F0", 250),
                ("blank", 150),
                ("nothing", 350),
                ("qsPea", 300),
                ("qsPea.half", 150),
                ("periodcentered", 150),
                ("space", 350),
                ("uni200C", 0),
            ]
        );
    }

    /// `uniXXXX` stands for U+XXXX and `uXXXXX` for U+XXXXX past the BMP alone; a one-character name is its character; any other name is the glyph-name map's; and a rune's bare glyph maps where its rune file says, or nowhere.
    #[test]
    fn uni_and_u_names_stand_for_their_code_points() {
        let names = names();
        assert_eq!(code_point("A", &names), Some(0x41));
        assert_eq!(code_point("·", &names), Some(0xB7));
        assert_eq!(code_point("uni00E9", &names), Some(0xE9));
        assert_eq!(code_point("uni00e9", &names), Some(0xE9));
        assert_eq!(code_point("uni00G9", &names), None);
        assert_eq!(code_point("uni+0E9", &names), None);
        assert_eq!(code_point("uni00E", &names), None);
        assert_eq!(code_point("uni00E9.alt", &names), None);
        assert_eq!(code_point("u10450", &names), Some(0x10450));
        assert_eq!(code_point("u0041F", &names), None);
        assert_eq!(code_point("u00041", &names), None);
        assert_eq!(code_point("uvwxyz", &names), None);
        assert_eq!(code_point("space", &names), Some(0x20));
        assert_eq!(code_point("qsPea.half", &names), None);
        let mapped: GlyphNames = [("ugrave", 0xF9), ("uni00E90", 0xF001), ("u104500", 0xF002)]
            .into_iter()
            .map(|(name, code)| (name.to_owned(), code))
            .collect();
        assert_eq!(code_point("ugrave", &mapped), Some(0xF9));
        // Only seven characters make a `uni` name and six a `u` name: a longer one is the map's.
        assert_eq!(code_point("uni00E90", &mapped), Some(0xF001));
        assert_eq!(code_point("uni00E90", &names), None);
        assert_eq!(code_point("u104500", &mapped), Some(0xF002));
        assert_eq!(code_point("u104500", &names), None);
        let computed = intent(
            "code-points",
            "  A: {bitmap: ['#']}\n  uni00C0: {bitmap: ['#']}\n  u10450: {bitmap: ['#']}\n  u0041: {bitmap: ['#']}\n  uni00c1: {bitmap: ['#']}\n",
            &[
                minted("qsPea", &["#"], None),
                minted("qsPea_qsTea", &["#"], None),
                minted("periodcentered", &["#"], None),
            ],
            &[("qsPea", Some(0xE651)), ("qsPea_qsTea", None)],
        )
        .unwrap();
        let cmap: Vec<(i64, &str)> = computed
            .cmap
            .iter()
            .map(|(code, name)| (*code, name.as_str()))
            .collect();
        assert_eq!(
            cmap,
            [
                (0x20, "space"),
                (0x41, "A"),
                (0xB7, "periodcentered"),
                (0xC0, "uni00C0"),
                (0xC1, "uni00c1"),
                (0x200C, "uni200C"),
                (0xE651, "qsPea"),
                (0x10450, "u10450"),
            ]
        );
    }

    /// A composite's accent sits on its base's anchor moved by the `base_y_adjust` of the mark whose bitmap the accent's aliases, for that base alone, and a mark whose bitmap is written apart moves nothing.
    #[test]
    fn a_composite_s_accent_moves_by_its_mark_s_base_y_adjust() {
        let glyphs = "  o: {bitmap: ['###', '# #', '###'], top_mark_y: 3, bottom_mark_y: 0}\n  u: {bitmap: ['# #', '# #', '###'], top_mark_y: 3, bottom_mark_y: 0}\n  acute: {bitmap: &ACUTE [' #', '# ']}\n  uni0301: {bitmap: *ACUTE, is_mark: true, advance_width: 0, y_offset: 4, base_y_adjust: {o: -6}}\n  grave: {bitmap: ['# ', ' #']}\n  uni0300: {bitmap: ['# ', ' #'], is_mark: true, advance_width: 0, y_offset: 4, base_y_adjust: {o: -6}}\n  oacute: {base: o, top: acute}\n  uacute: {base: u, top: acute}\n  ograve: {base: o, top: grave}\n  wide: {bitmap: &WIDE ['#####']}\n  uni0302: {bitmap: *WIDE, is_mark: true, base_y_adjust: {o: -3}}\n  owide: {base: o, top: wide}\n  tilde: {bitmap: &TILDE ['##']}\n  swung: {bitmap: *TILDE, base_y_adjust: {o: -6}}\n  otilde: {base: o, top: tilde}\n  cedilla: {bitmap: ['#', '#']}\n  obelow: {base: o, bottom: cedilla}\n  okeyed: {base: o.prop, top: acute}\n";
        let (root, paths) = written(
            "senior-adjusted",
            &[("store.yaml", &format!("{METADATA}glyphs:\n{glyphs}"))],
        );
        let sources = read_sources(&paths).unwrap();
        let mut records = Records::default();
        for (key, held) in sources.glyphs.iter() {
            if let Entry::Record(record) = &held.entry {
                records.insert(key, record);
            }
        }
        let adjustments = adjustments(&records);
        let canvas = |name: &str| {
            composed(
                records.get(name).unwrap(),
                &records,
                &HashMap::new(),
                &adjustments,
            )
        };
        // The acute sits 6 pixels lower on o, inside the base's own rows, and at the anchor on u and for the grave, whose mark's bitmap is its own.
        assert_eq!(canvas("oacute"), Some((6, 3)));
        assert_eq!(canvas("uacute"), Some((5, 3)));
        assert_eq!(canvas("ograve"), Some((5, 3)));
        assert_eq!(canvas("owide"), Some((3, 5)));
        // A record that is no mark moves no accent, though an accent's bitmap aliases its own.
        assert_eq!(canvas("otilde"), Some((4, 3)));
        // A bottom accent hangs below its anchor.
        assert_eq!(canvas("obelow"), Some((5, 3)));
        // A base named by its proportional key is adjusted under the name it takes.
        let renamed: HashMap<String, String> = [("o.prop".to_owned(), "o".to_owned())]
            .into_iter()
            .collect();
        assert_eq!(
            composed(
                records.get("okeyed").unwrap(),
                &records,
                &renamed,
                &adjustments
            ),
            Some((6, 3))
        );
        let computed = senior(&[], Some(&sources), &names(), &HashMap::new(), &root).unwrap();
        let advance = |name: &str| {
            computed
                .advances
                .iter()
                .find(|(held, _)| held == name)
                .map(|(_, advance)| *advance)
        };
        assert_eq!(advance("oacute"), Some(250));
        assert_eq!(advance("owide"), Some(350));
    }

    /// A record with a `base` and a drawing of its own draws its own bitmap, and one whose bitmap has no row is the composite.
    #[test]
    fn a_record_with_a_base_and_a_drawing_draws_its_own() {
        let computed = intent(
            "base-and-drawing",
            "  o: {bitmap: ['###'], top_mark_y: 3}\n  acute: {bitmap: ['#####', '#####']}\n  odrawn: {base: o, top: acute, bitmap: ['#']}\n  oempty: {base: o, top: acute, bitmap: []}\n  oplain: {base: o, top: acute}\n",
            &[],
            &[],
        )
        .unwrap();
        let advance = |name: &str| {
            computed
                .advances
                .iter()
                .find(|(held, _)| held == name)
                .map(|(_, advance)| *advance)
        };
        assert_eq!(advance("odrawn"), Some(150));
        assert_eq!(advance("oempty"), Some(350));
        assert_eq!(advance("oplain"), Some(350));
    }

    /// A glyph whose own name is still proportional, as a `x.prop.prop` key's is, is a glyph of the font and is mapped at no code point, whatever the glyph-name map gives its name, as the compile maps none.
    #[test]
    fn a_glyph_whose_name_is_still_proportional_is_mapped_nowhere() {
        let (root, paths) = written(
            "senior-still-proportional",
            &[(
                "store.yaml",
                &format!(
                    "{METADATA}glyphs:\n  w.prop.prop: {{bitmap: ['###']}}\n  w.prop: {{bitmap: ['#']}}\n  x.prop.sc: {{bitmap: ['#']}}\n"
                ),
            )],
        );
        let sources = read_sources(&paths).unwrap();
        let names: GlyphNames = [("w.prop", 0xF010), ("x.sc", 0xF011)]
            .into_iter()
            .map(|(name, code)| (name.to_owned(), code))
            .collect();
        let computed = senior(&[], Some(&sources), &names, &HashMap::new(), &root).unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("w.prop", 250),
                ("w", 150),
                ("x.sc", 150),
                ("space", 350),
                ("uni200C", 0),
            ]
        );
        let cmap: Vec<(i64, &str)> = computed
            .cmap
            .iter()
            .map(|(code, name)| (*code, name.as_str()))
            .collect();
        assert_eq!(
            cmap,
            [
                (0x20, "space"),
                (0x77, "w"),
                (0x200C, "uni200C"),
                (0xF011, "x.sc")
            ]
        );
    }

    /// The GDEF glyph classes: each mark is class 3; a glyph that is no mark, draws or gives an advance, and carries the anchor of a side some mark sits on is class 1, the bottom side's first; a mark at a `y_offset` of 0 or none sits on top and one below 0 below; and nothing is classed with no mark or no anchored glyph.
    #[test]
    fn gdef_classes_marks_and_the_bases_of_a_side_some_mark_sits_on() {
        let classes = |name: &str, glyphs: &str| -> Vec<(String, u8)> {
            intent(name, glyphs, &[], &[]).unwrap().glyph_classes
        };
        let class = |name: &str, class: u8| (name.to_owned(), class);
        let bases = "  a: {bitmap: ['#'], top_mark_y: 6}\n  c: {bitmap: ['#'], bottom_mark_y: 0}\n  e: {advance_width: 3, top_mark_y: 2, bottom_mark_y: 0}\n  f: {top_mark_y: 2}\n  g: {bitmap: [], bottom_mark_y: 0}\n  h: {bitmap: ['#']}\n  i: {base: a, top: acute, top_mark_y: 8}\n  j: {bitmap: ['#'], top_mark_y: 6, is_mark: false}\n";
        let top = "  acute: {bitmap: ['#'], is_mark: true, y_offset: 7}\n";
        let level = "  ring: {bitmap: ['#'], is_mark: true, y_offset: 0}\n";
        let unplaced = "  dot: {bitmap: ['#'], is_mark: true}\n";
        let below = "  cedilla: {bitmap: ['#'], is_mark: true, y_offset: -1}\n";
        assert_eq!(
            classes("gdef-top", &format!("{bases}{top}")),
            [
                class("a", 1),
                class("e", 1),
                class("j", 1),
                class("acute", 3)
            ]
        );
        for (name, mark, held) in [
            ("gdef-level", level, "ring"),
            ("gdef-unplaced", unplaced, "dot"),
        ] {
            assert_eq!(
                classes(name, &format!("{bases}{mark}")),
                [class("a", 1), class("e", 1), class("j", 1), class(held, 3)],
                "{name}"
            );
        }
        assert_eq!(
            classes("gdef-below", &format!("{bases}{below}")),
            [class("c", 1), class("e", 1), class("cedilla", 3)]
        );
        assert_eq!(
            classes("gdef-both", &format!("{top}{bases}{below}")),
            [
                class("c", 1),
                class("e", 1),
                class("a", 1),
                class("j", 1),
                class("acute", 3),
                class("cedilla", 3)
            ]
        );
        assert!(classes("gdef-no-mark", bases).is_empty());
        assert!(
            classes(
                "gdef-no-base",
                &format!("  h: {{bitmap: ['#']}}\n{top}{below}")
            )
            .is_empty()
        );
        // A mark below alone classes no glyph anchored on top alone, and still classes itself.
        assert_eq!(
            classes(
                "gdef-other-side",
                &format!("  a: {{bitmap: ['#'], top_mark_y: 6}}\n{below}")
            ),
            [class("cedilla", 3)]
        );
    }

    /// Each refusal the module docs list, with its message.
    #[test]
    fn what_the_intent_cannot_state_is_refused_naming_the_glyph_and_its_file() {
        for (name, record, phrase) in [
            (
                "refused-float",
                "  b: {bitmap: ['#'], advance_width: 6.0}\n",
                "store.yaml: glyph b's advance_width is 6.0, where an advance is a whole number of pixels",
            ),
            (
                "refused-half",
                "  b: {advance_width: 2.5}\n",
                "store.yaml: glyph b's advance_width is 2.5, where an advance is a whole number of pixels",
            ),
            (
                "refused-proportional",
                "  b.prop: {bitmap: ['#'], advance_width: 6.0}\n",
                "store.yaml: glyph b.prop's advance_width is 6.0, where an advance is a whole number of pixels",
            ),
            (
                "refused-list",
                "  b: [bitmap, '#']\n",
                "store.yaml: glyph b is a list, where a glyph record is a mapping",
            ),
            (
                "refused-int",
                "  b: 7\n",
                "store.yaml: glyph b is an int, where a glyph record is a mapping",
            ),
            (
                "refused-str",
                "  b: text\n",
                "store.yaml: glyph b is a str, where a glyph record is a mapping",
            ),
            (
                "refused-twice",
                "  b.alt.prop: {bitmap: ['#']}\n  b.prop.alt: {bitmap: ['##']}\n",
                "store.yaml: glyph b.alt.prop and store.yaml: glyph b.prop.alt both name b.alt in the proportional fonts, of which the compile keeps only the later; rename one",
            ),
        ] {
            let glyphs = format!("  a: {{bitmap: ['#']}}\n{record}");
            assert_eq!(intent(name, &glyphs, &[], &[]).unwrap_err(), phrase);
        }
        let rune = Minted {
            name: "qsPea".to_owned(),
            bitmap: Bitmap::of(&["#"], None),
            y_offset: 0,
            advance: Advance::Other("6.0".to_owned()),
        };
        assert_eq!(
            intent(
                "refused-rune",
                "  a: {bitmap: ['#']}\n",
                std::slice::from_ref(&rune),
                &[]
            )
            .unwrap_err(),
            "the glyph chain: glyph qsPea's advance_width is 6.0, where an advance is a whole number of pixels"
        );
        assert_eq!(
            senior(&[rune], None, &names(), &HashMap::new(), "/checkout").unwrap_err(),
            "the glyph chain: glyph qsPea's advance_width is 6.0, where an advance is a whole number of pixels"
        );
    }

    /// A font of runes alone holds the rune records at 50 units a pixel, maps by the glyph-name map, and classes nothing.
    #[test]
    fn a_font_of_runes_alone_classes_nothing() {
        let computed = senior(
            &[minted("periodcentered", &["#"], None)],
            None,
            &names(),
            &HashMap::new(),
            "/checkout",
        )
        .unwrap();
        assert_eq!(
            advances(&computed),
            [
                (".notdef", 350),
                ("periodcentered", 150),
                ("space", 350),
                ("uni200C", 0)
            ]
        );
        assert_eq!(computed.cmap[&0xB7], "periodcentered");
        assert!(computed.glyph_classes.is_empty());
        // A `space` record that gives no advance gets none here, drawn or not: the compile refuses it.
        let drawn = senior(
            &[minted("space", &["#"], None)],
            None,
            &names(),
            &HashMap::new(),
            "/checkout",
        )
        .unwrap();
        assert_eq!(advances(&drawn), [(".notdef", 350), ("uni200C", 0)]);
        assert_eq!(drawn.cmap[&0x20], "space");
    }

    /// An advance past 64 bits is written as a float, which the intent's reader refuses as it refuses a given intent's.
    #[test]
    fn an_advance_past_the_intent_s_range_reaches_its_reader() {
        let computed = Computed {
            advances: vec![
                ("a".to_owned(), 350),
                ("b".to_owned(), 70_000),
                ("c".to_owned(), i128::from(i64::MAX) * 50),
            ],
            cmap: BTreeMap::from([(0x61, "a".to_owned())]),
            glyph_classes: vec![("a".to_owned(), GDEF_BASE)],
        };
        let document = computed.document();
        assert_eq!(document["advances"]["a"], 350);
        assert_eq!(document["cmap"], serde_json::json!([[0x61, "a"]]));
        assert_eq!(document["glyph_classes"]["a"], 1);
        assert!(document["advances"]["c"].is_f64());
        let keys: Vec<&String> = document["advances"].as_object().unwrap().keys().collect();
        assert_eq!(keys, ["a", "b", "c"]);
    }
}
