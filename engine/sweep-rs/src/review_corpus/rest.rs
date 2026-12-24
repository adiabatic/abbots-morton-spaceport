//! What differs between a review corpus's two fonts beside the changed table rows, the redrawn glyphs and the kern table: the units that show it ([`code_units`], [`set_units`], [`pair_units`]), and one line for each difference no unit shows ([`Rest::lines`]), which the manifest lists under `font_changes.unshown` and the corpus build and the accept print. So two fonts that differ in anything but their stamps give a unit or a line. This module is their specification.
//!
//! **Code points** ([`code_units`]). A unit for each code point the two fonts' best character maps ([`Fonts::characters`]) give another glyph, or that only one maps, over the code point alone, and one for each variation sequence (a format 14 subtable's, a default one naming no glyph) they give differently, over the base and its selector, each under every configuration. One that appeared or went is a human unit whatever it draws ([`Unit::unattributed`]).
//!
//! **Sets** ([`set_units`]). A set a reader turns on that settles nothing (every GSUB feature but the ones HarfBuzz applies unasked, [`UNASKED`], and the settled configurations' own), such as a cosmetic one, reaches no table row. Every code point is shaped alone and after a ZWNJ under each, and a text is a unit under the set when its two runs' names and pictures differ and the set does something to it in either font; one that differs only as it does with the set off is what another unit shows.
//!
//! **Pairs** ([`pair_units`]). Where a lookup every run is shaped with differs, outside `calt`, the cursive attachment and the kern table's contextual kerning, such as the Latin kerning, the marks' attachment and the composition of a letter and a mark, every ordered pair of the code points both fonts map that are no Quikscript letter is shaped with kerning on. A pair whose glyphs' offsets or advances, less the glyphs' own, differ is a moved pair, and one whose glyphs' names differ where either font does more than map them is a recomposed pair. The pairs moved from one placement to another share units, as the recomposed ones do, each unit of at most [`PAIRS_A_UNIT`] pairs with a space between and at most [`UNITS_A_DIFFERENCE`] of them: first the pairs that bring a leading or a following character no pair before them has, those of two letters or digits before the rest. Each unit's sentence counts every pair of the difference and says what each recomposed pair it shows became, its explain panel lists them all, and its id holds that list, with the glyphs each recomposed pair is in both fonts, so a pair added to them, or one composed into another glyph, is judged. They are human units.
//!
//! **Contexts** ([`context_units`]). A `calt` rule that changes a glyph that is no letter's, such as the one that lowers the namer dot, is in no table row either. Where such a rule differs, every text of three characters around each character it changes or keeps is shaped, and the texts whose middle character gives other glyphs share units as the pairs do, whatever rows changed beside them. They are human units too.
//!
//! **What no unit shows** ([`Rest::lines`]). GSUB and GPOS are compared feature by feature with every glyph by its name and every lookup by what it holds ([`features`]), on the glyphs both fonts have, so a glyph that came or went changes no rule that lists it: that glyph is a unit of its own. A changed rule gets a line but where something shows it: a changed table row, for a rule of `calt` or a settled set on a letter; a glyph unit, for `curs`; a changed kern row, for the contextual rules of `kern`; else one unit's text, or one changed pair or context, that holds a glyph of each position of the rule. Where two rules differ in the glyphs of one position, the line names the ones that joined and left it and that nothing shows there ([`unshown_changes`]). Pair adjustments are compared as what they do to each pair of glyphs, whatever classes, subtables and lookups hold them and under whatever flag ([`pair_changes`]), and a line counts the pairs that stand side by side in no changed pair of characters, such as a letter before a `j`, and names their glyphs, the Quikscript letters' first ([`few_of_a_pair`]), and what moves them, in pixels. GDEF's classes are compared by glyph name, the name table by string, the CFF's top dictionary by operator, its bounding box as a field the compiler derives, the character map's other subtables by code point, and head, hhea, OS/2, post and maxp by field; a field the compiler derives from the glyphs ([`Field::derived`]) gets no line while a glyph or a code point changed. A table only one font has gets a line, and so does one of any other tag whose bytes differ, and a GSUB or GPOS that differs and holds a part this does not read. The stamps get none: the version string, the unique identifier, the font revision, the checksum and the two times. Tables whose bytes differ where nothing read from them does share one last line, so a difference this does not know how to read is still said.
//!
//! **What this does not say.** A settling rule changed beside a changed row, and a contextual kern rule changed beside a changed kern row, are taken as the row's own; the build's read-back holds both to the tables. What a rule does to a glyph only one font has is left to that glyph's unit, so the kerning of a new Latin letter is not named. A lookup no feature runs draws nothing and is not read. A glyph whose charstring is written another way but draws the same outline, its hints included, is in the last line only when nothing else in the CFF differs, and a table that differs in the numbers of its glyphs alone is not in it.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::rc::Rc;

use read_fonts::FontRef;

use crate::pyform::sha256_hex;
use crate::review_fragment::LETTERS;
use crate::review_ink::{Fonts, PIXEL, Run};
use crate::review_units::{Kind, Shown, Subject, Text, Unit};

/// The features HarfBuzz applies to a run of this font's script with nothing asked, whose lookups every configuration runs.
const UNASKED: [&str; 14] = [
    "abvm", "blwm", "calt", "ccmp", "clig", "curs", "dist", "kern", "liga", "locl", "mark", "mkmk",
    "rclt", "rlig",
];

/// The zero width non-joiner, after which a letter is locked out of a join.
const ZWNJ: u32 = 0x200C;

/// How many pairs one unit's text holds, which the class's `why` in `review_corpus.rs` says.
const PAIRS_A_UNIT: usize = 8;

/// How many units one difference between pairs has at most.
const UNITS_A_DIFFERENCE: usize = 3;

/// How many of a line's changes it spells out.
const NAMED: usize = 4;

fn is_letter(point: u32) -> bool {
    LETTERS.iter().any(|(code, _)| *code == point)
}

/// `count` and `noun`, which takes an `s` for any count but one.
fn counted(count: usize, noun: &str) -> String {
    format!("{count} {noun}{}", if count == 1 { "" } else { "s" })
}

/// The first [`NAMED`] of `items`, and how many more there are.
fn some_of<T: AsRef<str>>(items: &[T]) -> String {
    let named: Vec<&str> = items.iter().take(NAMED).map(AsRef::as_ref).collect();
    let more = items.len().saturating_sub(NAMED);
    if more == 0 {
        named.join("; ")
    } else {
        format!("{}; and {more} more", named.join("; "))
    }
}

// ---------------------------------------------------------------- the font's tables, read raw

/// A table's bytes, read big-endian at offsets checked against its end.
#[derive(Clone, Copy)]
struct Bytes<'a>(&'a [u8]);

impl<'a> Bytes<'a> {
    fn u8(self, at: usize) -> Result<usize, String> {
        self.0
            .get(at)
            .map(|byte| usize::from(*byte))
            .ok_or_else(|| format!("it ends before byte {at}"))
    }

    fn u16(self, at: usize) -> Result<usize, String> {
        Ok(self.u8(at)? << 8 | self.u8(at + 1)?)
    }

    fn i16(self, at: usize) -> Result<i64, String> {
        let value = self.u16(at)?;
        let value = u16::try_from(value).expect("two bytes");
        Ok(i64::from(i16::from_be_bytes(value.to_be_bytes())))
    }

    fn u32(self, at: usize) -> Result<usize, String> {
        Ok(self.u16(at)? << 16 | self.u16(at + 2)?)
    }

    fn from(self, at: usize) -> Result<Bytes<'a>, String> {
        self.0
            .get(at..)
            .map(Bytes)
            .ok_or_else(|| format!("it ends before byte {at}"))
    }

    fn slice(self, at: usize, length: usize) -> Result<&'a [u8], String> {
        at.checked_add(length)
            .and_then(|end| self.0.get(at..end))
            .ok_or_else(|| format!("it ends before byte {at} and the {length} after it"))
    }

    /// The `count` 16-bit values at `at`.
    fn u16s(self, at: usize, count: usize) -> Result<Vec<usize>, String> {
        (0..count).map(|index| self.u16(at + 2 * index)).collect()
    }
}

/// Every table of a font by its tag.
fn tables(data: &[u8]) -> Result<BTreeMap<String, Bytes<'_>>, String> {
    let font = FontRef::new(data).map_err(|error| error.to_string())?;
    let mut found = BTreeMap::new();
    for record in font.table_directory().table_records() {
        let tag = record.tag();
        let bytes = font
            .table_data(tag)
            .ok_or_else(|| format!("its {tag} table is past its end"))?;
        found.insert(tag.to_string(), Bytes(bytes.as_bytes()));
    }
    Ok(found)
}

// ---------------------------------------------------------------- GSUB and GPOS by name

/// One rule of a lookup: what it says, as a line says it and in full, what it does (empty for a rule that is only ever whole), the glyphs at each of its positions in text order, which of them is the first it changes, and whether the glyph it changes is a Quikscript letter's.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
struct Rule {
    said: String,
    title: String,
    does: String,
    glyphs: Vec<Rc<Vec<String>>>,
    changes: usize,
    letters: bool,
}

impl Rule {
    /// The glyphs at the first position the rule changes.
    fn changes(&self) -> &[String] {
        self.glyphs.get(self.changes).map_or(&[], |names| names)
    }
}

/// A subtable of pair adjustments: each covered first glyph's row, and each row's second glyphs by the value they take, with the value of a second glyph the row names nowhere, or none where the row then passes the pair on to the next subtable.
#[derive(Debug, Default, PartialEq)]
struct Pairs {
    firsts: HashMap<String, usize>,
    rows: Vec<Row>,
}

#[derive(Debug, Default, PartialEq)]
struct Row {
    seconds: Rc<HashMap<String, usize>>,
    values: Vec<String>,
    others: Option<usize>,
}

impl Row {
    fn class(&self, second: &str) -> Option<usize> {
        self.seconds.get(second).copied().or(self.others)
    }
}

/// One lookup by what it holds, less the rules on glyphs only one font has: its flag, the digest of it all, the digest of the contextual rules it does not spell out (the letters' settling, contextual kerning and any subtable this does not read), its other rules in order, and its pair adjustments.
#[derive(Clone, Debug, PartialEq)]
struct Lookup {
    flag: String,
    digest: String,
    contextual: Option<String>,
    rules: Rc<Vec<Rule>>,
    pairs: Rc<Vec<Pairs>>,
}

impl Lookup {
    /// Whether it holds nothing but rules on glyphs only one font has.
    fn is_empty(&self) -> bool {
        self.contextual.is_none() && self.rules.is_empty() && self.pairs.is_empty()
    }
}

/// One feature: its lookups in order, less the empty ones, and the label its parameters name.
#[derive(Clone, Debug, Default)]
struct Feature {
    lookups: Vec<Lookup>,
    label: String,
}

/// The glyphs of one position of a rule that both fonts have, sorted, and the text that stands for them in a digest.
#[derive(Clone, Debug)]
struct Glyphs {
    names: Rc<Vec<String>>,
    text: Rc<str>,
}

/// The positions of one contextual rule in text order: the glyphs before the ones it changes, those, and the glyphs after them. A position any other glyph fills has no names.
#[derive(Default)]
struct Context {
    before: Vec<Glyphs>,
    at: Vec<Glyphs>,
    after: Vec<Glyphs>,
}

/// What a contextual subtable holds: the rules spelled out, and what the rest say.
#[derive(Default)]
struct Said {
    rules: Vec<Rule>,
    contextual: Vec<String>,
}

/// A layout table under comparison. `both` holds the glyphs both fonts have, the only ones a rule is compared on.
struct Layout<'a> {
    table: Bytes<'a>,
    positions: bool,
    names: &'a [String],
    both: &'a HashSet<String>,
    lookups: Vec<Option<Lookup>>,
    sets: HashMap<usize, Rc<Vec<String>>>,
    classed: HashMap<usize, Rc<BTreeMap<String, usize>>>,
    kept: HashMap<(usize, usize), Glyphs>,
    unread: BTreeSet<String>,
}

/// Whether a glyph is a Quikscript letter's, by the family its name starts with.
fn is_letter_glyph(name: &str) -> bool {
    LETTERS.iter().any(|(_, known)| *known == family(name))
}

/// The name of the letter a letter's glyph is of, a ligature's the first of its letters.
fn family(name: &str) -> &str {
    name.split(['.', '_']).next().unwrap_or(name)
}

/// The first [`NAMED`] of `names`, and how many more there are, as one position of a rule.
fn few<T: AsRef<str>>(names: &[T]) -> String {
    let named: Vec<&str> = names.iter().take(NAMED).map(AsRef::as_ref).collect();
    match names.len().saturating_sub(NAMED) {
        0 if named.is_empty() => "any glyph".to_owned(),
        0 => named.join(", "),
        more => format!("{} and {more} more", named.join(", ")),
    }
}

/// The glyphs on one side of a line's pairs, the Quikscript letters' first: by name, or where they are more than [`NAMED`] by their count and their letters.
fn few_of_a_pair(names: &[&str]) -> String {
    let (letters, others): (Vec<&str>, Vec<&str>) =
        names.iter().partition(|name| is_letter_glyph(name));
    if letters.len() <= NAMED {
        return few(&[letters, others].concat());
    }
    let families: BTreeSet<&str> = letters.iter().map(|name| family(name)).collect();
    let of = if families.len() <= NAMED {
        few(&families.into_iter().collect::<Vec<_>>())
    } else {
        counted(families.len(), "Quikscript letter")
    };
    let letters = format!("{} glyphs of {of}", letters.len());
    if others.is_empty() {
        letters
    } else {
        format!("{letters}, {}", few(&others))
    }
}

fn set_text(names: &[String]) -> String {
    format!("[{}]", names.join(" "))
}

impl<'a> Layout<'a> {
    fn new(
        table: Bytes<'a>,
        positions: bool,
        names: &'a [String],
        both: &'a HashSet<String>,
        lookups: usize,
    ) -> Self {
        Self {
            table,
            positions,
            names,
            both,
            lookups: vec![None; lookups],
            sets: HashMap::new(),
            classed: HashMap::new(),
            kept: HashMap::new(),
            unread: BTreeSet::new(),
        }
    }

    /// The glyphs of `names` both fonts have, as one position of a rule.
    fn position(&self, names: impl IntoIterator<Item = String>) -> Glyphs {
        let mut names: Vec<String> = names
            .into_iter()
            .filter(|name| self.both.contains(name))
            .collect();
        names.sort_unstable();
        names.dedup();
        let text = set_text(&names);
        let text = if names.len() > NAMED {
            sha256_hex(text.as_bytes())
        } else {
            text
        };
        Glyphs {
            names: Rc::new(names),
            text: text.into(),
        }
    }

    /// The position a coverage table at `at` fills.
    fn covered(&mut self, at: usize) -> Result<Glyphs, String> {
        if let Some(found) = self.kept.get(&(at, 0)) {
            return Ok(found.clone());
        }
        let names = self.coverage(at)?;
        let found = self.position(names.iter().cloned());
        self.kept.insert((at, 0), found.clone());
        Ok(found)
    }

    /// The position a class of the class definition at `at` fills, or none for class 0, which every glyph in no other class is in.
    fn class_position(&mut self, at: usize, class: usize) -> Result<Option<Glyphs>, String> {
        if class == 0 {
            return Ok(None);
        }
        if let Some(found) = self.kept.get(&(at, class)) {
            return Ok(Some(found.clone()));
        }
        let classes = self.classes(at)?;
        let held = classes.iter().filter(|(_, held)| **held == class);
        let found = self.position(held.map(|(name, _)| name.clone()));
        self.kept.insert((at, class), found.clone());
        Ok(Some(found))
    }

    fn name(&self, gid: usize) -> Result<&'a String, String> {
        self.names
            .get(gid)
            .ok_or_else(|| format!("it names glyph {gid}, past the glyph order"))
    }

    /// The glyphs a coverage table at `at` lists, in coverage order.
    fn coverage(&mut self, at: usize) -> Result<Rc<Vec<String>>, String> {
        if let Some(found) = self.sets.get(&at) {
            return Ok(Rc::clone(found));
        }
        let table = self.table.from(at)?;
        let count = table.u16(2)?;
        let mut names = Vec::new();
        match table.u16(0)? {
            1 => {
                for gid in table.u16s(4, count)? {
                    names.push(self.name(gid)?.clone());
                }
            }
            2 => {
                for range in 0..count {
                    for gid in table.u16(4 + 6 * range)?..=table.u16(6 + 6 * range)? {
                        names.push(self.name(gid)?.clone());
                    }
                }
            }
            other => return Err(format!("a coverage is in format {other}")),
        }
        let names = Rc::new(names);
        self.sets.insert(at, Rc::clone(&names));
        Ok(names)
    }

    /// The class of each glyph a class definition at `at` puts in one; a glyph in class 0 is left out.
    fn classes(&mut self, at: usize) -> Result<Rc<BTreeMap<String, usize>>, String> {
        if let Some(found) = self.classed.get(&at) {
            return Ok(Rc::clone(found));
        }
        let found = Rc::new(classes(self.table.from(at)?, self.names)?);
        self.classed.insert(at, Rc::clone(&found));
        Ok(found)
    }

    /// A value record of `format` at `at`: its four adjustments, and whether it has device tables.
    fn value(&mut self, at: usize, format: usize) -> Result<String, String> {
        let mut said = Vec::new();
        let mut from = at;
        for (bit, what) in [(1, "x"), (2, "y"), (4, "advance"), (8, "height")] {
            if format & bit != 0 {
                let value = self.table.i16(from)?;
                if value != 0 {
                    said.push(format!("{what} {}", pixels(value)));
                }
                from += 2;
            }
        }
        for bit in [16, 32, 64, 128] {
            if format & bit != 0 {
                if self.table.u16(from)? != 0 {
                    said.push("a device table".to_owned());
                    self.unread.insert("device tables".to_owned());
                }
                from += 2;
            }
        }
        Ok(if said.is_empty() {
            "nothing".to_owned()
        } else {
            said.join(", ")
        })
    }

    /// The anchor whose offset from `base` is at `at`, or none.
    fn anchor(&mut self, base: usize, at: usize) -> Result<String, String> {
        let offset = self.table.u16(at)?;
        if offset == 0 {
            return Ok("none".to_owned());
        }
        let anchor = base + offset;
        if self.table.u16(anchor)? != 1 {
            self.unread
                .insert("anchors with a contour point or device tables".to_owned());
        }
        Ok(format!(
            "({}, {})",
            self.table.i16(anchor + 2)?,
            self.table.i16(anchor + 4)?
        ))
    }

    fn lookup(&mut self, index: usize) -> Result<Lookup, String> {
        match self.lookups.get(index) {
            Some(Some(found)) => return Ok(found.clone()),
            Some(None) => {}
            None => return Err(format!("it names lookup {index}, past its lookup list")),
        }
        let list = self.table.u16(8)?;
        let at = list + self.table.u16(list + 2 + 2 * index)?;
        let mut kind = self.table.u16(at)?;
        let flag = self.table.u16(at + 2)?;
        let count = self.table.u16(at + 4)?;
        let extension = if self.positions { 9 } else { 7 };
        let mut flags = format!("flag {flag}");
        if flag & 0x10 != 0 {
            flags = format!("{flags}, mark set {}", self.table.u16(at + 6 + 2 * count)?);
        }
        let mut said = vec![flags.clone()];
        let mut rules = Vec::new();
        let mut pairs = Vec::new();
        let mut contextual = Vec::new();
        // What a rule that applies its own lookup finds.
        self.lookups[index] = Some(Lookup {
            flag: flags.clone(),
            digest: "the lookup this rule is in".to_owned(),
            contextual: None,
            rules: Rc::default(),
            pairs: Rc::default(),
        });
        for subtable in 0..count {
            let mut from = at + self.table.u16(at + 6 + 2 * subtable)?;
            if self.table.u16(at)? == extension {
                kind = self.table.u16(from + 2)?;
                from += self.table.u32(from + 4)?;
            }
            let format = self.table.u16(from)?;
            // The subtables of the letters' settling hold a class definition or three each, which no other shares.
            self.classed.clear();
            self.kept.clear();
            let context = if self.positions {
                matches!(kind, 7 | 8)
            } else {
                matches!(kind, 5 | 6)
            };
            let mut here = Vec::new();
            if context {
                let chained = matches!((self.positions, kind), (true, 8) | (false, 6));
                let found = self.context(from, chained)?;
                here.extend(found.rules.iter().map(|rule| rule.said.clone()));
                here.extend(found.contextual.iter().cloned());
                rules.extend(found.rules);
                contextual.extend(found.contextual);
            } else if self.positions && kind == 2 && matches!(format, 1 | 2) {
                let found = self.pairs(from, format, &mut here)?;
                if !here.is_empty() {
                    pairs.push(found);
                }
                here.sort_unstable();
            } else if self.reads(kind, format) {
                let mut found = self.rules(kind, from)?;
                found.sort_unstable();
                here.extend(found.iter().map(|rule| rule.said.clone()));
                rules.extend(found);
            } else {
                self.unread
                    .insert(format!("a subtable of type {kind} in format {format}"));
            }
            // A subtable of nothing but glyphs only one font has is as good as absent.
            if !here.is_empty() {
                said.push(format!("subtable of type {kind}"));
                said.extend(here);
            }
        }
        let lookup = Lookup {
            digest: sha256_hex(said.join("\n").as_bytes()),
            contextual: (!contextual.is_empty()).then(|| {
                contextual.insert(0, flags.clone());
                sha256_hex(contextual.join("\n").as_bytes())
            }),
            flag: flags,
            rules: Rc::new(rules),
            pairs: Rc::new(pairs),
        };
        self.lookups[index] = Some(lookup.clone());
        Ok(lookup)
    }

    /// Whether [`Layout::rules`] reads a subtable of this type and format.
    fn reads(&self, kind: usize, format: usize) -> bool {
        if self.positions {
            matches!((kind, format), (1, 1 | 2) | (3 | 4 | 6, 1))
        } else {
            matches!((kind, format), (1, 1 | 2) | (2..=4, 1))
        }
    }

    /// The rules of a subtable that is not contextual and adjusts no pairs, less the ones that act on a glyph only one font has.
    fn rules(&mut self, kind: usize, at: usize) -> Result<Vec<Rule>, String> {
        let table = self.table;
        let format = table.u16(at)?;
        let unread = || format!("a subtable of type {kind} in format {format}");
        let mut found = Vec::new();
        if !self.positions {
            let covered = self.coverage(at + table.u16(at + 2)?)?;
            for (index, name) in covered.iter().enumerate() {
                if !self.both.contains(name) {
                    continue;
                }
                let single = Rc::new(vec![name.clone()]);
                match (kind, format) {
                    (1, 1) => {
                        let gid = self
                            .names
                            .iter()
                            .position(|known| known == name)
                            .expect("a named glyph");
                        let to = self.name((gid + table.u16(at + 4)?) & 0xFFFF)?;
                        found.push(plain_rule(
                            format!("{name} becomes {to}"),
                            vec![single, Rc::new(vec![to.clone()])],
                        ));
                    }
                    (1, 2) => {
                        let to = self.name(table.u16(at + 6 + 2 * index)?)?;
                        found.push(plain_rule(
                            format!("{name} becomes {to}"),
                            vec![single, Rc::new(vec![to.clone()])],
                        ));
                    }
                    (2 | 3, 1) => {
                        let set = at + table.u16(at + 6 + 2 * index)?;
                        let mut glyphs = vec![single];
                        for gid in table.u16s(set + 2, table.u16(set)?)? {
                            glyphs.push(Rc::new(vec![self.name(gid)?.clone()]));
                        }
                        let to: Vec<&str> = glyphs[1..].iter().map(|one| one[0].as_str()).collect();
                        let how = if kind == 2 {
                            "becomes"
                        } else {
                            "may become one of"
                        };
                        found.push(plain_rule(format!("{name} {how} {}", to.join(" ")), glyphs));
                    }
                    (4, 1) => {
                        let set = at + table.u16(at + 6 + 2 * index)?;
                        for ligature in table.u16s(set + 2, table.u16(set)?)? {
                            let from = set + ligature;
                            let to = self.name(table.u16(from)?)?;
                            let mut glyphs = vec![Rc::clone(&single)];
                            for gid in
                                table.u16s(from + 4, table.u16(from + 2)?.saturating_sub(1))?
                            {
                                glyphs.push(Rc::new(vec![self.name(gid)?.clone()]));
                            }
                            if !glyphs.iter().all(|one| self.both.contains(&one[0])) {
                                continue;
                            }
                            let parts: Vec<&str> =
                                glyphs.iter().map(|one| one[0].as_str()).collect();
                            let said = format!("{} become {to}", parts.join(" "));
                            glyphs.push(Rc::new(vec![to.clone()]));
                            found.push(plain_rule(said, glyphs));
                        }
                    }
                    _ => return Err(unread()),
                }
            }
            return Ok(found);
        }
        let mut one = |name: &String, said: String| {
            if self.both.contains(name) {
                found.push(plain_rule(said, vec![Rc::new(vec![name.clone()])]));
            }
        };
        match (kind, format) {
            (1, 1 | 2) => {
                let covered = self.coverage(at + table.u16(at + 2)?)?;
                let values = table.u16(at + 4)?;
                let size = 2 * values.count_ones() as usize;
                for (index, name) in covered.iter().enumerate() {
                    let from = if format == 1 {
                        at + 6
                    } else {
                        at + 8 + index * size
                    };
                    one(
                        name,
                        format!("{name} moves by {}", self.value(from, values)?),
                    );
                }
            }
            (3, 1) => {
                let covered = self.coverage(at + table.u16(at + 2)?)?;
                for (index, name) in covered.iter().enumerate() {
                    let from = at + 6 + 4 * index;
                    let (entry, exit) = (self.anchor(at, from)?, self.anchor(at, from + 2)?);
                    // A glyph listed with neither anchor joins nothing.
                    if entry != "none" || exit != "none" {
                        one(
                            name,
                            format!("{name} enters at {entry} and exits at {exit}"),
                        );
                    }
                }
            }
            (4 | 6, 1) => {
                let marks = self.coverage(at + table.u16(at + 2)?)?;
                let bases = self.coverage(at + table.u16(at + 4)?)?;
                let count = table.u16(at + 6)?;
                let (mark_array, base_array) = (at + table.u16(at + 8)?, at + table.u16(at + 10)?);
                // A mark's own anchor does nothing without a base's, so it is part of what each base's rule says.
                let mut classes: BTreeMap<(usize, String), Vec<String>> = BTreeMap::new();
                for (index, name) in marks.iter().enumerate() {
                    let from = mark_array + 2 + 4 * index;
                    let by = self.anchor(mark_array, from + 2)?;
                    let class = (table.u16(from)?, by);
                    classes.entry(class).or_default().push(name.clone());
                }
                let classes: Vec<((usize, String), Glyphs)> = classes
                    .into_iter()
                    .map(|(class, marks)| (class, self.position(marks)))
                    .filter(|(_, marks)| !marks.names.is_empty())
                    .collect();
                for (index, name) in bases.iter().enumerate() {
                    if !self.both.contains(name) {
                        continue;
                    }
                    for ((class, by), marks) in &classes {
                        let from = base_array + 2 + 2 * (index * count + class);
                        let anchor = self.anchor(base_array, from)?;
                        if anchor != "none" {
                            let does = format!("at {anchor} by {by}");
                            found.push(Rule {
                                said: format!("{name} takes {} {does}", marks.text),
                                title: format!("{name} takes {} {does}", few(&marks.names)),
                                does,
                                glyphs: vec![Rc::new(vec![name.clone()]), Rc::clone(&marks.names)],
                                changes: 0,
                                letters: is_letter_glyph(name),
                            });
                        }
                    }
                }
            }
            _ => return Err(unread()),
        }
        Ok(found)
    }

    /// A subtable of pair adjustments, and onto `said` what it says of each pair of its classes, less the glyphs only one font has.
    fn pairs(&mut self, at: usize, format: usize, said: &mut Vec<String>) -> Result<Pairs, String> {
        let table = self.table;
        let covered = self.coverage(at + table.u16(at + 2)?)?;
        let values = [table.u16(at + 4)?, table.u16(at + 6)?];
        let sizes = values.map(|value| 2 * value.count_ones() as usize);
        let size = sizes[0] + sizes[1];
        let (names, both) = (self.names, self.both);
        let mut found = Pairs::default();
        let mut value = |at: usize| -> Result<String, String> {
            let first = self.value(at, values[0])?;
            let second = self.value(at + sizes[0], values[1])?;
            Ok(if second == "nothing" {
                first
            } else {
                format!("{first} and the second {second}")
            })
        };
        if format == 1 {
            for (index, name) in covered.iter().enumerate() {
                let set = at + table.u16(at + 10 + 2 * index)?;
                let mut row = Row::default();
                let mut seconds = HashMap::new();
                for pair in 0..table.u16(set)? {
                    let from = set + 2 + pair * (2 + size);
                    let gid = table.u16(from)?;
                    let second = names
                        .get(gid)
                        .ok_or_else(|| format!("it names glyph {gid}, past the glyph order"))?;
                    let given = value(from + 2)?;
                    if both.contains(name) && both.contains(second) {
                        said.push(format!("{name} before {second} by {given}"));
                        let class = row.values.iter().position(|known| *known == given);
                        let class = class.unwrap_or_else(|| {
                            row.values.push(given);
                            row.values.len() - 1
                        });
                        seconds.entry(second.clone()).or_insert(class);
                    }
                }
                row.seconds = Rc::new(seconds);
                if both.contains(name) {
                    found.firsts.insert(name.clone(), found.rows.len());
                    found.rows.push(row);
                }
            }
            return Ok(found);
        }
        let counts = [table.u16(at + 12)?, table.u16(at + 14)?];
        for row in 0..counts[0] {
            let mut given = Vec::with_capacity(counts[1]);
            for column in 0..counts[1] {
                given.push(value(at + 16 + (row * counts[1] + column) * size)?);
            }
            found.rows.push(Row {
                seconds: Rc::default(),
                values: given,
                others: Some(0),
            });
        }
        let [firsts, seconds] = [8, 10].map(|field| table.u16(at + field));
        let (firsts, seconds) = (self.classes(at + firsts?)?, self.classes(at + seconds?)?);
        let mut leads: Vec<Vec<&str>> = vec![Vec::new(); counts[0]];
        for name in covered.iter().filter(|name| both.contains(*name)) {
            let class = firsts.get(name).copied().unwrap_or(0);
            if let Some(held) = leads.get_mut(class) {
                held.push(name);
                found.firsts.insert(name.clone(), class);
            }
        }
        let mut follows: Vec<Vec<&str>> = vec![Vec::new(); counts[1]];
        let mut held = HashMap::new();
        for (name, class) in seconds.iter() {
            if both.contains(name)
                && let Some(names) = follows.get_mut(*class)
            {
                names.push(name);
                held.insert(name.clone(), *class);
            }
        }
        let held = Rc::new(held);
        for (row, leads) in found.rows.iter_mut().zip(&mut leads) {
            row.seconds = Rc::clone(&held);
            leads.sort_unstable();
            for (column, follows) in follows.iter().enumerate() {
                if leads.is_empty()
                    || (column > 0 && follows.is_empty())
                    || row.values[column] == "nothing"
                {
                    continue;
                }
                said.push(format!(
                    "[{}] before [{}] by {}",
                    leads.join(" "),
                    follows.join(" "),
                    row.values[column]
                ));
            }
        }
        Ok(found)
    }

    /// What a contextual subtable at `at` holds, less its rules that only a glyph one font lacks can meet.
    fn context(&mut self, at: usize, chained: bool) -> Result<Said, String> {
        let table = self.table;
        let format = table.u16(at)?;
        let mut said = Said::default();
        if format == 3 {
            let mut from = at + 2;
            let mut parts: [Vec<Glyphs>; 3] = Default::default();
            let mut lookups = 0;
            if !chained {
                lookups = table.u16(from + 2)?;
            }
            for part in if chained { 0..3 } else { 1..2 } {
                let count = table.u16(from)?;
                from += if chained { 2 } else { 4 };
                for offset in table.u16s(from, count)? {
                    parts[part].push(self.covered(at + offset)?);
                }
                from += 2 * count;
            }
            if chained {
                lookups = table.u16(from)?;
                from += 2;
            }
            let [mut before, at, after] = parts;
            before.reverse();
            let context = Context { before, at, after };
            self.contextual_rule(context, from, lookups, &mut said)?;
            return Ok(said);
        }
        if !matches!(format, 1 | 2) {
            return Err(format!(
                "a contextual subtable is in format {format}, which this does not read"
            ));
        }
        let covered = self.coverage(at + table.u16(at + 2)?)?;
        let mut from = at + 4;
        // The class definitions of the glyphs before, at and after, none in format 1.
        let mut classed = [0; 3];
        if format == 2 {
            for part in if chained { 0..3 } else { 1..2 } {
                classed[part] = table.u16(from)?;
                from += 2;
            }
        }
        for (set, offset) in table
            .u16s(from + 2, table.u16(from)?)?
            .into_iter()
            .enumerate()
        {
            if offset == 0 {
                continue;
            }
            let first = if format == 1 {
                self.position(covered.get(set).cloned())
            } else {
                let mut held = Vec::new();
                let classes = match classed[1] {
                    0 => Rc::default(),
                    offset => self.classes(at + offset)?,
                };
                for name in covered.iter() {
                    if classes.get(name).copied().unwrap_or(0) == set {
                        held.push(name.clone());
                    }
                }
                self.position(held)
            };
            let set = at + offset;
            for rule in table.u16s(set + 2, table.u16(set)?)? {
                let mut from = set + rule;
                let mut parts: [Vec<Glyphs>; 3] = Default::default();
                parts[1].push(first.clone());
                let mut lookups = 0;
                for part in if chained { 0..3 } else { 1..2 } {
                    let count = table.u16(from)?.saturating_sub(usize::from(part == 1));
                    from += 2;
                    if !chained {
                        lookups = table.u16(from)?;
                        from += 2;
                    }
                    for value in table.u16s(from, count)? {
                        let filled = if format == 1 {
                            Some(self.position([self.name(value)?.clone()]))
                        } else if classed[part] == 0 {
                            None
                        } else {
                            self.class_position(at + classed[part], value)?
                        };
                        parts[part].push(filled.unwrap_or_else(|| Glyphs {
                            names: Rc::default(),
                            text: "any other".into(),
                        }));
                    }
                    from += 2 * count;
                }
                if chained {
                    lookups = table.u16(from)?;
                    from += 2;
                }
                let [mut before, at, after] = parts;
                before.reverse();
                let context = Context { before, at, after };
                self.contextual_rule(context, from, lookups, &mut said)?;
            }
        }
        Ok(said)
    }

    /// One contextual rule onto `said`, whose `count` records of what it applies are at `at`: spelled out where it substitutes a glyph that is no letter's, else as its text's digest alone.
    fn contextual_rule(
        &mut self,
        context: Context,
        at: usize,
        count: usize,
        said: &mut Said,
    ) -> Result<(), String> {
        let Context {
            before,
            at: changed,
            after,
        } = context;
        let everywhere = || before.iter().chain(&changed).chain(&after);
        if everywhere().any(|glyphs| glyphs.names.is_empty() && &*glyphs.text != "any other") {
            return Ok(());
        }
        let mut does = Vec::new();
        let mut applied_here = Vec::with_capacity(count);
        for record in 0..count {
            let position = self.table.u16(at + 4 * record)?;
            let index = self.table.u16(at + 2 + 4 * record)?;
            let applied = self.lookup(index)?;
            does.push(format!("at {position}: {}", applied.digest));
            applied_here.push((position, applied));
        }
        let does = if does.is_empty() {
            "nothing".to_owned()
        } else {
            does.join(", ")
        };
        let text = |glyphs: &[Glyphs]| {
            let texts: Vec<&str> = glyphs.iter().map(|one| &*one.text).collect();
            texts.join(" ")
        };
        let full = format!(
            "{} | {} | {}: {does}",
            text(&before),
            text(&changed),
            text(&after)
        );
        let letters = changed
            .iter()
            .any(|glyphs| glyphs.names.iter().any(|name| is_letter_glyph(name)));
        if self.positions || letters {
            // One lookup settles the letters with every one of these, so their texts together would be most of what the comparison holds.
            said.contextual.push(sha256_hex(full.as_bytes()));
            return Ok(());
        }
        let named = |glyphs: &[Glyphs]| {
            let named: Vec<String> = glyphs.iter().map(|one| few(&one.names)).collect();
            named.join(" then ")
        };
        let acts: Vec<&str> = applied_here
            .iter()
            .flat_map(|(position, applied)| applied.rules.iter().map(move |rule| (position, rule)))
            .filter(|(position, rule)| {
                changed.get(**position).is_some_and(|glyphs| {
                    rule.glyphs
                        .first()
                        .is_some_and(|first| first.iter().any(|name| glyphs.names.contains(name)))
                })
            })
            .map(|(_, rule)| rule.title.as_str())
            .collect();
        let mut title = if acts.is_empty() {
            format!("{} is kept as it is", named(&changed))
        } else {
            some_of(&acts)
        };
        if !before.is_empty() {
            title = format!("{title} after {}", named(&before));
        }
        if !after.is_empty() {
            title = format!("{title} before {}", named(&after));
        }
        said.rules.push(Rule {
            said: full,
            title,
            does,
            changes: before.len(),
            glyphs: everywhere()
                .map(|glyphs| Rc::clone(&glyphs.names))
                .collect(),
            letters,
        });
        Ok(())
    }
}

/// A rule that is only ever whole: one that differs in any glyph is another rule.
fn plain_rule(said: String, glyphs: Vec<Rc<Vec<String>>>) -> Rule {
    Rule {
        title: said.clone(),
        said,
        does: String::new(),
        changes: 0,
        letters: glyphs
            .first()
            .is_some_and(|first| first.iter().any(|name| is_letter_glyph(name))),
        glyphs,
    }
}

/// The class of each glyph a class definition puts in one.
fn classes(table: Bytes<'_>, names: &[String]) -> Result<BTreeMap<String, usize>, String> {
    let mut found = BTreeMap::new();
    let mut put = |gid: usize, class: usize| -> Result<(), String> {
        let name = names
            .get(gid)
            .ok_or_else(|| format!("it names glyph {gid}, past the glyph order"))?;
        if class != 0 {
            found.insert(name.clone(), class);
        }
        Ok(())
    };
    match table.u16(0)? {
        1 => {
            let start = table.u16(2)?;
            for (index, class) in table.u16s(6, table.u16(4)?)?.into_iter().enumerate() {
                put(start + index, class)?;
            }
        }
        2 => {
            for range in 0..table.u16(2)? {
                let at = 4 + 6 * range;
                for gid in table.u16(at)?..=table.u16(at + 2)? {
                    put(gid, table.u16(at + 4)?)?;
                }
            }
        }
        other => return Err(format!("a class definition is in format {other}")),
    }
    Ok(found)
}

/// The features a layout table's lookups are run for, in the order the lookups run, one for each lookup.
fn running_order(table: Option<Bytes<'_>>) -> Result<Vec<String>, String> {
    let Some(table) = table else {
        return Ok(Vec::new());
    };
    let list = table.u16(6)?;
    let mut run: BTreeSet<(usize, String)> = BTreeSet::new();
    for index in 0..table.u16(list)? {
        let record = list + 2 + 6 * index;
        let name = String::from_utf8_lossy(table.slice(record, 4)?).into_owned();
        let at = list + table.u16(record + 4)?;
        for lookup in table.u16s(at + 4, table.u16(at + 2)?)? {
            run.insert((lookup, name.clone()));
        }
    }
    Ok(run.into_iter().map(|(_, name)| name).collect())
}

/// A layout table as it is compared: its features by tag, each with its lookups by what they hold, the scripts and languages that list them, and what it holds that this does not read.
#[derive(Debug, Default)]
struct Features {
    by_tag: BTreeMap<String, Feature>,
    scripts: BTreeSet<String>,
    unread: BTreeSet<String>,
}

fn features(
    table: Option<Bytes<'_>>,
    positions: bool,
    names: &[String],
    both: &HashSet<String>,
    strings: &Names,
) -> Result<Features, String> {
    let mut found: BTreeMap<String, Feature> = BTreeMap::new();
    let mut scripts = BTreeSet::new();
    let Some(table) = table else {
        return Ok(Features::default());
    };
    let list = table.u16(8)?;
    let mut layout = Layout::new(table, positions, names, both, table.u16(list)?);
    if table.u16(2)? != 0 && table.u32(10)? != 0 {
        layout.unread.insert("feature variations".to_owned());
    }
    let tag = |at: usize| -> Result<String, String> {
        Ok(String::from_utf8_lossy(table.slice(at, 4)?).into_owned())
    };
    let list = table.u16(6)?;
    let mut tags = Vec::new();
    for index in 0..table.u16(list)? {
        let record = list + 2 + 6 * index;
        let name = tag(record)?;
        let at = list + table.u16(record + 4)?;
        let mut indices = table.u16s(at + 4, table.u16(at + 2)?)?;
        indices.sort_unstable();
        let entry = found.entry(name.clone()).or_default();
        for index in indices {
            let lookup = layout.lookup(index)?;
            if !lookup.is_empty() {
                entry.lookups.push(lookup);
            }
        }
        let parameters = table.u16(at)?;
        if parameters != 0 && name.starts_with("ss") {
            entry.label = strings.said(table.u16(at + parameters + 2)?);
        } else if parameters != 0 {
            layout.unread.insert(format!("the parameters of {name}"));
        }
        tags.push(name);
    }
    let list = table.u16(4)?;
    for index in 0..table.u16(list)? {
        let record = list + 2 + 6 * index;
        let (script, at) = (tag(record)?, list + table.u16(record + 4)?);
        let mut languages = Vec::new();
        if table.u16(at)? != 0 {
            languages.push(("default".to_owned(), at + table.u16(at)?));
        }
        for language in 0..table.u16(at + 2)? {
            let record = at + 4 + 6 * language;
            languages.push((tag(record)?, at + table.u16(record + 4)?));
        }
        for (language, at) in languages {
            let required = table.u16(at + 2)?;
            for index in table
                .u16s(at + 6, table.u16(at + 4)?)?
                .into_iter()
                .chain((required != 0xFFFF).then_some(required))
            {
                let name = tags.get(index).ok_or_else(|| {
                    format!("a language lists feature {index}, past the feature list")
                })?;
                scripts.insert(format!("{name} for {} {}", script.trim(), language.trim()));
            }
        }
    }
    Ok(Features {
        by_tag: found,
        scripts,
        unread: layout.unread,
    })
}

// ---------------------------------------------------------------- the name table

/// The name table: each name's strings, by its platform, encoding and language.
#[derive(Debug, Default)]
struct Names(BTreeMap<usize, BTreeMap<(usize, usize, usize), String>>);

impl Names {
    fn read(table: Option<Bytes<'_>>) -> Result<Self, String> {
        let mut found = Self::default();
        let Some(table) = table else {
            return Ok(found);
        };
        let storage = table.u16(4)?;
        for index in 0..table.u16(2)? {
            let at = 6 + 12 * index;
            let field = |offset: usize| table.u16(at + offset);
            let bytes = table.slice(storage + field(10)?, field(8)?)?;
            let text = if field(0)? == 1 {
                bytes.iter().map(|byte| char::from(*byte)).collect()
            } else {
                let units: Vec<u16> = bytes
                    .chunks(2)
                    .map(|pair| u16::from_be_bytes([pair[0], *pair.get(1).unwrap_or(&0)]))
                    .collect();
                String::from_utf16_lossy(&units)
            };
            found
                .0
                .entry(field(6)?)
                .or_default()
                .insert((field(0)?, field(2)?, field(4)?), text);
        }
        Ok(found)
    }

    /// A name's distinct strings, quoted.
    fn said(&self, id: usize) -> String {
        let distinct: BTreeSet<String> = self
            .0
            .get(&id)
            .into_iter()
            .flat_map(BTreeMap::values)
            .map(|text| {
                let mut shown = String::new();
                for ch in text.chars().take(80) {
                    // A console shows no Quikscript letter, whose code points are in the private use area.
                    if ch.is_control() || ('\u{E000}'..='\u{F8FF}').contains(&ch) {
                        shown.push_str(&format!("<U+{:04X}>", u32::from(ch)));
                    } else {
                        shown.push(ch);
                    }
                }
                let cut = if text.chars().nth(80).is_some() {
                    "\u{2026}"
                } else {
                    ""
                };
                format!("\u{201c}{shown}{cut}\u{201d}")
            })
            .collect();
        if distinct.is_empty() {
            "none".to_owned()
        } else {
            distinct.into_iter().collect::<Vec<_>>().join(", ")
        }
    }
}

/// What a name identifier stands for.
fn name_noun(id: usize) -> String {
    match id {
        0 => "the copyright",
        1 => "the family name",
        2 => "the style name",
        3 => "the unique identifier",
        4 => "the full name",
        5 => "the version",
        6 => "the PostScript name",
        7 => "the trademark",
        8 => "the manufacturer",
        9 => "the designer",
        10 => "the description",
        11 => "the vendor's address",
        12 => "the designer's address",
        13 => "the license",
        14 => "the license's address",
        16 => "the typographic family name",
        17 => "the typographic style name",
        19 => "the sample text",
        256.. => "a feature's label",
        _ => "a name",
    }
    .to_owned()
}

/// Whether a name that differs is a stamp: the version string or the unique identifier, each on both sides for the same platforms and languages, and every version string a version.
fn is_stamp(id: usize, before: &Names, after: &Names) -> bool {
    let (Some(old), Some(new)) = (before.0.get(&id), after.0.get(&id)) else {
        return false;
    };
    matches!(id, 3 | 5)
        && old.keys().eq(new.keys())
        && (id == 3
            || old
                .values()
                .chain(new.values())
                .all(|text| text.starts_with("Version ")))
}

fn name_lines(before: &Names, after: &Names) -> (Vec<String>, bool) {
    let ids: BTreeSet<usize> = before.0.keys().chain(after.0.keys()).copied().collect();
    let mut lines = Vec::new();
    let mut read = false;
    for id in ids {
        if before.0.get(&id) == after.0.get(&id) {
            continue;
        }
        read = true;
        if is_stamp(id, before, after) {
            continue;
        }
        let (old, new) = (before.said(id), after.said(id));
        lines.push(if old == new {
            format!(
                "name {id}, {}, {old}, is given for other platforms or languages",
                name_noun(id)
            )
        } else {
            format!("name {id}, {}: {old} -> {new}", name_noun(id))
        });
    }
    (lines, read)
}

// ---------------------------------------------------------------- the tables of fields

/// One field of a table of fixed fields: its name, its offset and its length in bytes, whether it is shown signed, and whether the compiler derives it from the glyphs.
struct Field {
    name: &'static str,
    at: usize,
    length: usize,
    signed: bool,
    derived: bool,
}

const fn whole(name: &'static str, at: usize, length: usize) -> Field {
    Field {
        name,
        at,
        length,
        signed: false,
        derived: false,
    }
}

const fn signed(name: &'static str, at: usize) -> Field {
    Field {
        name,
        at,
        length: 2,
        signed: true,
        derived: false,
    }
}

const fn derived(name: &'static str, at: usize, length: usize) -> Field {
    Field {
        name,
        at,
        length,
        signed: false,
        derived: true,
    }
}

/// `head` less its stamps: the font revision, the checksum and the two times.
const HEAD: &[Field] = &[
    whole("version", 0, 4),
    whole("magicNumber", 12, 4),
    whole("flags", 16, 2),
    whole("unitsPerEm", 18, 2),
    derived("bounding box", 36, 8),
    whole("macStyle", 44, 2),
    whole("lowestRecPPEM", 46, 2),
    whole("fontDirectionHint", 48, 2),
    whole("indexToLocFormat", 50, 2),
    whole("glyphDataFormat", 52, 2),
];

const HHEA: &[Field] = &[
    whole("version", 0, 4),
    signed("ascender", 4),
    signed("descender", 6),
    signed("lineGap", 8),
    derived("advanceWidthMax", 10, 2),
    derived("minLeftSideBearing", 12, 2),
    derived("minRightSideBearing", 14, 2),
    derived("xMaxExtent", 16, 2),
    signed("caretSlopeRise", 18),
    signed("caretSlopeRun", 20),
    signed("caretOffset", 22),
    whole("reserved", 24, 8),
    whole("metricDataFormat", 32, 2),
    derived("numberOfHMetrics", 34, 2),
];

const OS2: &[Field] = &[
    whole("version", 0, 2),
    derived("xAvgCharWidth", 2, 2),
    whole("usWeightClass", 4, 2),
    whole("usWidthClass", 6, 2),
    whole("fsType", 8, 2),
    whole("subscript and superscript", 10, 16),
    signed("yStrikeoutSize", 26),
    signed("yStrikeoutPosition", 28),
    whole("sFamilyClass", 30, 2),
    whole("panose", 32, 10),
    whole("ulUnicodeRange", 42, 16),
    whole("achVendID", 58, 4),
    whole("fsSelection", 62, 2),
    derived("usFirstCharIndex", 64, 2),
    derived("usLastCharIndex", 66, 2),
    signed("sTypoAscender", 68),
    signed("sTypoDescender", 70),
    signed("sTypoLineGap", 72),
    whole("usWinAscent", 74, 2),
    whole("usWinDescent", 76, 2),
    whole("ulCodePageRange", 78, 8),
    signed("sxHeight", 86),
    signed("sCapHeight", 88),
    whole("usDefaultChar", 90, 2),
    whole("usBreakChar", 92, 2),
    derived("usMaxContext", 94, 2),
];

const POST: &[Field] = &[
    whole("version", 0, 4),
    whole("italicAngle", 4, 4),
    signed("underlinePosition", 8),
    signed("underlineThickness", 10),
    whole("isFixedPitch", 12, 4),
    whole("memory use", 16, 16),
];

const MAXP: &[Field] = &[whole("version", 0, 4), derived("numGlyphs", 4, 2)];

/// The lines of a table of fixed fields, a derived field left out while `redrawn`, and whether any field differs.
fn field_lines(
    tag: &str,
    fields: &[Field],
    before: Bytes<'_>,
    after: Bytes<'_>,
    redrawn: bool,
) -> Result<(Vec<String>, bool), String> {
    let mut lines = Vec::new();
    // The stamps of `head` are all that differs where no field does.
    let mut read = tag == "head";
    for field in fields {
        let shown = |table: Bytes<'_>| -> Result<String, String> {
            Ok(match table.slice(field.at, field.length) {
                Err(_) => "none".to_owned(),
                Ok(_) if field.signed => table.i16(field.at)?.to_string(),
                Ok(_) if field.length == 2 => table.u16(field.at)?.to_string(),
                Ok(bytes) => format!("0x{}", crate::pyform::hex(bytes)),
            })
        };
        let (old, new) = (shown(before)?, shown(after)?);
        if old == new {
            continue;
        }
        read = true;
        if !(field.derived && redrawn) {
            lines.push(format!("{tag} {}: {old} -> {new}", field.name));
        }
    }
    Ok((lines, read))
}

// ---------------------------------------------------------------- GDEF and the CFF

/// GDEF's glyph classes by name, its mark attachment classes and its mark sets, and whether it holds attachment points or ligature carets, which this does not read.
#[derive(Debug, Default, PartialEq, Eq)]
struct Gdef {
    classes: [BTreeMap<String, usize>; 2],
    sets: Vec<BTreeSet<String>>,
    unread: bool,
}

fn gdef(
    table: Option<Bytes<'_>>,
    names: &[String],
    both: &HashSet<String>,
) -> Result<Gdef, String> {
    let mut found = Gdef::default();
    let Some(table) = table else {
        return Ok(found);
    };
    for (held, at) in found.classes.iter_mut().zip([4, 10]) {
        let offset = table.u16(at)?;
        if offset != 0 {
            *held = classes(table.from(offset)?, names)?;
        }
    }
    found.unread = table.u16(6)? != 0 || table.u16(8)? != 0 || table.u16(2)? > 2;
    if table.u16(2)? >= 2 && table.u16(12)? != 0 {
        let at = table.u16(12)?;
        let mut layout = Layout::new(table, false, names, both, 0);
        for set in 0..table.u16(at + 2)? {
            let covered = layout.coverage(at + table.u32(at + 4 + 4 * set)?)?;
            found.sets.push(covered.iter().cloned().collect());
        }
    }
    Ok(found)
}

fn gdef_lines(before: &Gdef, after: &Gdef, both: &HashSet<String>) -> (Vec<String>, bool) {
    let mut lines = Vec::new();
    for (at, what) in ["GDEF class", "mark attachment class"]
        .into_iter()
        .enumerate()
    {
        let (old, new) = (&before.classes[at], &after.classes[at]);
        let class = |name: &str| match name {
            "0" => "none",
            "1" => "base",
            "2" => "ligature",
            "3" => "mark",
            "4" => "component",
            _ => "another",
        };
        let moved: Vec<String> = old
            .keys()
            .chain(new.keys())
            .collect::<BTreeSet<_>>()
            .into_iter()
            .filter(|name| both.contains(name.as_str()) && old.get(*name) != new.get(*name))
            .map(|name| {
                let [old, new] =
                    [old, new].map(|side| side.get(name).copied().unwrap_or(0).to_string());
                if at == 0 {
                    format!("{name} {} -> {}", class(&old), class(&new))
                } else {
                    format!("{name} {old} -> {new}")
                }
            })
            .collect();
        if !moved.is_empty() {
            lines.push(format!(
                "the {what} of {}: {}",
                counted(moved.len(), "glyph"),
                some_of(&moved)
            ));
        }
    }
    let common = |sets: &[BTreeSet<String>]| -> Vec<BTreeSet<String>> {
        sets.iter()
            .map(|set| {
                set.iter()
                    .filter(|name| both.contains(name.as_str()))
                    .cloned()
                    .collect()
            })
            .collect()
    };
    if common(&before.sets) != common(&after.sets) {
        lines.push("GDEF's mark sets hold other glyphs".to_owned());
    }
    (lines, before != after)
}

/// The top dictionary's FontBBox, as [`cff_entries`] names it.
const FONT_BOX: &str = "top dictionary operator 5";

/// The entries of a CFF INDEX at `at`, and where it ends.
fn index(table: Bytes<'_>, at: usize) -> Result<(Vec<&[u8]>, usize), String> {
    let count = table.u16(at)?;
    if count == 0 {
        return Ok((Vec::new(), at + 2));
    }
    let size = table.u8(at + 2)?;
    let offset = |entry: usize| -> Result<usize, String> {
        (0..size).try_fold(0, |value, byte| {
            Ok(value << 8 | table.u8(at + 3 + entry * size + byte)?)
        })
    };
    let data = at + 2 + (count + 1) * size;
    let mut entries = Vec::with_capacity(count);
    for entry in 0..count {
        let (start, end) = (offset(entry)?, offset(entry + 1)?);
        entries.push(table.slice(data + start, end.saturating_sub(start))?);
    }
    Ok((entries, data + offset(count)?))
}

/// The operators of the top dictionary, each with its operands' bytes and any string they name, less the ones that hold a place in the file; the private dictionary's bytes under its own operator.
fn cff_entries(table: Bytes<'_>) -> Result<BTreeMap<String, String>, String> {
    let (fonts, after_names) = index(table, table.u8(2)?)?;
    let (dictionaries, after_top) = index(table, after_names)?;
    let (strings, _) = index(table, after_top)?;
    let top = Bytes(dictionaries.first().ok_or("the CFF table has no font")?);
    let mut found = BTreeMap::new();
    found.insert(
        "font name".to_owned(),
        fonts.first().map_or_else(String::new, |name| {
            String::from_utf8_lossy(name).into_owned()
        }),
    );
    let (mut at, mut operands) = (0, 0);
    let mut numbers: Vec<usize> = Vec::new();
    while at < top.0.len() {
        let byte = top.u8(at)?;
        if byte > 21 {
            let (length, number) = match byte {
                28 => (3, top.u16(at + 1)?),
                29 => (5, top.u32(at + 1)?),
                30 => {
                    let mut end = at + 1;
                    while top.u8(end)? & 0x0F != 0x0F && top.u8(end)? >> 4 != 0x0F {
                        end += 1;
                    }
                    (end + 1 - at, usize::MAX)
                }
                32..=246 => (1, byte.wrapping_sub(139)),
                247..=250 => (2, (byte - 247) * 256 + top.u8(at + 1)? + 108),
                _ => (2, usize::MAX),
            };
            numbers.push(number);
            at += length;
            continue;
        }
        let held = crate::pyform::hex(top.slice(operands, at - operands)?);
        let (name, length) = if byte == 12 {
            (format!("top dictionary operator 12 {}", top.u8(at + 1)?), 2)
        } else {
            (format!("top dictionary operator {byte}"), 1)
        };
        let string = |number: usize| {
            number
                .checked_sub(391)
                .and_then(|at| strings.get(at))
                .map_or_else(
                    || format!("standard string {number}"),
                    |text| format!("\u{201c}{}\u{201d}", String::from_utf8_lossy(text)),
                )
        };
        match (byte, top.u8(at + 1).unwrap_or(0)) {
            // The charset, the encoding and the charstrings, which hold offsets; the glyph order and the outlines are compared by name.
            (15..=17, _) => {}
            (18, _) => {
                if let [size, offset] = numbers[..] {
                    let private = table.slice(offset, size)?;
                    found.insert("private dictionary".to_owned(), crate::pyform::hex(private));
                }
            }
            (0..=4, _) | (12, 0 | 21 | 22 | 38) => {
                found.insert(name, numbers.first().map_or(held, |&number| string(number)));
            }
            _ => {
                found.insert(name, held);
            }
        }
        at += length;
        operands = at;
        numbers.clear();
    }
    Ok(found)
}

// ---------------------------------------------------------------- the lines

/// Pairs of glyphs by the first.
pub type GlyphPairs = HashMap<String, HashSet<String>>;

/// What the corpus shows already, as [`Rest::lines`] reads it: whether any table row changed, whether any kern row did, whether a glyph's drawing, a glyph's presence or a code point's glyph did, whether a glyph's cursive anchors did, the glyphs each unit names or its runs hold together, with each text [`pair_units`] and [`context_units`] found changed, the pairs of glyphs, by the first, that [`pair_units`] found side by side in one, and the renamed glyphs no unit names.
#[derive(Debug, Default)]
pub struct Already {
    pub rows: bool,
    pub kern_rows: bool,
    pub redrawn: bool,
    pub anchors: bool,
    pub shown: Vec<HashSet<String>>,
    pub pairs: GlyphPairs,
    pub renamed: Vec<String>,
}

/// The two fonts' tables and features, read once ([`Rest::open`]).
pub struct Rest<'a> {
    tables: [BTreeMap<String, Bytes<'a>>; 2],
    names: [Names; 2],
    substitutions: [Features; 2],
    positions: [Features; 2],
    both: HashSet<String>,
    fonts: &'a Fonts,
}

/// Whether two features' lookups hold the same things in the same order.
fn alike(before: &Feature, after: &Feature) -> bool {
    let digests = |feature: &Feature| -> Vec<String> {
        let digests = feature.lookups.iter().map(|lookup| lookup.digest.clone());
        digests.collect()
    };
    digests(before) == digests(after)
}

/// The rules only one side has, each with the side that has it.
fn changed_rules(before: &Feature, after: &Feature) -> Vec<(usize, Rule)> {
    let held = |feature: &Feature| -> BTreeSet<Rule> {
        let rules = feature
            .lookups
            .iter()
            .flat_map(|lookup| lookup.rules.iter());
        rules.cloned().collect()
    };
    let (old, new) = (held(before), held(after));
    old.difference(&new)
        .map(|rule| (0, rule.clone()))
        .chain(new.difference(&old).map(|rule| (1, rule.clone())))
        .collect()
}

/// The rules of `feature` that `kept` holds, by lookup with the lookup's flag, less the lookups that have none.
fn grouped<'f>(
    feature: &'f Feature,
    kept: &dyn Fn(&Rule) -> bool,
) -> Vec<(&'f str, Vec<&'f Rule>)> {
    feature
        .lookups
        .iter()
        .map(|lookup| {
            let rules = lookup.rules.iter().filter(|rule| kept(rule)).collect();
            (lookup.flag.as_str(), rules)
        })
        .filter(|(_, rules): &(&str, Vec<&Rule>)| !rules.is_empty())
        .collect()
}

/// What a line says of each changed rule, less what `shows` finds shown. Two rules, one of each font, that do the same and differ in the glyphs of one position are one saying, which names the glyphs that joined and left it and that nothing shows there.
fn unshown_changes(changed: &[(usize, Rule)], shows: &dyn Fn(&Rule) -> bool) -> Vec<String> {
    let mut by_does: HashMap<&str, Vec<usize>> = HashMap::new();
    for (at, (side, rule)) in changed.iter().enumerate() {
        if *side == 1 && !rule.does.is_empty() {
            by_does.entry(&rule.does).or_default().push(at);
        }
    }
    let mut said = Vec::new();
    let mut paired: HashSet<usize> = HashSet::new();
    // The old rules come first, so every pair is known before a new rule is read alone.
    for (at, (side, rule)) in changed.iter().enumerate() {
        if paired.contains(&at) {
            continue;
        }
        let twin = by_does
            .get(rule.does.as_str())
            .into_iter()
            .flatten()
            .filter(|other| *side == 0 && !paired.contains(other))
            .find_map(|&other| {
                let new = &changed[other].1;
                let moved: Vec<usize> = (0..rule.glyphs.len())
                    .filter(|&place| rule.glyphs.get(place) != new.glyphs.get(place))
                    .collect();
                match moved[..] {
                    [place] if new.glyphs.len() == rule.glyphs.len() => Some((other, place)),
                    _ => None,
                }
            });
        let Some((other, place)) = twin else {
            if !shows(rule) {
                let which = if *side == 0 { "without" } else { "with" };
                said.push(format!("{which} \u{201c}{}\u{201d}", rule.title));
            }
            continue;
        };
        paired.insert(other);
        let new = &changed[other].1;
        let only = |one: &Rule, two: &Rule| -> Vec<String> {
            let mut alone = one.clone();
            one.glyphs[place]
                .iter()
                .filter(|name| !two.glyphs[place].contains(name))
                .filter(|name| {
                    alone.glyphs[place] = Rc::new(vec![(*name).clone()]);
                    !shows(&alone)
                })
                .cloned()
                .collect()
        };
        let (joined, left) = (only(new, rule), only(rule, new));
        let mut moved = Vec::new();
        if !joined.is_empty() {
            moved.push(format!("with {}", few(&joined)));
        }
        if !left.is_empty() {
            moved.push(format!("without {}", few(&left)));
        }
        if !moved.is_empty() {
            said.push(format!(
                "\u{201c}{}\u{201d} {}",
                new.title,
                moved.join(" and ")
            ));
        }
    }
    said
}

/// The pairs of glyphs, every one of `firsts` before every one of `seconds`, that two features' pair adjustments move otherwise: by `old` in the accepted build and by `new` in the new one.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct PairChange {
    old: String,
    new: String,
    firsts: Vec<String>,
    seconds: Vec<String>,
}

/// Every pair of glyphs of `both` that the two features' pair adjustments move otherwise, whatever lookups, subtables and classes hold them. The glyphs are compared by the class each subtable of either font puts them in, so the reading grows with the classes and not with the pairs.
fn pair_changes(before: &Feature, after: &Feature, both: &HashSet<String>) -> Vec<PairChange> {
    fn lookups(feature: &Feature) -> impl Iterator<Item = &Lookup> {
        let lookups = feature.lookups.iter();
        lookups.filter(|lookup| !lookup.pairs.is_empty())
    }
    let digests = |feature| -> Vec<&String> { lookups(feature).map(|one| &one.digest).collect() };
    if digests(before) == digests(after) {
        return Vec::new();
    }
    let sides = [before, after];
    let subtables = || {
        let lookups = sides.into_iter().flat_map(lookups);
        lookups.flat_map(|lookup| lookup.pairs.iter())
    };
    let mut firsts: BTreeMap<Vec<Option<usize>>, Vec<&String>> = BTreeMap::new();
    let mut seconds: BTreeMap<Vec<Option<usize>>, Vec<&String>> = BTreeMap::new();
    // The rows of one class subtable share what they name.
    let mut named: Vec<&Row> = Vec::new();
    for pairs in subtables() {
        for (at, row) in pairs.rows.iter().enumerate() {
            if at == 0 || !Rc::ptr_eq(&row.seconds, &pairs.rows[at - 1].seconds) {
                named.push(row);
            }
        }
    }
    let mut names: Vec<&String> = both.iter().collect();
    names.sort_unstable();
    for name in names {
        let key: Vec<_> = subtables()
            .map(|pairs| pairs.firsts.get(name).copied())
            .collect();
        if key.iter().any(Option::is_some) {
            firsts.entry(key).or_default().push(name);
        }
        let key = named.iter().map(|row| row.class(name)).collect();
        seconds.entry(key).or_default().push(name);
    }
    let moved = |feature: &Feature, first: &str, second: &str| -> String {
        let mut said = Vec::new();
        for lookup in lookups(feature) {
            let held = lookup.pairs.iter().find_map(|pairs| {
                let row = pairs.rows.get(*pairs.firsts.get(first)?)?;
                row.values.get(row.class(second)?)
            });
            match held {
                Some(value) if value != "nothing" && lookup.flag == "flag 0" => {
                    said.push(value.clone());
                }
                Some(value) if value != "nothing" => {
                    said.push(format!("{value} (under lookup {})", lookup.flag));
                }
                _ => {}
            }
        }
        if said.is_empty() {
            "no kerning".to_owned()
        } else {
            said.join(" and ")
        }
    };
    let mut changes = Vec::new();
    for firsts in firsts.values() {
        for seconds in seconds.values() {
            let [old, new] = sides.map(|side| moved(side, firsts[0], seconds[0]));
            if old != new {
                let owned = |names: &[&String]| names.iter().map(|name| (*name).clone()).collect();
                changes.push(PairChange {
                    old,
                    new,
                    firsts: owned(firsts),
                    seconds: owned(seconds),
                });
            }
        }
    }
    changes
}

/// How many pairs of `changes` are not in `shown`, and what a line says of them, the pairs moved alike by the glyphs they share.
fn unshown_pairs(changes: &[PairChange], shown: &GlyphPairs) -> (usize, Vec<String>) {
    let mut count = 0;
    let mut by_seconds: BTreeMap<(&str, &str, Vec<&str>), Vec<&str>> = BTreeMap::new();
    for change in changes {
        for first in &change.firsts {
            let seen = shown.get(first);
            let rest: Vec<&str> = change
                .seconds
                .iter()
                .filter(|second| !seen.is_some_and(|seen| seen.contains(*second)))
                .map(String::as_str)
                .collect();
            if !rest.is_empty() {
                count += rest.len();
                let alike = by_seconds.entry((&change.old, &change.new, rest));
                alike.or_default().push(first);
            }
        }
    }
    let mut by_firsts: BTreeMap<(&str, &str, Vec<&str>), Vec<&str>> = BTreeMap::new();
    for ((old, new, seconds), mut firsts) in by_seconds {
        firsts.sort_unstable();
        by_firsts
            .entry((old, new, firsts))
            .or_default()
            .extend(seconds);
    }
    let said = by_firsts
        .into_iter()
        .map(|((old, new, firsts), mut seconds)| {
            seconds.sort_unstable();
            format!(
                "{} before {}, {old} -> {new}",
                few_of_a_pair(&firsts),
                few_of_a_pair(&seconds)
            )
        })
        .collect();
    (count, said)
}

impl<'a> Rest<'a> {
    pub fn open(fonts: &'a Fonts) -> Result<Self, String> {
        let failed = |side: usize, what: &str| {
            let path = fonts.path(side).display().to_string();
            let what = what.to_owned();
            move |error: String| format!("{path}: the {what}: {error}")
        };
        let side_tables = |side: usize| tables(fonts.data(side)).map_err(failed(side, "font"));
        let tables = [side_tables(0)?, side_tables(1)?];
        let side_names = |side: usize| {
            Names::read(tables[side].get("name").copied()).map_err(failed(side, "name table"))
        };
        let names = [side_names(0)?, side_names(1)?];
        let other: HashSet<&String> = fonts.order(1).iter().collect();
        let both: HashSet<String> = fonts
            .order(0)
            .iter()
            .filter(|name| other.contains(name))
            .cloned()
            .collect();
        let side_features = |side: usize, tag: &str| {
            features(
                tables[side].get(tag).copied(),
                tag == "GPOS",
                fonts.order(side),
                &both,
                &names[side],
            )
            .map_err(failed(side, &format!("{tag} table")))
        };
        let substitutions = [side_features(0, "GSUB")?, side_features(1, "GSUB")?];
        let positions = [side_features(0, "GPOS")?, side_features(1, "GPOS")?];
        Ok(Self {
            tables,
            names,
            substitutions,
            positions,
            both,
            fonts,
        })
    }

    /// The sets a reader turns on that settle nothing: every GSUB feature of either font but [`UNASKED`] and the features of `universe`, sorted.
    pub fn sets(&self, universe: &[String]) -> Vec<String> {
        let settled = settled(universe);
        self.substitutions
            .iter()
            .flat_map(|side| side.by_tag.keys())
            .filter(|tag| !UNASKED.contains(&tag.as_str()) && !settled.contains(tag.as_str()))
            .cloned()
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect()
    }

    /// Each of `sets` with what its label says, for the ones README does not describe.
    pub fn labels(&self, sets: &[String]) -> Vec<(String, String)> {
        sets.iter()
            .map(|set| {
                let label = self
                    .substitutions
                    .iter()
                    .rev()
                    .filter_map(|side| side.by_tag.get(set))
                    .map(|feature| feature.label.trim_matches(['\u{201c}', '\u{201d}']))
                    .find(|label| !label.is_empty())
                    .unwrap_or("a set the review app has no description of");
                (set.clone(), label.to_owned())
            })
            .collect()
    }

    /// One feature of a layout table in both fonts, an empty one where a font has none.
    fn feature<'s>(sides: &'s [Features; 2], tag: &str, none: &'s Feature) -> [&'s Feature; 2] {
        [0, 1].map(|side| sides[side].by_tag.get(tag).unwrap_or(none))
    }

    /// Whether a lookup every run is shaped with differs, outside `calt`, `curs` and the contextual lookups of `kern`, which are the kern table's.
    fn direct_rules_moved(&self) -> bool {
        let none = Feature::default();
        let direct = |feature: &Feature| Feature {
            lookups: feature
                .lookups
                .iter()
                .filter(|lookup| lookup.contextual.is_none())
                .cloned()
                .collect(),
            label: String::new(),
        };
        [&self.substitutions, &self.positions]
            .into_iter()
            .any(|sides| {
                UNASKED
                    .iter()
                    .filter(|tag| !matches!(**tag, "calt" | "curs"))
                    .any(|tag| {
                        let [old, new] = Self::feature(sides, tag, &none);
                        if *tag == "kern" {
                            !alike(&direct(old), &direct(new))
                        } else {
                            !alike(old, new)
                        }
                    })
            })
    }

    /// The glyphs that a changed `calt` rule outside the letters' settling changes or keeps, in either font.
    fn changed_inputs(&self) -> BTreeSet<String> {
        let none = Feature::default();
        let [old, new] = Self::feature(&self.substitutions, "calt", &none);
        let changed = changed_rules(old, new).into_iter();
        changed
            .filter(|(_, rule)| !rule.letters)
            .flat_map(|(_, rule)| rule.changes().to_vec())
            .collect()
    }

    /// Every difference no unit shows, each as one line, as the module doc says.
    pub fn lines(&self, already: &Already, universe: &[String]) -> Result<Vec<String>, String> {
        let mut lines = Vec::new();
        if !already.renamed.is_empty() {
            lines.push(format!(
                "{} drawn as before under another name, in no text the corpus shows: {}",
                counted(already.renamed.len(), "glyph"),
                some_of(&already.renamed)
            ));
        }
        let mut written = Vec::new();
        let tags: BTreeSet<&String> = self.tables.iter().flat_map(BTreeMap::keys).collect();
        for tag in tags {
            let [Some(before), Some(after)] =
                [0, 1].map(|side| self.tables[side].get(tag).copied())
            else {
                let gone = self.tables[0].contains_key(tag);
                lines.push(format!(
                    "the {} table is {}",
                    tag.trim(),
                    if gone { "gone" } else { "new" }
                ));
                continue;
            };
            if before.0 == after.0 {
                continue;
            }
            let (found, read) = self
                .table_lines(tag, before, after, already, universe)
                .map_err(|error| format!("the {} table: {error}", tag.trim()))?;
            if !read {
                written.push(tag.trim().to_owned());
            }
            lines.extend(found);
        }
        if !written.is_empty() {
            lines.push(format!(
                "written differently, with nothing the review reads in them different: {}",
                written.join(", ")
            ));
        }
        Ok(lines)
    }

    /// One table's lines, and whether anything read from it differs.
    fn table_lines(
        &self,
        tag: &str,
        before: Bytes<'_>,
        after: Bytes<'_>,
        already: &Already,
        universe: &[String],
    ) -> Result<(Vec<String>, bool), String> {
        let fields = |fields| field_lines(tag, fields, before, after, already.redrawn);
        match tag {
            "name" => Ok(name_lines(&self.names[0], &self.names[1])),
            "head" => fields(HEAD),
            "hhea" => fields(HHEA),
            "OS/2" => fields(OS2),
            "post" => fields(POST),
            "maxp" => fields(MAXP),
            // The advances and bearings are in the glyphs' facts, compared by name.
            "hmtx" => Ok((Vec::new(), already.redrawn)),
            "GDEF" => {
                let old = gdef(Some(before), self.fonts.order(0), &self.both)?;
                let new = gdef(Some(after), self.fonts.order(1), &self.both)?;
                let (mut lines, read) = gdef_lines(&old, &new, &self.both);
                if old.unread || new.unread {
                    lines.push("GDEF holds attachment points, ligature carets or a version this does not read, and differs".to_owned());
                }
                // A glyph that came or went numbers the rest anew.
                Ok((lines, read || self.fonts.order(0) != self.fonts.order(1)))
            }
            "cmap" => self.cmap_lines(),
            "CFF " => {
                let (old, new) = (cff_entries(before)?, cff_entries(after)?);
                let lines: Vec<String> = old
                    .keys()
                    .chain(new.keys())
                    .collect::<BTreeSet<_>>()
                    .into_iter()
                    .filter(|key| old.get(*key) != new.get(*key))
                    // The bounding box is the glyphs' own.
                    .filter(|key| !(already.redrawn && key.as_str() == FONT_BOX))
                    .map(|key| {
                        let [old, new] = [&old, &new].map(|side| {
                            side.get(key)
                                .map_or("none", |held| held.get(..64).unwrap_or(held))
                        });
                        format!("the CFF's {key}: {old} -> {new}")
                    })
                    .collect();
                let mut lines = lines;
                let order = self.common_order();
                if order[0] != order[1] {
                    lines.push("the glyphs stand in another order".to_owned());
                }
                let read = already.redrawn || !lines.is_empty();
                Ok((lines, read))
            }
            "GSUB" | "GPOS" => {
                let (mut lines, read) = self.layout_lines(tag, already, universe);
                let sides = if tag == "GPOS" {
                    &self.positions
                } else {
                    &self.substitutions
                };
                let unread: BTreeSet<&String> =
                    sides.iter().flat_map(|side| side.unread.iter()).collect();
                if !unread.is_empty() {
                    let unread: Vec<&String> = unread.into_iter().collect();
                    lines.push(format!(
                        "{tag} holds {}, which this does not read, and differs",
                        some_of(&unread)
                    ));
                }
                let runs = [running_order(Some(before))?, running_order(Some(after))?];
                // A feature only one font has is said by what it holds, and one whose lookups are together is once in the order.
                let orders = [0, 1].map(|side: usize| {
                    let mut order: Vec<&str> = runs[side]
                        .iter()
                        .filter(|name| runs[1 - side].contains(name))
                        .map(String::as_str)
                        .collect();
                    order.dedup();
                    order
                });
                if lines.is_empty() && orders[0] != orders[1] {
                    lines.push(format!(
                        "{tag} runs its features in another order: {} -> {}",
                        orders[0].join(" "),
                        orders[1].join(" ")
                    ));
                }
                let read = read || !lines.is_empty();
                Ok((lines, read))
            }
            _ => Ok((
                vec![format!(
                    "the {} table differs, {} bytes -> {} bytes",
                    tag.trim(),
                    before.0.len(),
                    after.0.len()
                )],
                true,
            )),
        }
    }

    /// Each font's glyph order, less the glyphs only it has.
    fn common_order(&self) -> [Vec<&str>; 2] {
        [0, 1].map(|side| {
            let order = self.fonts.order(side).iter().map(String::as_str);
            order.filter(|name| self.both.contains(*name)).collect()
        })
    }

    fn cmap_lines(&self) -> Result<(Vec<String>, bool), String> {
        let [old, new] = [self.fonts.character_maps(0)?, self.fonts.character_maps(1)?];
        let best =
            [&self.fonts.characters(0)?, &self.fonts.characters(1)?].map(|side| side.clone());
        let mut lines = Vec::new();
        let mut read = best[0] != best[1];
        for key in old.keys().chain(new.keys()).collect::<BTreeSet<_>>() {
            let (platform, encoding) = key;
            let what = format!("the character map for platform {platform}, encoding {encoding},");
            match (old.get(key), new.get(key)) {
                (Some(old), Some(new)) => {
                    // A code point the best maps' units show, or one this map gives as the best does on both sides, is not said again.
                    let moved: Vec<String> = old
                        .keys()
                        .chain(new.keys())
                        .collect::<BTreeSet<_>>()
                        .into_iter()
                        .filter(|point| {
                            let sides = [old.get(*point), new.get(*point)];
                            let shown = [best[0].points.get(*point), best[1].points.get(*point)];
                            sides[0] != sides[1] && sides != shown
                        })
                        .map(|point| format!("U+{point:04X}"))
                        .collect();
                    read |= old != new;
                    if !moved.is_empty() {
                        lines.push(format!(
                            "{what} gives {} another glyph: {}",
                            counted(moved.len(), "code point"),
                            some_of(&moved)
                        ));
                    }
                }
                (one, _) => {
                    read = true;
                    lines.push(format!(
                        "{what} is {}",
                        if one.is_some() { "gone" } else { "new" }
                    ));
                }
            }
        }
        // A character map names glyphs by number, so one that names the same glyphs is written differently where a glyph came or went.
        Ok((lines, read || self.fonts.order(0) != self.fonts.order(1)))
    }

    fn layout_lines(
        &self,
        tag: &str,
        already: &Already,
        universe: &[String],
    ) -> (Vec<String>, bool) {
        let settled = settled(universe);
        let positions = tag == "GPOS";
        let sides = if positions {
            &self.positions
        } else {
            &self.substitutions
        };
        let scripts = [&sides[0].scripts, &sides[1].scripts];
        let none = Feature::default();
        let mut holding: HashMap<&str, Vec<&HashSet<String>>> = HashMap::new();
        for group in &already.shown {
            for name in group {
                holding.entry(name.as_str()).or_default().push(group);
            }
        }
        let groups = |glyphs: &Vec<String>| -> usize {
            let held = glyphs.iter().filter_map(|name| holding.get(name.as_str()));
            held.map(Vec::len).sum()
        };
        // A rule is shown by a group that holds a glyph of each of its positions, looked for among the groups that hold one of its rarest position.
        let shows = |rule: &Rule| {
            let filled = || rule.glyphs.iter().filter(|glyphs| !glyphs.is_empty());
            let Some(rarest) = filled().min_by_key(|glyphs| groups(glyphs)) else {
                return false;
            };
            rarest
                .iter()
                .filter_map(|name| holding.get(name.as_str()))
                .flatten()
                .any(|group| filled().all(|glyphs| glyphs.iter().any(|name| group.contains(name))))
        };
        let mut lines = Vec::new();
        let mut read = self.fonts.order(0) != self.fonts.order(1);
        let tags: BTreeSet<&String> = sides.iter().flat_map(|side| side.by_tag.keys()).collect();
        for feature in tags {
            let [old, new] = Self::feature(sides, feature, &none);
            if old.label != new.label {
                read = true;
                let shown = |feature: &Feature| {
                    if feature.label.is_empty() {
                        "none".to_owned()
                    } else {
                        feature.label.clone()
                    }
                };
                lines.push(format!(
                    "the label of {feature}: {} -> {}",
                    shown(old),
                    shown(new)
                ));
            }
            if alike(old, new) {
                continue;
            }
            read = true;
            if positions && feature == "curs" && already.anchors {
                continue;
            }
            let settling = !positions && (feature == "calt" || settled.contains(feature.as_str()));
            // A changed row shows what settles a letter, and nothing else.
            let by_row = |rule: &Rule| settling && already.rows && rule.letters;
            let every = changed_rules(old, new);
            let changed: Vec<(usize, Rule)> = every
                .iter()
                .filter(|(_, rule)| !by_row(rule))
                .cloned()
                .collect();
            let unshown = unshown_changes(&changed, &shows);
            if !unshown.is_empty() {
                lines.push(format!(
                    "{tag} {feature}: {} no unit shows: {}",
                    counted(unshown.len(), "changed rule"),
                    some_of(&unshown)
                ));
            }
            let pairs = pair_changes(old, new, &self.both);
            let (count, unshown) = unshown_pairs(&pairs, &already.pairs);
            if count > 0 {
                lines.push(format!(
                    "{tag} {feature}: {} of glyphs no unit shows: {}",
                    counted(count, "pair"),
                    some_of(&unshown)
                ));
            }
            let contextual = |feature: &Feature| -> Vec<String> {
                let lookups = feature.lookups.iter();
                lookups.filter_map(|one| one.contextual.clone()).collect()
            };
            let recontexted = contextual(old) != contextual(new);
            let kerning = positions && feature == "kern";
            if recontexted && !(settling && already.rows) && !(kerning && already.kern_rows) {
                lines.push(format!(
                    "{tag} {feature}: its contextual rules differ, {}",
                    if settling {
                        "with no changed row in the settlement or join tables"
                    } else if kerning {
                        "with no changed row in the kern table"
                    } else {
                        "and no unit shows them"
                    }
                ));
            }
            let lone: HashSet<&Rule> = every.iter().map(|(_, rule)| rule).collect();
            let common = |rule: &Rule| !lone.contains(rule) && !by_row(rule);
            let same = every.is_empty() && pairs.is_empty() && !recontexted;
            if same || grouped(old, &common) != grouped(new, &common) {
                lines.push(format!(
                    "{tag} {feature}: its lookups hold the same rules in another order, grouping or with other flags"
                ));
            }
        }
        if scripts[0] != scripts[1] {
            read = true;
            let moved: Vec<String> = scripts[0]
                .symmetric_difference(scripts[1])
                .filter(|listed| {
                    // A feature only one font has is said by what it holds.
                    let feature = listed.split(' ').next().unwrap_or_default();
                    sides.iter().all(|side| side.by_tag.contains_key(feature))
                })
                .cloned()
                .collect();
            if !moved.is_empty() {
                lines.push(format!(
                    "{tag} lists its features for other scripts: {}",
                    some_of(&moved)
                ));
            }
        }
        (lines, read)
    }
}

/// The features of the settled configurations.
fn settled(universe: &[String]) -> HashSet<&str> {
    universe
        .iter()
        .flat_map(|config| config.split('+'))
        .collect()
}

// ---------------------------------------------------------------- the units

/// A unit over `text` for a change that is no glyph's and no table row's.
fn shown_unit(
    shown: Shown,
    configs: Vec<String>,
    text: Text,
    kind: &str,
    found_by: &str,
    unattributed: bool,
) -> Unit {
    let mut unit = Unit::new(
        Kind::Glyph,
        Subject::Shown(shown),
        configs,
        Some(text),
        vec![kind.to_owned()],
        found_by,
    );
    unit.unattributed = unattributed;
    unit
}

fn point_text(points: &[u32]) -> String {
    points
        .iter()
        .map(|point| format!("U+{point:04X}"))
        .collect::<Vec<_>>()
        .join(" ")
}

/// The units of the code points and variation sequences the two character maps give differently.
pub fn code_units(fonts: &Fonts, universe: &[String]) -> Result<Vec<Unit>, String> {
    let (old, new) = (fonts.characters(0)?, fonts.characters(1)?);
    let mut found: Vec<(Text, Option<String>, Option<String>)> = Vec::new();
    for point in old
        .points
        .keys()
        .chain(new.points.keys())
        .collect::<BTreeSet<_>>()
    {
        let sides = [&old, &new].map(|side| side.points.get(point).cloned());
        if sides[0] != sides[1] {
            let [before, after] = sides;
            found.push((vec![*point], before, after));
        }
    }
    for sequence in old
        .sequences
        .keys()
        .chain(new.sequences.keys())
        .collect::<BTreeSet<_>>()
    {
        let sides = [&old, &new].map(|side| {
            side.sequences.get(sequence).map(|name| {
                name.clone()
                    .unwrap_or_else(|| "its base's glyph".to_owned())
            })
        });
        if sides[0] != sides[1] {
            let [before, after] = sides;
            found.push((vec![sequence.0, sequence.1], before, after));
        }
    }
    let mut units = Vec::with_capacity(found.len());
    for (text, before, after) in found {
        let named = point_text(&text);
        let (kind, sentence) = match (&before, &after) {
            (None, Some(new)) => (
                "added",
                format!("{named} is in the font, as {new}, where the accepted build lacks it"),
            ),
            (Some(old), None) => (
                "removed",
                format!("{named}, {old} in the accepted build, is not in the font"),
            ),
            _ => (
                "changed",
                format!(
                    "{named} is {}, where the accepted build has {}",
                    after.as_deref().unwrap_or("none"),
                    before.as_deref().unwrap_or("none")
                ),
            ),
        };
        let shown = Shown {
            what: format!("at {named}"),
            old: before.unwrap_or_else(|| "none".to_owned()),
            new: after.unwrap_or_else(|| "none".to_owned()),
            sentence,
            lead: text[0],
            texts: None,
            kerned: false,
        };
        let one_sided = kind != "changed";
        units.push(shown_unit(
            shown,
            universe.to_vec(),
            text,
            kind,
            "its code point alone",
            one_sided,
        ));
    }
    Ok(units)
}

/// The units of what a set that settles nothing does to a letter alone, or after a ZWNJ, in one font and not the other.
pub fn set_units(fonts: &Fonts, sets: &[String]) -> Result<Vec<Unit>, String> {
    let (old, new) = (fonts.characters(0)?, fonts.characters(1)?);
    let mut units = Vec::new();
    for set in sets {
        for &point in old
            .points
            .keys()
            .filter(|point| new.points.contains_key(point))
        {
            let mut listed: Vec<(Vec<u32>, Vec<u32>)> = Vec::new();
            for text in [vec![point], vec![ZWNJ, point]] {
                let on = fonts.shape(&text, set, false)?;
                let off = fonts.shape(&text, "default", false)?;
                if on[0].names == on[1].names
                    || (on[0].names == off[0].names && on[1].names == off[1].names)
                {
                    continue;
                }
                let drawn = [0, 1].map(|side| fonts.picture_digest(side, &on[side]));
                let [before, after] = drawn;
                if before? == after? {
                    continue;
                }
                let last = |run: &Run| run.names.last().copied().into_iter().collect::<Vec<u32>>();
                let glyphs = (last(&on[0]), last(&on[1]));
                // A ZWNJ that changes nothing about the letter's own glyphs is the letter alone again.
                if listed.contains(&glyphs) {
                    continue;
                }
                let name = |ids: &[u32]| {
                    ids.iter()
                        .map(|&id| fonts.name(id))
                        .collect::<Vec<_>>()
                        .join(" ")
                };
                let (before, after) = (name(&glyphs.0), name(&glyphs.1));
                listed.push(glyphs);
                let after_zwnj = if text.len() > 1 { " after a ZWNJ" } else { "" };
                units.push(shown_unit(
                    Shown {
                        what: format!("set {set} on {}", point_text(&text)),
                        old: before.clone(),
                        new: after.clone(),
                        sentence: format!(
                            "with {set} on, U+{point:04X}{after_zwnj} is {after}, where the accepted build has {before}"
                        ),
                        lead: point,
                        texts: None,
                        kerned: false,
                    },
                    vec![set.clone()],
                    text,
                    "changed",
                    "its code point alone under the set",
                    false,
                ));
            }
        }
    }
    Ok(units)
}

/// A pair's placement in one font: each glyph's x offset, y offset and advance less its own.
type Placement = Vec<(i64, i64, i64)>;

/// What a probe of many short texts found: its units, the glyphs each text that differs holds in either font, and the pairs of glyphs side by side in one.
#[derive(Default)]
pub struct Probed {
    pub units: Vec<Unit>,
    pub groups: Vec<HashSet<String>>,
    pub pairs: GlyphPairs,
}

impl Probed {
    /// Notes a text that differs: the glyphs of its runs, and the ones its code points have.
    fn note(&mut self, fonts: &Fonts, runs: &[Run; 2], mapped: &[Vec<&String>; 2]) {
        let names = |run: &Run| -> Vec<String> {
            let names = run.names.iter().map(|&id| fonts.name(id).to_owned());
            names.collect()
        };
        let held = runs.each_ref().map(names);
        for pair in held.iter().flat_map(|names| names.windows(2)) {
            let after = self.pairs.entry(pair[0].clone()).or_default();
            after.insert(pair[1].clone());
        }
        let mapped = mapped.iter().flatten().map(|name| (*name).clone());
        self.groups
            .push(held.into_iter().flatten().chain(mapped).collect());
    }
}

/// The units of the pairs outside Quikscript that a directly applied rule places or composes differently.
pub fn pair_units(fonts: &Fonts, rest: &Rest<'_>, universe: &[String]) -> Result<Probed, String> {
    let mut found = Probed::default();
    if !rest.direct_rules_moved() {
        return Ok(found);
    }
    let (old, new) = (fonts.characters(0)?, fonts.characters(1)?);
    let points: Vec<u32> = old
        .points
        .keys()
        .filter(|point| new.points.contains_key(point) && !is_letter(**point))
        .copied()
        .collect();
    let mut moved: BTreeMap<[Placement; 2], Vec<Text>> = BTreeMap::new();
    let mut recomposed: Vec<(Text, [String; 2])> = Vec::new();
    for &lead in &points {
        for &follow in &points {
            let text = vec![lead, follow];
            let runs = fonts.shape(&text, "default", true)?;
            let mapped = [&old, &new].map(|side| vec![&side.points[&lead], &side.points[&follow]]);
            let names = runs.each_ref().map(|run| {
                let names = run.names.iter().map(|&id| fonts.name(id));
                names.collect::<Vec<_>>()
            });
            let plain = |side: usize| names[side].iter().eq(mapped[side].iter());
            let placed = [0, 1].map(|side| fonts.placement(side, &runs[side]));
            let [before, after] = placed;
            let placed = [before?, after?];
            if names[0] != names[1] && !(plain(0) && plain(1)) {
                recomposed.push((text, names.map(|names| names.join(" "))));
            } else if placed[0] != placed[1] {
                moved.entry(placed).or_default().push(text);
            } else {
                continue;
            }
            found.note(fonts, &runs, &mapped);
        }
    }
    let by = "every pair of characters outside Quikscript, shaped with kerning on";
    for (placed, pairs) in moved {
        let [before, after] = placed.each_ref().map(placement_text);
        found.units.extend(
            Difference {
                what: "pairs",
                noun: "pair",
                which: " outside Quikscript",
                how: "placed differently",
                before: &before,
                after: &after,
                kerned: true,
                by,
            }
            .units(&pairs, universe),
        );
    }
    found
        .units
        .extend(composed_units(&recomposed, by, universe));
    Ok(found)
}

/// The units of what a `calt` rule outside the letters' settling, such as the namer dot's, does to a character in one font and not the other. Every text of three characters around each character such a changed rule names is shaped, and one whose middle character gives other glyphs is a text of the difference, whatever the letters beside it do.
pub fn context_units(
    fonts: &Fonts,
    rest: &Rest<'_>,
    universe: &[String],
) -> Result<Probed, String> {
    let mut found = Probed::default();
    let changed = rest.changed_inputs();
    if changed.is_empty() {
        return Ok(found);
    }
    let (old, new) = (fonts.characters(0)?, fonts.characters(1)?);
    let points: Vec<u32> = old
        .points
        .keys()
        .filter(|point| new.points.contains_key(point))
        .copied()
        .collect();
    let middles: Vec<u32> = points
        .iter()
        .filter(|point| !is_letter(**point))
        .filter(|point| {
            [&old, &new]
                .iter()
                .any(|side| changed.contains(&side.points[*point]))
        })
        .copied()
        .collect();
    let mut moved: BTreeMap<[String; 2], Vec<Text>> = BTreeMap::new();
    for &middle in &middles {
        for &lead in &points {
            for &follow in &points {
                let text = vec![lead, middle, follow];
                let runs = fonts.shape(&text, "default", false)?;
                let given = runs.each_ref().map(|run| {
                    let names = run.names.iter().zip(&run.clusters);
                    let names = names.filter(|(_, cluster)| **cluster == 1);
                    let names: Vec<&str> = names.map(|(&id, _)| fonts.name(id)).collect();
                    names.join(" ")
                });
                if given[0] == given[1] {
                    continue;
                }
                let mapped = [&old, &new].map(|side| {
                    let points = text.iter().map(|point| &side.points[point]);
                    points.collect::<Vec<_>>()
                });
                found.note(fonts, &runs, &mapped);
                moved.entry(given).or_default().push(text);
            }
        }
    }
    for ([before, after], texts) in moved {
        found.units.extend(
            Difference {
                what: "contexts",
                noun: "text",
                which: " of three characters",
                how: "drawn differently in the middle",
                before: &before,
                after: &after,
                kerned: false,
                by: "every character before and after the ones a changed rule draws otherwise",
            }
            .units(&texts, universe),
        );
    }
    Ok(found)
}

/// The texts of one difference that its units show, as the module doc's **Pairs** paragraph orders them.
fn sampled(texts: &[Text]) -> Vec<Text> {
    let plain = |point: &u32| char::from_u32(*point).is_some_and(char::is_alphanumeric);
    let mut ordered: Vec<&Text> = texts.iter().collect();
    ordered.sort_by_key(|text| (!text.iter().all(plain), *text));
    let mut seen: HashSet<(usize, u32)> = HashSet::new();
    let mut sample = Vec::new();
    for text in ordered {
        let mut fresh = false;
        for (place, &point) in text.iter().enumerate() {
            fresh |= seen.insert((place, point));
        }
        if fresh {
            sample.push(text.clone());
        }
    }
    sample.truncate(PAIRS_A_UNIT * UNITS_A_DIFFERENCE);
    sample
}

/// A distance as a line or a sentence says it, in pixels.
fn pixels(value: i64) -> String {
    if value % PIXEL == 0 {
        format!("{:+}", value / PIXEL)
    } else {
        format!("{:+.2}", value as f64 / PIXEL as f64)
    }
}

/// A placement as a sentence says it.
fn placement_text(placement: &Placement) -> String {
    let mut said = Vec::new();
    for (at, &(x, y, advance)) in placement.iter().enumerate() {
        let which = ["the first", "the second"]
            .get(at)
            .copied()
            .unwrap_or("another");
        for (value, what) in [(x, "x offset"), (y, "y offset"), (advance, "advance")] {
            if value != 0 {
                said.push(format!("{which}'s {what} {}", pixels(value)));
            }
        }
    }
    if said.is_empty() {
        "unadjusted".to_owned()
    } else {
        said.join(", ")
    }
}

/// A text as a unit's row key and explain panel write it.
fn joined_points(text: &Text) -> String {
    let points = text.iter().map(|point| format!("{point:04X}"));
    format!("U+{}", points.collect::<Vec<_>>().join("+"))
}

/// The texts of `chunk` with a space between, as one unit's text.
fn chunk_text(chunk: &[Text]) -> Text {
    chunk.join(&0x20)
}

/// How a sentence says which of a difference's units it is of.
fn of_the_units(at: usize, count: usize, held: usize, noun: &str) -> String {
    format!(
        "This is unit {} of the {count} that show them, with {held} of the {noun}s, and its verdict is for them all",
        at + 1
    )
}

/// One difference between the fonts over many short texts, as its units say it.
struct Difference<'d> {
    what: &'d str,
    noun: &'d str,
    which: &'d str,
    how: &'d str,
    before: &'d str,
    after: &'d str,
    kerned: bool,
    by: &'d str,
}

impl Difference<'_> {
    /// The units of the texts of the difference, none for no texts.
    fn units(&self, texts: &[Text], universe: &[String]) -> Vec<Unit> {
        let spelled = |texts: &[Text]| -> String {
            let texts = texts.iter().map(joined_points);
            texts.collect::<Vec<_>>().join(" ")
        };
        let sample = sampled(texts);
        let count = sample.len().div_ceil(PAIRS_A_UNIT);
        let mut units = Vec::with_capacity(count);
        for (at, chunk) in sample.chunks(PAIRS_A_UNIT).enumerate() {
            units.push(shown_unit(
                Shown {
                    what: format!("{} {}", self.what, spelled(chunk)),
                    old: self.before.to_owned(),
                    new: self.after.to_owned(),
                    sentence: format!(
                        "{}{} {} {}: {}, where the accepted build has {}. {}",
                        counted(texts.len(), self.noun),
                        self.which,
                        if texts.len() == 1 { "is" } else { "are" },
                        self.how,
                        self.after,
                        self.before,
                        of_the_units(at, count, chunk.len(), self.noun)
                    ),
                    lead: chunk[0][0],
                    texts: Some(spelled(texts)),
                    kerned: self.kerned,
                },
                universe.to_vec(),
                chunk_text(chunk),
                "changed",
                self.by,
                true,
            ));
        }
        units
    }
}

/// The units of the pairs either font composes, each with the glyphs it is in both, none for no pairs.
fn composed_units(pairs: &[(Text, [String; 2])], by: &str, universe: &[String]) -> Vec<Unit> {
    let glyphs: HashMap<&Text, &[String; 2]> =
        pairs.iter().map(|(text, names)| (text, names)).collect();
    let texts: Vec<Text> = pairs.iter().map(|(text, _)| text.clone()).collect();
    let every: Vec<String> = pairs
        .iter()
        .map(|(text, [old, new])| format!("{} {old} -> {new}", joined_points(text)))
        .collect();
    let every = every.join(", ");
    let sample = sampled(&texts);
    let count = sample.len().div_ceil(PAIRS_A_UNIT);
    let mut units = Vec::with_capacity(count);
    for (at, chunk) in sample.chunks(PAIRS_A_UNIT).enumerate() {
        let side = |side: usize| {
            let names = chunk.iter().map(|text| glyphs[text][side].as_str());
            names.collect::<Vec<_>>().join(", ")
        };
        let became: Vec<String> = chunk
            .iter()
            .map(|text| {
                let [old, new] = glyphs[text];
                let named = joined_points(text);
                format!("{named} is {new}, where the accepted build has {old}")
            })
            .collect();
        let named: Vec<String> = chunk.iter().map(joined_points).collect();
        units.push(shown_unit(
            Shown {
                what: format!("pairs {}", named.join(" ")),
                old: side(0),
                new: side(1),
                sentence: format!(
                    "{} outside Quikscript {} composed differently: {}. {}",
                    counted(pairs.len(), "pair"),
                    if pairs.len() == 1 { "is" } else { "are" },
                    became.join("; "),
                    of_the_units(at, count, chunk.len(), "pair")
                ),
                lead: chunk[0][0],
                texts: Some(every.clone()),
                kerned: true,
            },
            universe.to_vec(),
            chunk_text(chunk),
            "changed",
            by,
            true,
        ));
    }
    units
}

#[cfg(test)]
mod tests {
    use super::*;

    fn names(spelled: &str) -> Vec<String> {
        spelled.split_whitespace().map(str::to_owned).collect()
    }

    fn feature(flag: &str, pairs: Vec<Pairs>) -> Feature {
        // The digest tells one lookup from another, as the reader's does.
        let digest = format!("{flag} {pairs:?}");
        Feature {
            lookups: vec![Lookup {
                flag: flag.to_owned(),
                digest,
                contextual: None,
                rules: Rc::default(),
                pairs: Rc::new(pairs),
            }],
            label: String::new(),
        }
    }

    /// A subtable of glyph pairs: each first glyph with its second glyphs' values.
    fn glyph_pairs(rows: &[(&str, &[(&str, &str)])]) -> Pairs {
        let mut found = Pairs::default();
        for (at, (first, seconds)) in rows.iter().enumerate() {
            found.firsts.insert((*first).to_owned(), at);
            found.rows.push(Row {
                seconds: Rc::new(
                    seconds
                        .iter()
                        .enumerate()
                        .map(|(at, (name, _))| ((*name).to_owned(), at))
                        .collect(),
                ),
                values: seconds
                    .iter()
                    .map(|(_, value)| (*value).to_owned())
                    .collect(),
                others: None,
            });
        }
        found
    }

    /// A subtable of one class of first glyphs before one class of second glyphs.
    fn class_pair(firsts: &str, seconds: &str, value: &str) -> Pairs {
        Pairs {
            firsts: names(firsts).into_iter().map(|name| (name, 0)).collect(),
            rows: vec![Row {
                seconds: Rc::new(names(seconds).into_iter().map(|name| (name, 1)).collect()),
                values: vec!["nothing".to_owned(), value.to_owned()],
                others: Some(0),
            }],
        }
    }

    /// Pairs are compared by what moves them, so classes written as glyph pairs are no change; a covered first glyph's row ends the lookup, so what stands behind it moves nothing.
    #[test]
    fn a_pair_is_compared_by_what_moves_it_and_not_by_what_holds_it() {
        let both: HashSet<String> = names("a b f j").into_iter().collect();
        let classes = feature("flag 0", vec![class_pair("f j", "a b", "advance -50")]);
        let glyphs = feature(
            "flag 0",
            vec![glyph_pairs(&[
                ("f", &[("a", "advance -50"), ("b", "advance -50")]),
                ("j", &[("b", "advance -50"), ("a", "advance -50")]),
            ])],
        );
        assert_eq!(pair_changes(&classes, &glyphs, &both), []);
        let hidden = feature(
            "flag 0",
            vec![
                class_pair("f j", "a b", "advance -50"),
                class_pair("f", "j", "advance -9"),
            ],
        );
        assert_eq!(pair_changes(&classes, &hidden, &both), []);
        let first = feature(
            "flag 0",
            vec![
                glyph_pairs(&[("f", &[("a", "nothing")])]),
                class_pair("f j", "a b", "advance -50"),
            ],
        );
        assert_eq!(
            pair_changes(&classes, &first, &both),
            [PairChange {
                old: "advance -50".to_owned(),
                new: "no kerning".to_owned(),
                firsts: names("f"),
                seconds: names("a"),
            }]
        );
        let flagged = feature("flag 8", vec![class_pair("f j", "a b", "advance -50")]);
        let changes = pair_changes(&classes, &flagged, &both);
        assert_eq!(
            unshown_pairs(&changes, &GlyphPairs::new()),
            (
                4,
                vec![
                    "f, j before a, b, advance -50 -> advance -50 (under lookup flag 8)".to_owned()
                ]
            )
        );
    }

    /// The glyph pairs a unit shows are left out one by one.
    #[test]
    fn a_line_names_the_pairs_no_unit_shows() {
        let changes = [PairChange {
            old: "no kerning".to_owned(),
            new: "advance -50".to_owned(),
            firsts: names("a b c"),
            seconds: names("j k"),
        }];
        let shown = |pairs: &[(&str, &str)]| -> GlyphPairs {
            pairs
                .iter()
                .map(|(first, seconds)| ((*first).to_owned(), names(seconds).into_iter().collect()))
                .collect()
        };
        let said = |pairs: &[(&str, &str)]| unshown_pairs(&changes, &shown(pairs));
        assert_eq!(
            said(&[("a", "j k"), ("b", "j k"), ("c", "k j")]),
            (0, vec![])
        );
        assert_eq!(
            said(&[("a", "j k"), ("b", "k")]),
            (
                3,
                vec![
                    "b before j, no kerning -> advance -50".to_owned(),
                    "c before j, k, no kerning -> advance -50".to_owned()
                ]
            )
        );
    }

    /// A line says that the letters are among the glyphs, which come after others in name order, and which letters where they are few.
    #[test]
    fn a_line_says_which_letters_its_pairs_hold() {
        let of = |spelled: &str| {
            let names = names(spelled);
            few_of_a_pair(&names.iter().map(String::as_str).collect::<Vec<_>>())
        };
        assert_eq!(of("U.narrow a b qsTea"), "qsTea, U.narrow, a, b");
        let tea = "qsTea qsTea.full qsTea.half.en-y5 qsTea.noentry qsTea_qsOy";
        assert_eq!(of(tea), "5 glyphs of qsTea");
        assert_eq!(of(&format!("a {tea} b")), "5 glyphs of qsTea, a, b");
        assert_eq!(
            of("a b c d e qsBay qsDay qsMay qsPea qsTea"),
            "5 glyphs of 5 Quikscript letters, a, b, c, d and 1 more"
        );
    }

    /// A difference's units show the texts that bring a character to a place none before them has it in, and no more than fill three units.
    #[test]
    fn a_differences_units_show_a_sample_of_its_texts() {
        let grid = |leads: u32, follows: u32| -> Vec<Text> {
            (0..leads)
                .flat_map(|lead| (0..follows).map(move |follow| vec![0x61 + lead, 0x41 + follow]))
                .collect()
        };
        assert_eq!(
            sampled(&grid(3, 3)),
            [
                vec![0x61, 0x41],
                vec![0x61, 0x42],
                vec![0x61, 0x43],
                vec![0x62, 0x41],
                vec![0x63, 0x41]
            ]
        );
        assert_eq!(
            sampled(&grid(26, 26)).len(),
            PAIRS_A_UNIT * UNITS_A_DIFFERENCE
        );
        // Letters and digits come before the rest.
        assert_eq!(
            sampled(&[vec![0x21, 0x61], vec![0x62, 0x61]])[0],
            [0x62, 0x61]
        );
    }
}
