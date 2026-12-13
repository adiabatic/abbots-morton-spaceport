//! The font reader read-back ([`crate::readback`]) parses a compiled font with: a thin adapter over read-fonts, which reads the table directory and the GSUB and GPOS tables, into the decoded tables read-back compares with the plan, and by hand the cmap, the metrics and `OS/2`'s `usMaxContext`; [`crate::cff`] reads the glyph order and the outlines. It shares nothing with the font compile, so read-back stays an independent check of what the compile wrote.
//!
//! read-fonts reads a table's fixed header when it reads the table and any other field when asked for it, a field past the table's data as 0 and an array past it as empty, where fontTools, which read-back in Python reads through, reads a GSUB or GPOS table whole and fails on any part past its data. So the adapter holds every table it reads whole ([`whole`]), refuses an offset it follows when it is NULL where fontTools reads no table and read-back then fails on it, and checks the format word of a subtable type of one format, which read-fonts does not read. The cmap, `maxp`, `hhea`, `hmtx` and `OS/2` are read by hand, as fontTools reads them and none of read-fonts' readers do: a cmap subtable bounded by its `length`, a subtable of length 0 skipped, the subtable a later encoding record shares decoded, and the four other tables at the lengths their versions give.
//!
//! Where read-back's messages and counts can tell two readings apart, the adapter reads as fontTools does:
//!
//! - a glyph id past the glyph order, where a table names one glyph by id, is named `glyph` and its five-digit id (`glyph01234`), as `TTFont.getGlyphName` names it;
//! - a format-2 coverage's ranges are taken in the order of their start coverage indices, so a coverage's glyphs keep the order that pairs them with a subtable's records;
//! - a ClassDef leaves out class 0, and a mapping keeps, for a key given twice, its first place and its last value ([`keep_last`]: a ClassDef, a single substitution, the ligature and alternate sets, the format-14 sequences);
//! - a substitution's NULL coverage offset is read as a coverage of no glyph, and a NULL anchor, rule set, language system, mark, base, ligature or mark2 array or ligature attachment offset as no table; a coverage or ClassDef of a format fontTools does not know covers or classes no glyph, and an anchor of one in a mark attachment's arrays, which read-back never asks for, is left alone;
//! - a table the directory lists twice is read from its last entry; a table read-back reads is refused when it lies past the end of the file, and one it does not read is left alone;
//! - the cmap read-back reads characters through is the first subtable of the first (platform, encoding) pair of `TTFont.getBestCmap`'s order the font holds; a character mapped to glyph 0 is left out; a format-4 subtable's arrays are the words its `length` holds, its last segment is not read, a segment that ends before it starts maps nothing, and an index before its glyph index array's start counts back from the array's end; a subtable whose offset an earlier record names takes the earlier subtable's mapping, which is decoded then, the earlier subtable found by the earlier record's index among the subtables kept; the format-14 sequences are merged in the order fontTools files their selectors;
//! - `hhea`'s count of long metrics is cut to `maxp`'s glyph count.
//!
//! Nothing is expanded past what a font of its glyph count can hold, and what fontTools fails on or no writer of these fonts produces is refused with a message naming it rather than read part way:
//!
//! - a font that is not a CFF-flavored sfnt (`OTTO`), and a table or offset past the end of its data;
//! - a GSUB or GPOS table of another major version, of minor version 2 or more, or of minor version 1 with a FeatureVariations offset; a lookup type the specification does not define; GSUB lookups of type 2 (multiple), 5 (contextual) and 8 (reverse chaining) and GPOS lookups of type 7 (contextual); an extension lookup that wraps another extension; a subtable of a format the specification does not define, which fontTools reads no field of and read-back then fails on or reports, and an anchor of one in a cursive attachment, which read-back fails on;
//! - an array past the end of its GSUB or GPOS table, which fontTools reads cut short at the table's end when an even number of bytes remains (and fails on otherwise), and a record or field past it, which fontTools fails on;
//! - a coverage or ClassDef range that ends before it starts or past the glyph order, a coverage of more glyphs than the font holds, a ClassDef that classes more glyphs than the font holds or gives a class past the glyph count, and a format-2 pair adjustment whose class counts pass what its ClassDefs define;
//! - a chained-context rule or format-3 subtable of no input glyph, a ligature of no component, a NULL offset where the format holds a table and fontTools fails on none (a script, feature, lookup, subtable, extension, coverage other than a substitution's, ClassDef, rule, ligature or alternate set, ligature or pair set), and a set or record count that differs from the coverage it pairs with (a format-2 single substitution's, a ligature or alternate subtable's, a format-1 chained-context subtable's);
//! - a ValueRecord with a device or variation-index field or a bit past the eight fields, an anchor of format 3 with a device or variation-index offset;
//! - a cmap subtable whose header lies past the cmap or whose `length` is not what its data holds (past the cmap's end, for formats 0, 2, 4 and 6; not its groups', for 12 and 13); a format-4 subtable with segments that overlap; a format-12 group that ends before it starts or past U+10FFFF or overlaps the group before it; a mapping to a glyph past the glyph order; two format-14 records of one offset; a best cmap of a format other than 4, 12 or 14;
//! - a `maxp` or `hhea` of a length fontTools does not read, an `hhea` that counts no long metric, an `hmtx` shorter than its metrics, and an `OS/2` table of a version before 2 or after 5 or shorter than its version.

use std::hash::Hash;

use ams_kernel::hash::HashMap;
use read_fonts::tables::gpos::{
    AnchorTable, BaseArray, CursivePosFormat1, LigatureArray, LigatureAttach, Mark2Array,
    MarkArray, MarkBasePosFormat1, MarkLigPosFormat1, MarkMarkPosFormat1, PairPos, PairSet,
    SinglePos, ValueFormat, ValueRecord,
};
use read_fonts::tables::gsub::{
    AlternateSet, AlternateSubstFormat1, Ligature as GsubLigature, LigatureSet,
    LigatureSubstFormat1, SingleSubst,
};
use read_fonts::tables::layout::{
    ChainedClassSequenceRule, ChainedClassSequenceRuleSet, ChainedSequenceContext,
    ChainedSequenceRule, ChainedSequenceRuleSet, ClassDef as RawClassDef, CoverageTable,
    Feature as RawFeature, FeatureList, FeatureParams, LangSys as RawLangSys, Lookup as RawLookup,
    LookupList, Script as RawScript, ScriptList, SequenceLookupRecord,
};
use read_fonts::types::{BigEndian, GlyphId16, Nullable, Offset16, Tag};
use read_fonts::{FontData, FontRead, FontRef, MinByteRange, ReadError};

/// A glyph: an index into [`Glyphs`]' names. The glyphs of the font's glyph order come first, each at its glyph id; then every other name read-back meets, a glyph id past the order or a name the plan holds, in the order it is met.
pub type Sym = u32;

/// The glyph names read-back meets, interned, with the font's glyph order first.
#[derive(Clone, Debug, Default)]
pub struct Glyphs {
    names: Vec<String>,
    index: HashMap<String, Sym>,
    order: usize,
}

impl Glyphs {
    /// The glyph order, refused when it names a glyph twice, which fontTools would read as one glyph.
    pub fn new(order: Vec<String>) -> Result<Self, String> {
        let mut glyphs = Self {
            names: Vec::with_capacity(order.len()),
            index: HashMap::default(),
            order: order.len(),
        };
        for name in order {
            let sym = glyphs.next_symbol();
            if glyphs.index.insert(name.clone(), sym).is_some() {
                return Err(format!(
                    "the glyph order names {name} twice, which no font compile writes"
                ));
            }
            glyphs.names.push(name);
        }
        Ok(glyphs)
    }

    fn next_symbol(&self) -> Sym {
        Sym::try_from(self.names.len()).expect("fewer than 2^32 glyph names")
    }

    /// How many glyphs the glyph order holds.
    pub fn order_len(&self) -> usize {
        self.order
    }

    /// The glyph a glyph id names: its glyph in the order, or `glyph%05d` past it.
    pub fn gid(&mut self, gid: u32) -> Sym {
        if usize::try_from(gid).is_ok_and(|at| at < self.order) {
            return gid;
        }
        self.intern(&format!("glyph{gid:05}"))
    }

    fn gid16(&mut self, gid: BigEndian<GlyphId16>) -> Sym {
        self.gid(u32::from(gid.get().to_u16()))
    }

    /// The glyph a name names, interned when no glyph has it.
    pub fn intern(&mut self, name: &str) -> Sym {
        if let Some(&sym) = self.index.get(name) {
            return sym;
        }
        let sym = self.next_symbol();
        self.index.insert(name.to_owned(), sym);
        self.names.push(name.to_owned());
        sym
    }

    /// The glyph a name names, if read-back has met it.
    pub fn find(&self, name: &str) -> Option<Sym> {
        self.index.get(name).copied()
    }

    pub fn name(&self, sym: Sym) -> &str {
        &self.names[sym as usize]
    }

    /// Each glyph's place in the names' code point order, which is how read-back's messages sort glyphs.
    pub fn ranks(&self) -> Vec<u32> {
        let mut order: Vec<u32> = (0..self.next_symbol()).collect();
        order.sort_unstable_by(|one, other| self.name(*one).cmp(self.name(*other)));
        let mut ranks = vec![0; order.len()];
        for (rank, sym) in order.into_iter().enumerate() {
            ranks[sym as usize] = u32::try_from(rank).expect("fewer than 2^32 glyph names");
        }
        ranks
    }
}

/// A mapping with a Python dict's semantics: a key given twice keeps its first place and its last value.
pub fn keep_last<K: Clone + Eq + Hash, V>(pairs: impl IntoIterator<Item = (K, V)>) -> Vec<(K, V)> {
    let mut place: HashMap<K, usize> = HashMap::default();
    let mut kept: Vec<(K, V)> = Vec::new();
    for (key, value) in pairs {
        if let Some(&at) = place.get(&key) {
            kept[at].1 = value;
        } else {
            place.insert(key.clone(), kept.len());
            kept.push((key, value));
        }
    }
    kept
}

/// A read error in `what`, as a refusal.
fn read(what: &str) -> impl Fn(ReadError) -> String + '_ {
    move |error| format!("{what} does not read: {error}")
}

/// A tag as fontTools reads it: its four bytes, each a Latin-1 character.
pub fn tag_text(tag: [u8; 4]) -> String {
    tag.iter().map(|byte| char::from(*byte)).collect()
}

/// A font's table directory.
pub struct Sfnt<'a> {
    data: &'a [u8],
    records: Vec<([u8; 4], u32, u32)>,
}

impl<'a> Sfnt<'a> {
    pub fn parse(data: &'a [u8]) -> Result<Self, String> {
        let font = FontRef::new(data).map_err(read("its table directory"))?;
        if font.table_directory().sfnt_version() != u32::from_be_bytes(*b"OTTO") {
            return Err(
                "it is not a CFF-flavored OpenType font (its sfnt version is not OTTO), the only kind the font compile writes"
                    .to_owned(),
            );
        }
        let records = font
            .table_directory()
            .table_records()
            .iter()
            .map(|record| (record.tag().to_be_bytes(), record.offset(), record.length()))
            .collect();
        Ok(Self { data, records })
    }

    /// The bytes of the table `tag` names, read from its last directory entry, or none when the font holds none; refused when it lies past the end of the file.
    pub fn table(&self, tag: &[u8; 4]) -> Result<Option<&'a [u8]>, String> {
        let Some(&(_, offset, length)) = self.records.iter().rev().find(|(held, _, _)| held == tag)
        else {
            return Ok(None);
        };
        let start = usize::try_from(offset).expect("u32 fits usize");
        let end = start.checked_add(usize::try_from(length).expect("u32 fits usize"));
        end.and_then(|end| self.data.get(start..end))
            .map(Some)
            .ok_or_else(|| format!("its {} table lies past the end of the file", tag_text(*tag)))
    }

    /// The bytes of a table read-back needs, refused when absent.
    pub fn required(&self, tag: &[u8; 4]) -> Result<&'a [u8], String> {
        self.table(tag)?
            .ok_or_else(|| format!("it has no {} table", tag_text(*tag)))
    }
}

/// Which layout table a [`Layout`] is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Table {
    Gsub,
    Gpos,
}

impl Table {
    pub fn name(self) -> &'static str {
        match self {
            Table::Gsub => "GSUB",
            Table::Gpos => "GPOS",
        }
    }
}

/// A decoded GSUB or GPOS table.
#[derive(Debug)]
pub struct Layout {
    pub scripts: Vec<Script>,
    pub features: Vec<Feature>,
    pub lookups: Vec<Lookup>,
}

#[derive(Debug)]
pub struct Script {
    pub tag: String,
    pub default: Option<LangSys>,
    pub lang_sys_count: u16,
}

#[derive(Debug)]
pub struct LangSys {
    pub required: u16,
    pub features: Vec<u16>,
}

#[derive(Debug)]
pub struct Feature {
    pub tag: String,
    pub lookups: Vec<u16>,
}

#[derive(Debug)]
pub struct Lookup {
    /// The LookupType the lookup declares: an extension lookup's is the extension type, 7 in GSUB and 9 in GPOS.
    pub kind: u16,
    pub flag: u16,
    /// The mark filtering set, read when the flag asks for one.
    pub mark_filtering_set: Option<u16>,
    /// The subtables, an extension lookup's unwrapped.
    pub subtables: Vec<Subtable>,
}

/// A substitution or positioning record of a contextual rule: (sequence index, lookup index).
pub type Record = (u16, u16);

/// A ValueRecord's four placement and advance fields, any it does not hold read as 0.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Value {
    pub x_placement: i16,
    pub y_placement: i16,
    pub x_advance: i16,
    pub y_advance: i16,
}

impl Value {
    /// Whether the record moves its glyph: any of its four fields is not 0.
    pub fn moves(&self) -> bool {
        self.x_placement != 0 || self.y_placement != 0 || self.x_advance != 0 || self.y_advance != 0
    }
}

/// An anchor's coordinates.
pub type Anchor = (i16, i16);

/// A ClassDef as fontTools holds it: each glyph it gives a class other than 0, with the last class it gives.
#[derive(Clone, Debug, Default)]
pub struct ClassDef(pub Vec<(Sym, u16)>);

impl ClassDef {
    /// The highest class the ClassDef gives, 0 when it classes no glyph.
    pub fn top_class(&self) -> u16 {
        self.0.iter().map(|(_, class)| *class).max().unwrap_or(0)
    }
}

/// A chained-context rule of format 1 (`T` a glyph) or 2 (`T` a class): its backtrack nearest first, its input after the first, its lookahead, and its records.
#[derive(Clone, Debug)]
pub struct Rule<T> {
    pub backtrack: Vec<T>,
    pub input: Vec<T>,
    pub lookahead: Vec<T>,
    pub records: Vec<Record>,
}

/// A chained-context subtable, GSUB type 6 or GPOS type 8, in its own format.
#[derive(Debug)]
pub enum Chain {
    Glyphs {
        coverage: Vec<Sym>,
        sets: Vec<Option<Vec<Rule<Sym>>>>,
    },
    Classes {
        coverage: Vec<Sym>,
        backtrack: ClassDef,
        input: ClassDef,
        lookahead: ClassDef,
        sets: Vec<Option<Vec<Rule<u16>>>>,
    },
    Coverages {
        backtrack: Vec<Vec<Sym>>,
        input: Vec<Vec<Sym>>,
        lookahead: Vec<Vec<Sym>>,
        records: Vec<Record>,
    },
}

impl Chain {
    pub fn format(&self) -> u16 {
        match self {
            Chain::Glyphs { .. } => 1,
            Chain::Classes { .. } => 2,
            Chain::Coverages { .. } => 3,
        }
    }

    /// The lookup indices the subtable's rules invoke, in rule order.
    pub fn invoked(&self) -> Vec<u16> {
        match self {
            Chain::Glyphs { sets, .. } => sets
                .iter()
                .flatten()
                .flatten()
                .flat_map(|rule| rule.records.iter().map(|record| record.1))
                .collect(),
            Chain::Classes { sets, .. } => sets
                .iter()
                .flatten()
                .flatten()
                .flat_map(|rule| rule.records.iter().map(|record| record.1))
                .collect(),
            Chain::Coverages { records, .. } => records.iter().map(|record| record.1).collect(),
        }
    }
}

/// A pair record of a format-1 pair adjustment: the second glyph and the two values.
pub type PairRecord = (Sym, Option<Value>, Option<Value>);

/// A pair-adjustment subtable: per first glyph its pair records, or the two ClassDefs and the (first class, second class) pairs whose values move a glyph, which is all read-back reads of a class pair.
#[derive(Debug)]
pub enum Pair {
    Glyphs {
        coverage: Vec<Sym>,
        sets: Vec<Vec<PairRecord>>,
    },
    Classes {
        coverage: Vec<Sym>,
        first: ClassDef,
        second: ClassDef,
        moving: Vec<(u16, u16)>,
    },
}

/// Which mark attachment a [`Subtable::MarkPos`] is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MarkKind {
    Base,
    Ligature,
    Mark,
}

/// A ligature: its glyph and its components after the first.
#[derive(Clone, Debug)]
pub struct Ligature {
    pub glyph: Sym,
    pub components: Vec<Sym>,
}

/// A decoded subtable, an extension's unwrapped.
#[derive(Debug)]
pub enum Subtable {
    /// A single substitution's mapping in coverage order.
    SingleSubst(Vec<(Sym, Sym)>),
    AlternateSubst(Vec<(Sym, Vec<Sym>)>),
    /// Each first glyph with its ligatures in set order.
    LigatureSubst(Vec<(Sym, Vec<Ligature>)>),
    ChainSubst(Chain),
    SinglePos {
        format: u16,
        value_format: u16,
        coverage: Vec<Sym>,
        /// One value for format 1, one per record for format 2.
        values: Vec<Option<Value>>,
    },
    PairPos(Pair),
    CursivePos {
        coverage: Vec<Sym>,
        records: Vec<(Option<Anchor>, Option<Anchor>)>,
    },
    MarkPos {
        kind: MarkKind,
        marks: Vec<Sym>,
        bases: Vec<Sym>,
    },
    ChainPos(Chain),
}

impl Subtable {
    /// The fontTools class name of the subtable, which read-back's messages name it by.
    pub fn kind(&self) -> &'static str {
        match self {
            Subtable::SingleSubst(_) => "SingleSubst",
            Subtable::AlternateSubst(_) => "AlternateSubst",
            Subtable::LigatureSubst(_) => "LigatureSubst",
            Subtable::ChainSubst(_) => "ChainContextSubst",
            Subtable::SinglePos { .. } => "SinglePos",
            Subtable::PairPos(_) => "PairPos",
            Subtable::CursivePos { .. } => "CursivePos",
            Subtable::MarkPos { kind, .. } => match kind {
                MarkKind::Base => "MarkBasePos",
                MarkKind::Ligature => "MarkLigPos",
                MarkKind::Mark => "MarkMarkPos",
            },
            Subtable::ChainPos(_) => "ChainContextPos",
        }
    }

    /// The subtable's format as fontTools leaves it on the decoded subtable: none for the substitution subtables whose format fontTools drops once it has read them.
    pub fn format(&self) -> Option<u16> {
        match self {
            Subtable::SingleSubst(_) | Subtable::AlternateSubst(_) | Subtable::LigatureSubst(_) => {
                None
            }
            Subtable::ChainSubst(chain) | Subtable::ChainPos(chain) => Some(chain.format()),
            Subtable::SinglePos { format, .. } => Some(*format),
            Subtable::PairPos(Pair::Glyphs { .. }) => Some(1),
            Subtable::PairPos(Pair::Classes { .. }) => Some(2),
            Subtable::CursivePos { .. } | Subtable::MarkPos { .. } => Some(1),
        }
    }

    /// The chained-context subtable this is, in either table.
    pub fn chain(&self) -> Option<&Chain> {
        match self {
            Subtable::ChainSubst(chain) | Subtable::ChainPos(chain) => Some(chain),
            _ => None,
        }
    }
}

impl Lookup {
    /// The lookup indices its contextual rules invoke.
    pub fn invoked(&self) -> Vec<u16> {
        self.subtables
            .iter()
            .filter_map(Subtable::chain)
            .flat_map(Chain::invoked)
            .collect()
    }
}

fn unknown(what: &str, format: u16) -> String {
    format!("a {what} of format {format}, which the font compile does not write")
}

/// A format read-fonts reads only under its next-specification feature.
fn next_format(what: &str) -> String {
    format!("a {what} of a format past the specification's, which the font compile does not write")
}

/// Refuses a table any of whose fields or arrays lies past its data, which read-fonts reads as 0 or as an empty array and fontTools fails on.
fn whole<'a, T: MinByteRange<'a>>(table: T, what: &str) -> Result<T, String> {
    if table.min_table_bytes().len() != table.min_byte_range().len() {
        return Err(format!("{what} runs past the end of its data"));
    }
    Ok(table)
}

/// The table at the start of `data`, read whole.
fn read_whole<'a, T: FontRead<'a> + MinByteRange<'a>>(
    data: FontData<'a>,
    args: T::Args,
    what: &str,
) -> Result<T, String> {
    whole(T::read_with_args(data, args).map_err(read(what))?, what)
}

/// The data from `offset` on, refused when the offset is NULL, which fontTools reads as no table and then fails on, or lies past the data.
fn split<'a>(data: FontData<'a>, offset: u32, what: &str) -> Result<FontData<'a>, String> {
    if offset == 0 {
        return Err(format!(
            "{what} has a NULL offset where its format holds a table"
        ));
    }
    data.split_off(usize::try_from(offset).expect("u32 fits usize"))
        .ok_or_else(|| format!("{what} lies past the end of its table"))
}

/// The table `offset` names from the start of `data`, read whole, refused when the offset is NULL.
fn follow<'a, T: FontRead<'a> + MinByteRange<'a>>(
    data: FontData<'a>,
    offset: u32,
    args: T::Args,
    what: &str,
) -> Result<T, String> {
    read_whole(split(data, offset, what)?, args, what)
}

/// The table `offset` names from the start of `data`, read whole, or none when the offset is NULL, as fontTools reads one it then leaves alone.
fn nullable<'a, T: FontRead<'a> + MinByteRange<'a>>(
    data: FontData<'a>,
    offset: u32,
    args: T::Args,
    what: &str,
) -> Result<Option<T>, String> {
    if offset == 0 {
        return Ok(None);
    }
    follow(data, offset, args, what).map(Some)
}

/// Refuses a subtable of a single-format type whose format word is not 1: fontTools reads none of the fields of a format it does not know, and read-fonts reads format 1's whatever the word says.
fn format_one(data: FontData<'_>, what: &str) -> Result<(), String> {
    match data.read_at::<u16>(0).map_err(read(what))? {
        1 => Ok(()),
        format => Err(unknown(what, format)),
    }
}

/// The format word of the table at the start of `data`, for the tables fontTools reads as empty or leaves alone in a format it does not know.
fn format_word(data: FontData<'_>, what: &str) -> Result<u16, String> {
    data.read_at::<u16>(0).map_err(read(what))
}

/// The glyphs of the coverage table at the start of `data`, in coverage order, as the module docs say; one of a format fontTools does not know covers no glyph, as fontTools reads it.
fn coverage_at(data: FontData<'_>, glyphs: &mut Glyphs) -> Result<Vec<Sym>, String> {
    if !matches!(format_word(data, "a coverage table")?, 1 | 2) {
        return Ok(Vec::new());
    }
    match read_whole::<CoverageTable>(data, (), "a coverage table")? {
        CoverageTable::Format1(table) => Ok(table
            .glyph_array()
            .iter()
            .map(|gid| glyphs.gid16(*gid))
            .collect()),
        CoverageTable::Format2(table) => {
            let mut ranges: Vec<(u16, u16, u16)> = table
                .range_records()
                .iter()
                .map(|range| {
                    (
                        range.start_coverage_index(),
                        range.start_glyph_id().to_u16(),
                        range.end_glyph_id().to_u16(),
                    )
                })
                .collect();
            ranges.sort_by_key(|(start_index, _, _)| *start_index);
            let (order, mut total) = (glyphs.order_len(), 0usize);
            for &(_, start, end) in &ranges {
                if end < start {
                    return Err("a coverage range ends before it starts".to_owned());
                }
                if usize::from(end) >= order {
                    return Err(format!(
                        "a coverage range runs to glyph {end}, past the {order} glyphs of the font"
                    ));
                }
                total += usize::from(end - start) + 1;
                if total > order {
                    return Err(format!(
                        "a coverage covers more glyphs than the font's {order}"
                    ));
                }
            }
            Ok(ranges
                .into_iter()
                .flat_map(|(_, start, end)| start..=end)
                .map(u32::from)
                .collect())
        }
        _ => Err(next_format("coverage table")),
    }
}

/// The glyphs of the coverage table `offset` names from the start of `data`, refused when the offset is NULL.
fn coverage(data: FontData<'_>, offset: u32, glyphs: &mut Glyphs) -> Result<Vec<Sym>, String> {
    coverage_at(split(data, offset, "a coverage table")?, glyphs)
}

/// The glyphs of a substitution's coverage table, a NULL offset read as no glyph, as fontTools reads a substitution's.
fn substituted(data: FontData<'_>, offset: u32, glyphs: &mut Glyphs) -> Result<Vec<Sym>, String> {
    if offset == 0 {
        return Ok(Vec::new());
    }
    coverage(data, offset, glyphs)
}

/// The ClassDef at the start of `data` as fontTools holds it, as the module docs say; one of a format fontTools does not know classes no glyph, as fontTools reads it.
fn class_def_at(data: FontData<'_>, glyphs: &mut Glyphs) -> Result<ClassDef, String> {
    if !matches!(format_word(data, "a ClassDef")?, 1 | 2) {
        return Ok(ClassDef::default());
    }
    let order = glyphs.order_len();
    let past = |class: u16| -> Result<(), String> {
        if usize::from(class) > order {
            return Err(format!(
                "a ClassDef gives the class {class}, past the font's {order} glyphs"
            ));
        }
        Ok(())
    };
    let entries: Vec<(Sym, u16)> = match read_whole::<RawClassDef>(data, (), "a ClassDef")? {
        RawClassDef::Format1(table) => {
            let start = usize::from(table.start_glyph_id().to_u16());
            let values = table.class_value_array();
            if start + values.len() > order {
                return Err(format!("a ClassDef classes glyphs past the font's {order}"));
            }
            let mut entries = Vec::new();
            for (at, class) in values.iter().enumerate() {
                let class = class.get();
                past(class)?;
                if class != 0 {
                    entries.push((
                        u32::try_from(start + at).expect("a glyph id fits u32"),
                        class,
                    ));
                }
            }
            entries
        }
        RawClassDef::Format2(table) => {
            let mut entries = Vec::new();
            let mut total = 0usize;
            for range in table.class_range_records() {
                let (start, end, class) = (
                    range.start_glyph_id().to_u16(),
                    range.end_glyph_id().to_u16(),
                    range.class(),
                );
                if end < start {
                    return Err("a ClassDef range ends before it starts".to_owned());
                }
                if usize::from(end) >= order {
                    return Err(format!(
                        "a ClassDef range runs to glyph {end}, past the {order} glyphs of the font"
                    ));
                }
                past(class)?;
                total += usize::from(end - start) + 1;
                if total > order {
                    return Err(format!(
                        "a ClassDef classes more glyphs than the font's {order}"
                    ));
                }
                if class != 0 {
                    entries.extend((start..=end).map(|gid| (u32::from(gid), class)));
                }
            }
            entries
        }
        _ => return Err(next_format("ClassDef")),
    };
    Ok(ClassDef(keep_last(entries)))
}

/// The ClassDef `offset` names from the start of `data`, refused when the offset is NULL.
fn class_def(data: FontData<'_>, offset: u32, glyphs: &mut Glyphs) -> Result<ClassDef, String> {
    class_def_at(split(data, offset, "a ClassDef")?, glyphs)
}

fn records(found: &[SequenceLookupRecord]) -> Vec<Record> {
    found
        .iter()
        .map(|record| (record.sequence_index(), record.lookup_list_index()))
        .collect()
}

/// Refuses an input glyph count of 0, which fontTools reads as a count of -1.
fn input_count(count: u16) -> Result<(), String> {
    if count == 0 {
        return Err("a chained-context rule has no input glyph".to_owned());
    }
    Ok(())
}

/// A chained-context subtable of any of the three formats.
fn chain(data: FontData<'_>, glyphs: &mut Glyphs) -> Result<Chain, String> {
    match read_whole::<ChainedSequenceContext>(data, (), "a chained-context subtable")? {
        ChainedSequenceContext::Format1(table) => {
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.chained_seq_rule_set_offsets();
            if offsets.len() != covered.len() {
                return Err(format!(
                    "a format-1 chained-context subtable holds {} rule sets for its {} covered glyphs",
                    offsets.len(),
                    covered.len()
                ));
            }
            let mut sets = Vec::with_capacity(offsets.len());
            for offset in offsets {
                let Some(set) = nullable::<ChainedSequenceRuleSet>(
                    table.offset_data(),
                    offset.get().offset().to_u32(),
                    (),
                    "a chained-context rule set",
                )?
                else {
                    sets.push(None);
                    continue;
                };
                let mut rules = Vec::new();
                for offset in set.chained_seq_rule_offsets() {
                    let rule: ChainedSequenceRule = follow(
                        set.offset_data(),
                        offset.get().to_u32(),
                        (),
                        "a chained-context rule",
                    )?;
                    input_count(rule.input_glyph_count())?;
                    rules.push(Rule {
                        backtrack: rule
                            .backtrack_sequence()
                            .iter()
                            .map(|gid| glyphs.gid16(*gid))
                            .collect(),
                        input: rule
                            .input_sequence()
                            .iter()
                            .map(|gid| glyphs.gid16(*gid))
                            .collect(),
                        lookahead: rule
                            .lookahead_sequence()
                            .iter()
                            .map(|gid| glyphs.gid16(*gid))
                            .collect(),
                        records: records(rule.seq_lookup_records()),
                    });
                }
                sets.push(Some(rules));
            }
            Ok(Chain::Glyphs {
                coverage: covered,
                sets,
            })
        }
        ChainedSequenceContext::Format2(table) => {
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let mut defs = Vec::with_capacity(3);
            for offset in [
                table.backtrack_class_def_offset(),
                table.input_class_def_offset(),
                table.lookahead_class_def_offset(),
            ] {
                defs.push(class_def(table.offset_data(), offset.to_u32(), glyphs)?);
            }
            let mut sets = Vec::new();
            for offset in table.chained_class_seq_rule_set_offsets() {
                let Some(set) = nullable::<ChainedClassSequenceRuleSet>(
                    table.offset_data(),
                    offset.get().offset().to_u32(),
                    (),
                    "a chained-context class rule set",
                )?
                else {
                    sets.push(None);
                    continue;
                };
                let mut rules = Vec::new();
                for offset in set.chained_class_seq_rule_offsets() {
                    let rule: ChainedClassSequenceRule = follow(
                        set.offset_data(),
                        offset.get().to_u32(),
                        (),
                        "a chained-context class rule",
                    )?;
                    input_count(rule.input_glyph_count())?;
                    rules.push(Rule {
                        backtrack: rule
                            .backtrack_sequence()
                            .iter()
                            .map(|class| class.get())
                            .collect(),
                        input: rule
                            .input_sequence()
                            .iter()
                            .map(|class| class.get())
                            .collect(),
                        lookahead: rule
                            .lookahead_sequence()
                            .iter()
                            .map(|class| class.get())
                            .collect(),
                        records: records(rule.seq_lookup_records()),
                    });
                }
                sets.push(Some(rules));
            }
            let lookahead = defs.pop().expect("three ClassDefs");
            let input = defs.pop().expect("three ClassDefs");
            let backtrack = defs.pop().expect("three ClassDefs");
            Ok(Chain::Classes {
                coverage: covered,
                backtrack,
                input,
                lookahead,
                sets,
            })
        }
        ChainedSequenceContext::Format3(table) => {
            input_count(table.input_glyph_count())?;
            let data = table.offset_data();
            let mut side = |offsets: &[BigEndian<Offset16>]| -> Result<Vec<Vec<Sym>>, String> {
                offsets
                    .iter()
                    .map(|offset| coverage(data, offset.get().to_u32(), glyphs))
                    .collect()
            };
            let backtrack = side(table.backtrack_coverage_offsets())?;
            let input = side(table.input_coverage_offsets())?;
            let lookahead = side(table.lookahead_coverage_offsets())?;
            Ok(Chain::Coverages {
                backtrack,
                input,
                lookahead,
                records: records(table.seq_lookup_records()),
            })
        }
        _ => Err(next_format("chained-context subtable")),
    }
}

/// Refuses a ValueRecord format with a device or variation-index field or a bit past the eight fields.
fn value_format(format: ValueFormat) -> Result<u16, String> {
    let bits = format.bits();
    if bits > 0xFF || format.intersects(ValueFormat::ANY_DEVICE_OR_VARIDX) {
        return Err(format!(
            "a ValueRecord format 0x{bits:04X}, which holds a device or variation-index field or a bit past the eight fields, none of which the font compile writes"
        ));
    }
    Ok(bits)
}

/// A ValueRecord's fields, none when its format holds none, refused when the record lies past its table.
fn value(record: &ValueRecord<'_>) -> Result<Option<Value>, String> {
    if record.is_empty() {
        return Ok(None);
    }
    if record.bytes().is_none() {
        return Err("a ValueRecord lies past the end of its table".to_owned());
    }
    Ok(Some(Value {
        x_placement: record.x_placement().unwrap_or(0),
        y_placement: record.y_placement().unwrap_or(0),
        x_advance: record.x_advance().unwrap_or(0),
        y_advance: record.y_advance().unwrap_or(0),
    }))
}

/// The anchor `offset` names from the start of `data`, none when NULL, refused in format 3 with a device or variation-index offset.
fn anchor(data: FontData<'_>, offset: u32) -> Result<Option<Anchor>, String> {
    Ok(
        match nullable::<AnchorTable>(data, offset, (), "an anchor")? {
            None => None,
            Some(AnchorTable::Format1(table)) => Some((table.x_coordinate(), table.y_coordinate())),
            Some(AnchorTable::Format2(table)) => Some((table.x_coordinate(), table.y_coordinate())),
            Some(AnchorTable::Format3(table)) => {
                if !table.x_device_offset().is_null() || !table.y_device_offset().is_null() {
                    return Err("an anchor of format 3 with a device or variation-index table, which the font compile does not write".to_owned());
                }
                Some((table.x_coordinate(), table.y_coordinate()))
            }
        },
    )
}

/// Reads an anchor of a mark attachment's arrays, which read-back never asks for, as fontTools reads it: one of a format fontTools does not know is left alone.
fn array_anchor(data: FontData<'_>, offset: u32) -> Result<(), String> {
    if offset != 0
        && !matches!(
            format_word(split(data, offset, "an anchor")?, "an anchor")?,
            1..=3
        )
    {
        return Ok(());
    }
    anchor(data, offset).map(drop)
}

/// Reads every anchor of the mark array `offset` names, as fontTools reads them, for their bounds and formats; a NULL offset is read as no array, which read-back leaves alone.
fn mark_array(data: FontData<'_>, offset: u32) -> Result<(), String> {
    if let Some(array) = nullable::<MarkArray>(data, offset, (), "a mark array")? {
        for record in array.mark_records() {
            array_anchor(array.offset_data(), record.mark_anchor_offset().to_u32())?;
        }
    }
    Ok(())
}

/// Reads every anchor of a base, ligature-component or mark2 record, as fontTools reads them.
fn anchors(data: FontData<'_>, offsets: &[BigEndian<Nullable<Offset16>>]) -> Result<(), String> {
    for offset in offsets {
        array_anchor(data, offset.get().offset().to_u32())?;
    }
    Ok(())
}

fn unsupported(table: Table, kind: u16) -> String {
    let named = match (table, kind) {
        (Table::Gsub, 2) => " (multiple substitution)",
        (Table::Gsub, 5) | (Table::Gpos, 7) => " (contextual)",
        (Table::Gsub, 8) => " (reverse chaining)",
        _ => "",
    };
    format!(
        "a {} lookup of type {kind}{named}, which the font compile does not write and read-back does not read",
        table.name()
    )
}

/// One subtable of lookup type `kind` in `table`.
fn subtable(
    table: Table,
    kind: u16,
    data: FontData<'_>,
    glyphs: &mut Glyphs,
) -> Result<Subtable, String> {
    match (table, kind) {
        (Table::Gsub, 1) => match read_whole::<SingleSubst>(data, (), "a single substitution")? {
            SingleSubst::Format1(table) => {
                let covered = substituted(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let delta = i32::from(table.delta_glyph_id());
                let mut pairs = Vec::with_capacity(covered.len());
                for sym in covered {
                    let gid = gid_of(glyphs, sym);
                    let target = u32::try_from((gid + delta).rem_euclid(65536)).expect("mod 65536");
                    pairs.push((sym, glyphs.gid(target)));
                }
                Ok(Subtable::SingleSubst(keep_last(pairs)))
            }
            SingleSubst::Format2(table) => {
                let covered = substituted(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let substitutes = table.substitute_glyph_ids();
                if substitutes.len() != covered.len() {
                    return Err(format!(
                        "a format-2 single substitution holds {} substitutes for its {} covered glyphs",
                        substitutes.len(),
                        covered.len()
                    ));
                }
                let pairs: Vec<(Sym, Sym)> = covered
                    .into_iter()
                    .zip(substitutes.iter().map(|gid| glyphs.gid16(*gid)))
                    .collect();
                Ok(Subtable::SingleSubst(keep_last(pairs)))
            }
            _ => Err(next_format("single substitution")),
        },
        (Table::Gsub, 3) => {
            format_one(data, "alternate substitution")?;
            let table: AlternateSubstFormat1 = read_whole(data, (), "an alternate substitution")?;
            let covered = substituted(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            if usize::from(table.alternate_set_count()) != covered.len() {
                return Err(format!(
                    "an alternate substitution holds {} alternate sets for its {} covered glyphs",
                    table.alternate_set_count(),
                    covered.len()
                ));
            }
            let mut sets = Vec::with_capacity(covered.len());
            for (glyph, offset) in covered.into_iter().zip(table.alternate_set_offsets()) {
                let set: AlternateSet = follow(
                    table.offset_data(),
                    offset.get().to_u32(),
                    (),
                    "an alternate set",
                )?;
                sets.push((
                    glyph,
                    set.alternate_glyph_ids()
                        .iter()
                        .map(|gid| glyphs.gid16(*gid))
                        .collect(),
                ));
            }
            Ok(Subtable::AlternateSubst(keep_last(sets)))
        }
        (Table::Gsub, 4) => {
            format_one(data, "ligature substitution")?;
            let table: LigatureSubstFormat1 = read_whole(data, (), "a ligature substitution")?;
            let covered = substituted(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            if usize::from(table.ligature_set_count()) != covered.len() {
                return Err(format!(
                    "a ligature substitution holds {} ligature sets for its {} covered glyphs",
                    table.ligature_set_count(),
                    covered.len()
                ));
            }
            let mut sets = Vec::with_capacity(covered.len());
            for (first, offset) in covered.into_iter().zip(table.ligature_set_offsets()) {
                let set: LigatureSet = follow(
                    table.offset_data(),
                    offset.get().to_u32(),
                    (),
                    "a ligature set",
                )?;
                let mut found = Vec::new();
                for offset in set.ligature_offsets() {
                    let ligature: GsubLigature =
                        follow(set.offset_data(), offset.get().to_u32(), (), "a ligature")?;
                    if ligature.component_count() == 0 {
                        return Err(
                            "a ligature has no component, which fontTools reads as a count of -1"
                                .to_owned(),
                        );
                    }
                    found.push(Ligature {
                        glyph: glyphs.gid(u32::from(ligature.ligature_glyph().to_u16())),
                        components: ligature
                            .component_glyph_ids()
                            .iter()
                            .map(|gid| glyphs.gid16(*gid))
                            .collect(),
                    });
                }
                sets.push((first, found));
            }
            Ok(Subtable::LigatureSubst(keep_last(sets)))
        }
        (Table::Gsub, 6) => Ok(Subtable::ChainSubst(chain(data, glyphs)?)),
        (Table::Gpos, 8) => Ok(Subtable::ChainPos(chain(data, glyphs)?)),
        (Table::Gpos, 1) => match read_whole::<SinglePos>(data, (), "a single adjustment")? {
            SinglePos::Format1(table) => {
                let value_format = value_format(table.value_format())?;
                Ok(Subtable::SinglePos {
                    format: 1,
                    value_format,
                    coverage: coverage(
                        table.offset_data(),
                        table.coverage_offset().to_u32(),
                        glyphs,
                    )?,
                    values: vec![value(&table.value_record())?],
                })
            }
            SinglePos::Format2(table) => {
                let value_format = value_format(table.value_format())?;
                let values = table
                    .value_records()
                    .iter()
                    .map(|record| {
                        record
                            .map_err(read("a ValueRecord"))
                            .and_then(|record| value(&record))
                    })
                    .collect::<Result<_, _>>()?;
                Ok(Subtable::SinglePos {
                    format: 2,
                    value_format,
                    coverage: coverage(
                        table.offset_data(),
                        table.coverage_offset().to_u32(),
                        glyphs,
                    )?,
                    values,
                })
            }
            _ => Err(next_format("single adjustment")),
        },
        (Table::Gpos, 2) => match read_whole::<PairPos>(data, (), "a pair adjustment")? {
            PairPos::Format1(table) => {
                value_format(table.value_format1())?;
                value_format(table.value_format2())?;
                let covered = coverage(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let mut sets = Vec::new();
                for offset in table.pair_set_offsets() {
                    let set: PairSet = follow(
                        table.offset_data(),
                        offset.get().to_u32(),
                        (table.value_format1(), table.value_format2()),
                        "a pair set",
                    )?;
                    let mut found = Vec::new();
                    for record in set.pair_value_records().iter() {
                        let record = record.map_err(read("a pair value record"))?;
                        found.push((
                            glyphs.gid(u32::from(record.second_glyph().to_u16())),
                            value(record.value_record1())?,
                            value(record.value_record2())?,
                        ));
                    }
                    sets.push(found);
                }
                Ok(Subtable::PairPos(Pair::Glyphs {
                    coverage: covered,
                    sets,
                }))
            }
            PairPos::Format2(table) => {
                value_format(table.value_format1())?;
                value_format(table.value_format2())?;
                let data = table.offset_data();
                let covered = coverage(data, table.coverage_offset().to_u32(), glyphs)?;
                let first = class_def(data, table.class_def1_offset().to_u32(), glyphs)?;
                let second = class_def(data, table.class_def2_offset().to_u32(), glyphs)?;
                let (first_count, second_count) = (table.class1_count(), table.class2_count());
                if u32::from(first_count) > u32::from(first.top_class()) + 1
                    || u32::from(second_count) > u32::from(second.top_class()) + 1
                {
                    return Err(format!(
                        "a format-2 pair adjustment counts {first_count} and {second_count} classes where its ClassDefs define {} and {}",
                        u32::from(first.top_class()) + 1,
                        u32::from(second.top_class()) + 1
                    ));
                }
                let mut moving = Vec::new();
                for (class1, row) in table.class1_records().iter().enumerate() {
                    let row = row.map_err(read("a pair class record"))?;
                    for (class2, values) in row.class2_records().iter().enumerate() {
                        let values = values.map_err(read("a pair class record"))?;
                        let (one, two) = (
                            value(values.value_record1())?,
                            value(values.value_record2())?,
                        );
                        if one.is_some_and(|value| value.moves())
                            || two.is_some_and(|value| value.moves())
                        {
                            moving.push((
                                u16::try_from(class1).expect("a class fits u16"),
                                u16::try_from(class2).expect("a class fits u16"),
                            ));
                        }
                    }
                }
                Ok(Subtable::PairPos(Pair::Classes {
                    coverage: covered,
                    first,
                    second,
                    moving,
                }))
            }
            _ => Err(next_format("pair adjustment")),
        },
        (Table::Gpos, 3) => {
            format_one(data, "cursive attachment")?;
            let table: CursivePosFormat1 = read_whole(data, (), "a cursive attachment")?;
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let mut found = Vec::new();
            for record in table.entry_exit_record() {
                found.push((
                    anchor(
                        table.offset_data(),
                        record.entry_anchor_offset().offset().to_u32(),
                    )?,
                    anchor(
                        table.offset_data(),
                        record.exit_anchor_offset().offset().to_u32(),
                    )?,
                ));
            }
            Ok(Subtable::CursivePos {
                coverage: covered,
                records: found,
            })
        }
        (Table::Gpos, 4) => {
            format_one(data, "mark-to-base attachment")?;
            let table: MarkBasePosFormat1 = read_whole(data, (), "a mark-to-base attachment")?;
            let data = table.offset_data();
            mark_array(data, table.mark_array_offset().to_u32())?;
            if let Some(bases) = nullable::<BaseArray>(
                data,
                table.base_array_offset().to_u32(),
                table.mark_class_count(),
                "a base array",
            )? {
                for record in bases.base_records().iter() {
                    let record = record.map_err(read("a base record"))?;
                    anchors(bases.offset_data(), record.base_anchor_offsets())?;
                }
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Base,
                marks: coverage(data, table.mark_coverage_offset().to_u32(), glyphs)?,
                bases: coverage(data, table.base_coverage_offset().to_u32(), glyphs)?,
            })
        }
        (Table::Gpos, 5) => {
            format_one(data, "mark-to-ligature attachment")?;
            let table: MarkLigPosFormat1 = read_whole(data, (), "a mark-to-ligature attachment")?;
            let data = table.offset_data();
            mark_array(data, table.mark_array_offset().to_u32())?;
            if let Some(ligatures) = nullable::<LigatureArray>(
                data,
                table.ligature_array_offset().to_u32(),
                table.mark_class_count(),
                "a ligature array",
            )? {
                for offset in ligatures.ligature_attach_offsets() {
                    let Some(attach) = nullable::<LigatureAttach>(
                        ligatures.offset_data(),
                        offset.get().to_u32(),
                        table.mark_class_count(),
                        "a ligature attachment",
                    )?
                    else {
                        continue;
                    };
                    for record in attach.component_records().iter() {
                        let record = record.map_err(read("a component record"))?;
                        anchors(attach.offset_data(), record.ligature_anchor_offsets())?;
                    }
                }
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Ligature,
                marks: coverage(data, table.mark_coverage_offset().to_u32(), glyphs)?,
                bases: coverage(data, table.ligature_coverage_offset().to_u32(), glyphs)?,
            })
        }
        (Table::Gpos, 6) => {
            format_one(data, "mark-to-mark attachment")?;
            let table: MarkMarkPosFormat1 = read_whole(data, (), "a mark-to-mark attachment")?;
            let data = table.offset_data();
            mark_array(data, table.mark1_array_offset().to_u32())?;
            if let Some(marks) = nullable::<Mark2Array>(
                data,
                table.mark2_array_offset().to_u32(),
                table.mark_class_count(),
                "a mark2 array",
            )? {
                for record in marks.mark2_records().iter() {
                    let record = record.map_err(read("a mark2 record"))?;
                    anchors(marks.offset_data(), record.mark2_anchor_offsets())?;
                }
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Mark,
                marks: coverage(data, table.mark1_coverage_offset().to_u32(), glyphs)?,
                bases: coverage(data, table.mark2_coverage_offset().to_u32(), glyphs)?,
            })
        }
        _ => Err(unsupported(table, kind)),
    }
}

/// The glyph id a glyph of the order or past it stands for, as `TTFont.getGlyphID` gives it.
fn gid_of(glyphs: &Glyphs, sym: Sym) -> i32 {
    if (sym as usize) < glyphs.order_len() {
        return i32::try_from(sym).expect("a glyph id fits i32");
    }
    glyphs
        .name(sym)
        .strip_prefix("glyph")
        .and_then(|digits| digits.parse().ok())
        .expect("a glyph past the order is named by its id")
}

/// Whether the feature tag's params fontTools reads: `size`, `ss01` to `ss20`, `cv01` to `cv99`.
fn reads_params(tag: [u8; 4]) -> bool {
    let number = tag[2..]
        .iter()
        .all(u8::is_ascii_digit)
        .then(|| (tag[2] - b'0') * 10 + (tag[3] - b'0'));
    &tag == b"size"
        || (&tag[..2] == b"ss" && number.is_some_and(|number| (1..=20).contains(&number)))
        || (&tag[..2] == b"cv" && number.is_some_and(|number| (1..=99).contains(&number)))
}

/// Reads a feature's params, which fontTools reads for the tags [`reads_params`] names, for their bounds.
fn feature_params(feature: &RawFeature<'_>, tag: Tag) -> Result<(), String> {
    let offset = feature.feature_params_offset().offset().to_u32();
    if offset == 0 || !reads_params(tag.to_be_bytes()) {
        return Ok(());
    }
    let what = "a feature's params";
    match FeatureParams::read_with_args(split(feature.offset_data(), offset, what)?, tag)
        .map_err(read(what))?
    {
        FeatureParams::Size(params) => whole(params, what).map(drop),
        FeatureParams::StylisticSet(params) => whole(params, what).map(drop),
        FeatureParams::CharacterVariant(params) => whole(params, what).map(drop),
    }
}

/// Reads a GSUB or GPOS table whole.
pub fn layout(table: Table, bytes: &[u8], glyphs: &mut Glyphs) -> Result<Layout, String> {
    let name = table.name();
    let data = FontData::new(bytes);
    let word = |at: usize| data.read_at::<u16>(at).map_err(read(name));
    let (major, minor) = (word(0)?, word(2)?);
    if major != 1 || minor > 1 {
        return Err(format!(
            "its {name} table is of version {major}.{minor}, where the font compile writes 1.0"
        ));
    }
    if minor == 1 && data.read_at::<u32>(10).map_err(read(name))? != 0 {
        return Err(format!(
            "its {name} table holds FeatureVariations, which the font compile does not write"
        ));
    }
    let scripts: ScriptList = follow(
        data,
        u32::from(word(4)?),
        (),
        &format!("the {name} script list"),
    )?;
    let mut decoded_scripts = Vec::new();
    for record in scripts.script_records() {
        let script: RawScript = follow(
            scripts.offset_data(),
            record.script_offset().to_u32(),
            (),
            "a script",
        )?;
        for lang in script.lang_sys_records() {
            nullable::<RawLangSys>(
                script.offset_data(),
                lang.lang_sys_offset().to_u32(),
                (),
                "a language system",
            )?;
        }
        let default = nullable::<RawLangSys>(
            script.offset_data(),
            script.default_lang_sys_offset().offset().to_u32(),
            (),
            "a default language system",
        )?
        .map(|lang| LangSys {
            required: lang.required_feature_index(),
            features: lang
                .feature_indices()
                .iter()
                .map(|index| index.get())
                .collect(),
        });
        decoded_scripts.push(Script {
            tag: tag_text(record.script_tag().to_be_bytes()),
            default,
            lang_sys_count: script.lang_sys_count(),
        });
    }
    let features: FeatureList = follow(
        data,
        u32::from(word(6)?),
        (),
        &format!("the {name} feature list"),
    )?;
    let mut decoded_features = Vec::new();
    for record in features.feature_records() {
        let tag = record.feature_tag();
        let feature: RawFeature = follow(
            features.offset_data(),
            record.feature_offset().to_u32(),
            tag,
            "a feature",
        )?;
        feature_params(&feature, tag)?;
        decoded_features.push(Feature {
            tag: tag_text(tag.to_be_bytes()),
            lookups: feature
                .lookup_list_indices()
                .iter()
                .map(|index| index.get())
                .collect(),
        });
    }
    let extension = match table {
        Table::Gsub => 7,
        Table::Gpos => 9,
    };
    let undefined =
        |kind: u16| format!("a {name} lookup type {kind}, which the specification does not define");
    let list: LookupList = follow(
        data,
        u32::from(word(8)?),
        (),
        &format!("the {name} lookup list"),
    )?;
    let mut lookups = Vec::new();
    for (index, offset) in list.lookup_offsets().iter().enumerate() {
        let lookup: RawLookup = follow(
            list.offset_data(),
            offset.get().to_u32(),
            (),
            &format!("{name} lookup {index}"),
        )?;
        let kind = lookup.lookup_type();
        if kind == 0 || kind > extension {
            return Err(format!("{name} lookup {index}: {}", undefined(kind)));
        }
        let mut subtables = Vec::new();
        for (position, offset) in lookup.subtable_offsets().iter().enumerate() {
            let where_ = format!("{name} lookup {index} subtable {position}");
            let decoded = (|| -> Result<Subtable, String> {
                let raw = split(lookup.offset_data(), offset.get().to_u32(), "it")?;
                if kind != extension {
                    return subtable(table, kind, raw, glyphs);
                }
                format_one(raw, "extension subtable")?;
                let inner = raw.read_at::<u16>(2).map_err(read("an extension"))?;
                if inner == extension {
                    return Err("an extension that wraps another extension".to_owned());
                }
                if inner == 0 || inner > extension {
                    return Err(undefined(inner));
                }
                let offset = raw.read_at::<u32>(4).map_err(read("an extension"))?;
                subtable(table, inner, split(raw, offset, "its extension")?, glyphs)
            })();
            subtables.push(decoded.map_err(|error| format!("{where_}: {error}"))?);
        }
        lookups.push(Lookup {
            kind,
            flag: lookup.lookup_flag().to_bits(),
            mark_filtering_set: lookup.mark_filtering_set(),
            subtables,
        });
    }
    Ok(Layout {
        scripts: decoded_scripts,
        features: decoded_features,
        lookups,
    })
}

/// The cmap as read-back reads it: the glyphs the best subtable maps a character to, and the format-14 subtables' non-default sequences.
#[derive(Debug, Default)]
pub struct CmapRead {
    /// The glyphs `TTFont.getBestCmap` maps a character to, or none when the font holds no subtable of its preference order.
    pub best: Option<Vec<Sym>>,
    /// Each selector's (base character, glyph) sequences, selectors and bases in the order fontTools merges them.
    pub sequences: Vec<(u32, Vec<(u32, Sym)>)>,
}

/// `TTFont.getBestCmap`'s preference order of (platform, encoding) pairs.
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

/// The highest Unicode code point.
const LAST_CODE_POINT: u32 = 0x10_FFFF;

/// A cmap subtable as fontTools holds it once it has read the cmap's header.
struct CmapEntry<'a> {
    platform: u16,
    encoding: u16,
    format: u16,
    /// Its `length` bytes from its offset, cut short at the end of the cmap, as fontTools slices them.
    bytes: &'a [u8],
    /// The subtable whose mapping fontTools gave this one when an earlier record named its offset: an index into the subtables kept, which fontTools looks up by the earlier record's index.
    shares: Option<usize>,
}

/// A big-endian integer of `size` bytes at `at`, none past the end.
fn number(bytes: &[u8], at: usize, size: usize) -> Option<u32> {
    let end = at.checked_add(size)?;
    Some(
        bytes
            .get(at..end)?
            .iter()
            .fold(0u32, |value, byte| (value << 8) | u32::from(*byte)),
    )
}

/// Reads the cmap read-back reads, as fontTools reads it: every encoding record and its subtable's header, then in full the subtable a later record shares, the best subtable, and every format-14 subtable.
pub fn cmap(bytes: &[u8], glyphs: &mut Glyphs) -> Result<CmapRead, String> {
    let past = |what: &str| format!("{what} lies past the end of its cmap");
    let count = number(bytes, 2, 2).ok_or_else(|| past("its cmap's header"))?;
    let order = glyphs.order_len();
    let mut kept: Vec<CmapEntry> = Vec::new();
    let mut seen: Vec<(u32, usize)> = Vec::new();
    for index in 0..count as usize {
        let record = 4 + 8 * index;
        let field = |at: usize, size: usize| {
            number(bytes, record + at, size).ok_or_else(|| past("a cmap encoding record"))
        };
        let (platform, encoding, offset) = (field(0, 2)? as u16, field(2, 2)? as u16, field(4, 4)?);
        let start = offset as usize;
        let header = |at: usize, size: usize| {
            number(bytes, start + at, size).ok_or_else(|| past("a cmap subtable's header"))
        };
        let format = header(0, 2)? as u16;
        let length = match format {
            8 | 10 | 12 | 13 => header(4, 4)?,
            14 => header(2, 4)?,
            _ => header(2, 2)?,
        };
        if length == 0 {
            continue;
        }
        let held = &bytes[start..start.saturating_add(length as usize).min(bytes.len())];
        let fits = match format {
            0 | 2 | 4 | 6 => held.len() >= 6 && held.len() == length as usize,
            12 | 13 => {
                held.len() >= 16
                    && number(held, 12, 4).is_some_and(|groups| {
                        16 + 12 * u64::from(groups) == held.len() as u64
                            && held.len() as u64 == u64::from(length)
                    })
            }
            14 => held.len() >= 10,
            _ => true,
        };
        if !fits {
            return Err(format!(
                "a format-{format} cmap subtable's length {length} is not what its data holds"
            ));
        }
        let shares = match seen.iter().find(|(held, _)| *held == offset) {
            Some(&(_, earlier)) if earlier < kept.len() => {
                let root = kept[earlier].shares.unwrap_or(earlier);
                if kept[earlier].shares.is_none() {
                    mapping(&kept[earlier], order)?;
                }
                Some(root)
            }
            Some(_) => {
                return Err(
                    "a cmap record shares an offset with an earlier record fontTools cannot find"
                        .to_owned(),
                );
            }
            None => {
                seen.push((offset, index));
                None
            }
        };
        kept.push(CmapEntry {
            platform,
            encoding,
            format,
            bytes: held,
            shares,
        });
    }
    let mut found = CmapRead::default();
    if let Some(best) = CMAP_PREFERENCES.iter().find_map(|wanted| {
        kept.iter()
            .find(|entry| (entry.platform, entry.encoding) == *wanted)
    }) {
        let root = best.shares.map_or(best, |root| &kept[root]);
        found.best = Some(mapping(root, order)?);
    }
    let mut selectors: Vec<u32> = Vec::new();
    let mut held: HashMap<u32, Vec<(u32, Sym)>> = HashMap::default();
    for entry in kept.iter().filter(|entry| entry.format == 14) {
        if entry.shares.is_some() {
            return Err("a format-14 cmap subtable shares its offset with an earlier one, which fontTools then fails on".to_owned());
        }
        for (selector, pairs) in format_14(entry.bytes, order)? {
            for (base, gid) in pairs {
                held.entry(selector)
                    .or_insert_with(|| {
                        selectors.push(selector);
                        Vec::new()
                    })
                    .push((base, glyphs.gid(gid)));
            }
        }
    }
    found.sequences = selectors
        .into_iter()
        .map(|selector| {
            let pairs = held.remove(&selector).unwrap_or_default();
            (selector, keep_last(pairs))
        })
        .collect();
    Ok(found)
}

/// The glyph ids a subtable maps a character to, as fontTools decodes the subtable when read-back asks for its mapping; a format-14 subtable maps none.
fn mapping(entry: &CmapEntry<'_>, order: usize) -> Result<Vec<Sym>, String> {
    let mut mapped = vec![false; order];
    let mut map = |code: u32, gid: u32| -> Result<(), String> {
        if gid == 0 {
            return Ok(());
        }
        let at = gid as usize;
        if at >= order {
            return Err(format!(
                "the cmap maps U+{code:04X} to glyph {gid}, past the glyph order"
            ));
        }
        mapped[at] = true;
        Ok(())
    };
    match entry.format {
        4 => format_4(entry.bytes, &mut map)?,
        12 => format_12(entry.bytes, &mut map)?,
        14 => {
            format_14(entry.bytes, order)?;
        }
        format => {
            return Err(format!(
                "read-back reads characters through a cmap subtable of format {format}, where the font compile writes 4 or 12"
            ));
        }
    }
    Ok(mapped
        .iter()
        .enumerate()
        .filter(|(_, held)| **held)
        .map(|(gid, _)| u32::try_from(gid).expect("a glyph id fits u32"))
        .collect())
}

/// Decodes a format-4 subtable as fontTools does: the arrays are slices of the words past the header, as many as its `length` holds, the last segment is not read, a segment that ends before it starts maps nothing, and a glyph index before the array's start counts back from its end. Segments that overlap are refused, which fontTools expands one character at a time.
fn format_4(
    bytes: &[u8],
    map: &mut impl FnMut(u32, u32) -> Result<(), String>,
) -> Result<(), String> {
    let refuse = |what: &str| format!("a format-4 cmap subtable {what}");
    let body = &bytes[6..];
    let doubled = number(body, 0, 2).ok_or_else(|| refuse("ends inside its header"))?;
    let rest = body
        .get(8..)
        .ok_or_else(|| refuse("ends inside its header"))?;
    if rest.len() % 2 == 1 {
        return Err(refuse("holds an odd number of bytes past its header"));
    }
    let words: Vec<u16> = rest
        .as_chunks::<2>()
        .0
        .iter()
        .map(|pair| u16::from_be_bytes(*pair))
        .collect();
    let segments = doubled as usize / 2;
    let slice = |from: usize| {
        let from = from.min(words.len());
        &words[from..(from + segments).min(words.len())]
    };
    let (ends, starts, deltas, offsets) = (
        slice(0),
        slice(segments + 1),
        slice(2 * segments + 1),
        slice(3 * segments + 1),
    );
    let array = &words[(4 * segments + 1).min(words.len())..];
    let read = starts.len().saturating_sub(1);
    let mut spans: Vec<(u16, u16)> = (0..read)
        .filter(|&segment| ends[segment] >= starts[segment])
        .map(|segment| (starts[segment], ends[segment]))
        .collect();
    spans.sort_unstable();
    if spans.windows(2).any(|pair| pair[1].0 <= pair[0].1) {
        return Err(refuse("holds segments that overlap"));
    }
    for segment in 0..read {
        let (start, end) = (starts[segment], ends[segment]);
        let (Some(&delta), Some(&range_offset)) = (deltas.get(segment), offsets.get(segment))
        else {
            return Err(refuse("ends inside its segment arrays"));
        };
        if end < start {
            continue;
        }
        let partial =
            i64::from(range_offset / 2) - i64::from(start) + segment as i64 - offsets.len() as i64;
        for code in start..=end {
            let gid = if range_offset == 0 {
                (u32::from(code) + u32::from(delta)) & 0xFFFF
            } else {
                let index = i64::from(code) + partial;
                let length = array.len() as i64;
                let at = if index < 0 { index + length } else { index };
                if index >= length || at < 0 {
                    return Err(refuse("reaches past its glyph index array"));
                }
                match array[at as usize] {
                    0 => 0,
                    held => (u32::from(held) + u32::from(delta)) & 0xFFFF,
                }
            };
            map(u32::from(code), gid)?;
        }
    }
    Ok(())
}

/// Decodes a format-12 subtable, its groups bounded as the module docs say.
fn format_12(
    bytes: &[u8],
    map: &mut impl FnMut(u32, u32) -> Result<(), String>,
) -> Result<(), String> {
    let groups = number(bytes, 12, 4).expect("the header was read") as usize;
    let mut last_end: Option<u32> = None;
    for group in 0..groups {
        let at = 16 + 12 * group;
        let field = |offset: usize| number(bytes, at + offset, 4).expect("the length was checked");
        let (start, end, first) = (field(0), field(4), field(8));
        if end < start || end > LAST_CODE_POINT || last_end.is_some_and(|last| start <= last) {
            return Err(format!(
                "a format-12 cmap group runs from U+{start:04X} to U+{end:04X}, which ends before it starts, past U+10FFFF or over the group before it"
            ));
        }
        last_end = Some(end);
        for code in start..=end {
            map(
                code,
                first
                    .checked_add(code - start)
                    .ok_or_else(|| "a format-12 cmap group's glyph ids pass 2^32".to_owned())?,
            )?;
        }
    }
    Ok(())
}

/// A variation selector and its non-default (base character, glyph id) sequences.
type Selector = (u32, Vec<(u32, u32)>);

/// Decodes a format-14 subtable as fontTools does, into each selector's non-default (base character, glyph id) sequences, selectors in the order fontTools first files them, default sequences included.
fn format_14(bytes: &[u8], order: usize) -> Result<Vec<Selector>, String> {
    let refuse = |what: &str| format!("a format-14 cmap subtable {what}");
    let records = number(bytes, 6, 4).expect("the header was read") as usize;
    let data = &bytes[10..];
    if records.saturating_mul(11) > data.len() {
        return Err(refuse("holds more selector records than its length"));
    }
    let mut filed: Vec<Selector> = Vec::new();
    let mut place: HashMap<u32, usize> = HashMap::default();
    let mut file = |selector: u32, filed: &mut Vec<Selector>| -> usize {
        *place.entry(selector).or_insert_with(|| {
            filed.push((selector, Vec::new()));
            filed.len() - 1
        })
    };
    let table = |offset: u32, size: usize| -> Result<(usize, usize), String> {
        let start = (offset as usize)
            .checked_sub(10)
            .ok_or_else(|| refuse("names a sequence table inside its header"))?;
        let count = number(data, start, 4)
            .ok_or_else(|| refuse("names a sequence table past its end"))?
            as usize;
        if count.saturating_mul(size) > data.len().saturating_sub(start + 4) {
            return Err(refuse("holds a sequence table that runs past its end"));
        }
        Ok((start + 4, count))
    };
    for record in 0..records {
        let at = 11 * record;
        let field = |offset: usize, size: usize| number(data, at + offset, size).expect("bounded");
        let (selector, defaults, mappings) = (field(0, 3), field(3, 4), field(7, 4));
        if defaults != 0 && table(defaults, 4)?.1 > 0 {
            file(selector, &mut filed);
        }
        if mappings != 0 {
            let (start, count) = table(mappings, 5)?;
            let index = file(selector, &mut filed);
            for mapping in 0..count {
                let at = start + 5 * mapping;
                let (base, gid) = (
                    number(data, at, 3).expect("bounded"),
                    number(data, at + 3, 2).expect("bounded"),
                );
                if gid as usize >= order {
                    return Err(format!(
                        "a variation sequence maps to glyph {gid}, past the glyph order"
                    ));
                }
                filed[index].1.push((base, gid));
            }
        }
    }
    Ok(filed)
}

/// Each glyph's advance by glyph id, as fontTools reads `hmtx` with `hhea`'s count of long metrics, cut to `maxp`'s glyph count, refusing a `maxp` or `hhea` of a length fontTools does not read and an `hmtx` shorter than its metrics.
pub fn advances(hhea: &[u8], maxp: &[u8], hmtx: &[u8]) -> Result<Vec<u16>, String> {
    let version = number(maxp, 0, 4).unwrap_or(0);
    let held = if version == 0x5000 { 6 } else { 32 };
    if maxp.len() != held {
        return Err(format!(
            "its maxp table of version 0x{version:08X} is {} bytes, where fontTools reads {held}",
            maxp.len()
        ));
    }
    let count = number(maxp, 4, 2).expect("the length was checked") as usize;
    if hhea.len() != 36 {
        return Err(format!(
            "its hhea table is {} bytes, where fontTools reads 36",
            hhea.len()
        ));
    }
    let metrics = (number(hhea, 34, 2).expect("the length was checked") as usize).min(count);
    if metrics == 0 {
        return Err("its hhea counts no long metric".to_owned());
    }
    if hmtx.len() < 4 * metrics + 2 * (count - metrics) {
        return Err(format!(
            "its hmtx is {} bytes, short of the metrics of its {count} glyphs",
            hmtx.len()
        ));
    }
    let mut found: Vec<u16> = (0..metrics)
        .map(|gid| number(hmtx, 4 * gid, 2).expect("the length was checked") as u16)
        .collect();
    found.resize(count, found[metrics - 1]);
    Ok(found)
}

/// `OS/2`'s `usMaxContext`, refusing a version that holds none (before 2) or that fontTools does not read (after 5), and a table shorter than its version.
pub fn max_context(os2: &[u8]) -> Result<u16, String> {
    let version = number(os2, 0, 2).ok_or_else(|| "its OS/2 table is empty".to_owned())?;
    let held = match version {
        2..=4 => 96,
        5 => 100,
        _ => {
            return Err(format!(
                "its OS/2 table is of version {version}, where the font compile writes 3 or 4"
            ));
        }
    };
    if os2.len() < held {
        return Err(format!(
            "its OS/2 table of version {version} is {} bytes, short of the {held} its version holds",
            os2.len()
        ));
    }
    Ok(number(os2, 94, 2).expect("the length was checked") as u16)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn order(names: &[&str]) -> Glyphs {
        Glyphs::new(names.iter().map(|name| (*name).to_owned()).collect()).expect("unique")
    }

    fn words(words: &[u16]) -> Vec<u8> {
        words.iter().flat_map(|word| word.to_be_bytes()).collect()
    }

    /// A glyph id past the order is named by its id, and the name interns once.
    #[test]
    fn a_glyph_past_the_order_is_named_by_its_id() {
        let mut glyphs = order(&[".notdef", "a"]);
        assert_eq!(glyphs.gid(1), 1);
        let past = glyphs.gid(1234);
        assert_eq!(glyphs.name(past), "glyph01234");
        assert_eq!(glyphs.gid(1234), past);
        assert_eq!(gid_of(&glyphs, past), 1234);
        assert!(Glyphs::new(vec!["a".into(), "a".into()]).is_err());
    }

    /// A format-2 coverage takes its ranges in start-index order; a ClassDef leaves out class 0 and keeps a glyph's last class in its first place; a range past the glyph order, one that ends before it starts and a class past the glyph count are refused.
    #[test]
    fn coverages_and_class_defs_read_as_fonttools_reads_them() {
        let mut glyphs = order(&["n", "a", "b", "c", "d"]);
        let bytes = words(&[2, 2, 3, 4, 1, 1, 1, 0]);
        let read_coverage =
            |bytes: &[u8], glyphs: &mut Glyphs| coverage_at(FontData::new(bytes), glyphs);
        assert_eq!(read_coverage(&bytes, &mut glyphs).unwrap(), [1, 3, 4]);
        assert!(
            read_coverage(&words(&[2, 1, 2, 9, 0]), &mut glyphs)
                .unwrap_err()
                .contains("past the 5 glyphs")
        );
        assert!(
            read_coverage(&words(&[2, 1, 3, 2, 0]), &mut glyphs)
                .unwrap_err()
                .contains("ends before it starts")
        );
        assert!(
            read_coverage(&words(&[2, 2, 0, 4, 0, 0, 4, 5]), &mut glyphs)
                .unwrap_err()
                .contains("more glyphs")
        );
        let read_classes =
            |bytes: &[u8], glyphs: &mut Glyphs| class_def_at(FontData::new(bytes), glyphs);
        let found = read_classes(&words(&[2, 3, 1, 2, 5, 3, 3, 0, 1, 1, 2]), &mut glyphs).unwrap();
        assert_eq!(found.0, [(1, 2), (2, 5)]);
        assert_eq!(found.top_class(), 5);
        assert!(
            read_classes(&words(&[2, 1, 1, 1, 6]), &mut glyphs)
                .unwrap_err()
                .contains("class 6")
        );
        assert!(
            read_classes(&words(&[1, 4, 2, 1, 1]), &mut glyphs)
                .unwrap_err()
                .contains("past the font")
        );
    }

    /// A mapping keeps a repeated key's first place and last value.
    #[test]
    fn a_repeated_key_keeps_its_first_place_and_last_value() {
        assert_eq!(
            keep_last(vec![(3, 'a'), (1, 'b'), (3, 'c')]),
            [(3, 'c'), (1, 'b')]
        );
    }

    /// A single adjustment of format 2 reads one value per record, its value format's fields alone.
    #[test]
    fn a_single_adjustment_of_format_2_reads_each_record() {
        let mut glyphs = order(&["n", "a", "b"]);
        // Format 2, coverage at 16, value format 0x0005 (x placement, x advance), two records.
        let mut bytes = words(&[2, 16, 0x0005, 2, 10, -50i16 as u16, 0, 20]);
        bytes.extend(words(&[1, 2, 1, 2]));
        let Subtable::SinglePos {
            format,
            value_format,
            coverage,
            values,
        } = subtable(Table::Gpos, 1, FontData::new(&bytes), &mut glyphs).unwrap()
        else {
            panic!("a single adjustment");
        };
        assert_eq!((format, value_format, coverage), (2, 5, vec![1, 2]));
        assert_eq!(
            values[0],
            Some(Value {
                x_placement: 10,
                x_advance: -50,
                ..Value::default()
            })
        );
        assert_eq!(
            values[1],
            Some(Value {
                x_advance: 20,
                ..Value::default()
            })
        );
        let mut device = bytes.clone();
        device[4..6].copy_from_slice(&0x0044u16.to_be_bytes());
        assert!(
            subtable(Table::Gpos, 1, FontData::new(&device), &mut glyphs)
                .unwrap_err()
                .contains("device")
        );
    }

    /// A pair adjustment of format 1 reads each first glyph's pair set; a NULL pair-set offset is refused.
    #[test]
    fn a_pair_adjustment_of_format_1_reads_its_pair_sets() {
        let mut glyphs = order(&["n", "a", "b"]);
        // Format 1, coverage at 12, value formats 4 and 0, one pair set at 18: (b, -30).
        let mut bytes = words(&[1, 12, 4, 0, 1, 18]);
        bytes.extend(words(&[1, 1, 1]));
        bytes.extend(words(&[1, 2, -30i16 as u16]));
        let Subtable::PairPos(Pair::Glyphs { coverage, sets }) =
            subtable(Table::Gpos, 2, FontData::new(&bytes), &mut glyphs).unwrap()
        else {
            panic!("a format-1 pair adjustment");
        };
        assert_eq!(coverage, [1]);
        assert_eq!(
            sets,
            [vec![(
                2,
                Some(Value {
                    x_advance: -30,
                    ..Value::default()
                }),
                None
            )]]
        );
        let mut null = bytes.clone();
        null[10..12].copy_from_slice(&[0, 0]);
        assert!(
            subtable(Table::Gpos, 2, FontData::new(&null), &mut glyphs)
                .unwrap_err()
                .contains("NULL")
        );
    }

    /// A mark-to-ligature attachment reads its mark and ligature coverages and checks every anchor of its arrays.
    #[test]
    fn a_mark_to_ligature_attachment_reads_its_coverages_and_anchors() {
        let mut glyphs = order(&["n", "mark", "lig"]);
        // Format 1: mark coverage at 12, ligature coverage at 18, one class, mark array at 24, ligature array at 36.
        let mut bytes = words(&[1, 12, 18, 1, 24, 36]);
        bytes.extend(words(&[1, 1, 1])); // mark coverage: glyph 1
        bytes.extend(words(&[1, 1, 2])); // ligature coverage: glyph 2
        bytes.extend(words(&[1, 0, 6])); // mark array: class 0, anchor at 6
        bytes.extend(words(&[1, 100, 200])); // its anchor
        bytes.extend(words(&[1, 4])); // ligature array: one attach at 4
        bytes.extend(words(&[1, 4])); // attach: one component, its anchor at 4
        bytes.extend(words(&[1, 50, 60])); // the component's anchor
        let Subtable::MarkPos { kind, marks, bases } =
            subtable(Table::Gpos, 5, FontData::new(&bytes), &mut glyphs).unwrap()
        else {
            panic!("a mark-to-ligature attachment");
        };
        assert_eq!((kind, marks, bases), (MarkKind::Ligature, vec![1], vec![2]));
        let mut device = bytes.clone();
        let last = device.len() - 6;
        device.splice(last..last + 2, 3u16.to_be_bytes());
        device.extend(words(&[30, 0]));
        assert!(
            subtable(Table::Gpos, 5, FontData::new(&device), &mut glyphs)
                .unwrap_err()
                .contains("device")
        );
    }

    /// A format-12 cmap group that ends past U+10FFFF, before it starts, over the group before it or at a glyph past the glyph order is refused before anything is expanded, as is a subtable whose length is not its groups'.
    #[test]
    fn a_cmap_group_past_what_the_font_holds_is_refused() {
        let glyphs = order(&["n", "a", "b"]);
        let table = |groups: &[(u32, u32, u32)], length_delta: u32| -> Vec<u8> {
            let mut bytes = words(&[0, 1, 3, 10, 0, 12]);
            let length = 16 + 12 * u32::try_from(groups.len()).unwrap() + length_delta;
            bytes.extend(words(&[12, 0]));
            for field in [length, 0, u32::try_from(groups.len()).unwrap()] {
                bytes.extend(field.to_be_bytes());
            }
            for (start, end, gid) in groups {
                for field in [*start, *end, *gid] {
                    bytes.extend(field.to_be_bytes());
                }
            }
            bytes
        };
        let read_best = |bytes: &[u8]| cmap(bytes, &mut glyphs.clone()).map(|found| found.best);
        assert_eq!(
            read_best(&table(&[(0x41, 0x42, 1)], 0)).unwrap(),
            Some(vec![1, 2])
        );
        for (groups, phrase) in [
            (vec![(0x20, 0xFFFF_FFFF, 1)], "past U+10FFFF"),
            (vec![(0x20, 0x1F, 1)], "ends before it starts"),
            (
                vec![(0x41, 0x42, 1), (0x42, 0x42, 1)],
                "over the group before it",
            ),
            (vec![(0x41, 0x43, 1)], "past the glyph order"),
        ] {
            let error = read_best(&table(&groups, 0)).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        assert!(
            read_best(&table(&[(0x41, 0x42, 1)], 4))
                .unwrap_err()
                .contains("length")
        );
    }

    /// A format-2 pair adjustment whose class counts pass what its ClassDefs define is refused before any record is read, whatever its value formats.
    #[test]
    fn pair_class_counts_past_the_class_defs_are_refused() {
        let mut glyphs = order(&["n", "a", "b"]);
        // Format 2, coverage at 16, value formats 0 and 0, ClassDefs at 22 and 26, 65535 classes each.
        let mut bytes = words(&[2, 16, 0, 0, 22, 26, 0xFFFF, 0xFFFF]);
        bytes.extend(words(&[1, 1, 1, 2, 0, 2, 0]));
        let error = subtable(Table::Gpos, 2, FontData::new(&bytes), &mut glyphs).unwrap_err();
        assert!(
            error.contains("counts 65535 and 65535 classes where its ClassDefs define 1 and 1"),
            "{error}"
        );
    }

    /// A GSUB or GPOS table with FeatureVariations, a feature's params past its table and a mark array past its subtable are refused; a version 1.1 table with no FeatureVariations reads.
    #[test]
    fn skipped_structures_are_read_and_bounded_or_refused() {
        let mut glyphs = order(&["n", "a"]);
        // Version 1.minor; script list at `at`, empty; feature list holding ss01 with params at `params`; empty lookup list.
        let gsub = |minor: u16, variations: u32, params: u16| -> Vec<u8> {
            let at = if minor == 1 { 14 } else { 10 };
            let mut bytes = words(&[1, minor, at, at + 2, at + 14]);
            if minor == 1 {
                bytes.extend(variations.to_be_bytes());
            }
            bytes.extend(words(&[0, 1]));
            bytes.extend(b"ss01");
            bytes.extend(words(&[8, params, 0, 0]));
            bytes.extend(words(&[0, 0]));
            bytes
        };
        assert!(layout(Table::Gsub, &gsub(0, 0, 0), &mut glyphs).is_ok());
        assert!(layout(Table::Gsub, &gsub(1, 0, 0), &mut glyphs).is_ok());
        assert!(
            layout(Table::Gsub, &gsub(1, 40, 0), &mut glyphs)
                .unwrap_err()
                .contains("FeatureVariations")
        );
        assert!(
            layout(Table::Gsub, &gsub(0, 0, 0xFFF0), &mut glyphs)
                .unwrap_err()
                .contains("params")
        );
        assert!(layout(Table::Gsub, &gsub(0, 0, 4), &mut glyphs).is_ok());
        // Mark-to-base: mark coverage at 12, base coverage at 18, one class, mark array past the subtable, base array at 24.
        let mut bytes = words(&[1, 12, 18, 1, 0xFFF0, 24]);
        bytes.extend(words(&[1, 1, 1, 1, 1, 1, 0]));
        let error = subtable(Table::Gpos, 4, FontData::new(&bytes), &mut glyphs).unwrap_err();
        assert!(error.contains("mark array"), "{error}");
    }

    /// The feature tags whose params fontTools reads are `size` and the two-digit stylistic sets and character variants it names.
    #[test]
    fn params_are_read_for_the_tags_fonttools_names() {
        for tag in [b"size", b"ss01", b"ss20", b"cv01", b"cv99"] {
            assert!(reads_params(*tag), "{tag:?}");
        }
        for tag in [b"ss00", b"ss21", b"ss+1", b"cv00", b"cv 1", b"kern"] {
            assert!(!reads_params(*tag), "{tag:?}");
        }
    }

    /// A chained-context rule of no input glyph, which fontTools reads as a count of -1, is refused.
    #[test]
    fn a_rule_of_no_input_glyph_is_refused() {
        let mut glyphs = order(&["n", "a"]);
        // Format 1, coverage at 8, one rule set at 14 holding one rule at 4: no backtrack, input count 0.
        let mut bytes = words(&[1, 8, 1, 14]);
        bytes.extend(words(&[1, 1, 1]));
        bytes.extend(words(&[1, 4, 0, 0, 0, 0]));
        assert!(
            chain(FontData::new(&bytes), &mut glyphs)
                .unwrap_err()
                .contains("no input glyph")
        );
    }

    /// A table whose records run past its data, which read-fonts reads as empty, is refused, as are a single-format subtable of another format, a lookup type the specification does not define and a NULL coverage outside a substitution; a substitution's NULL coverage, and a coverage or ClassDef of a format fontTools does not know, cover no glyph.
    #[test]
    fn what_read_fonts_reads_leniently_is_held_to_what_fonttools_reads() {
        let mut glyphs = order(&["n", "a"]);
        // A feature list counting two records and holding one.
        let mut features = words(&[2]);
        features.extend(b"ss01");
        features.extend(words(&[8]));
        let error = read_whole::<FeatureList>(FontData::new(&features), (), "a feature list")
            .err()
            .unwrap();
        assert!(error.contains("runs past the end"), "{error}");
        let cursive = words(&[2, 6, 0, 1, 1, 1]);
        let error = subtable(Table::Gpos, 3, FontData::new(&cursive), &mut glyphs).unwrap_err();
        assert!(error.contains("cursive attachment of format 2"), "{error}");
        let single = subtable(
            Table::Gsub,
            1,
            FontData::new(&words(&[1, 0, 1])),
            &mut glyphs,
        );
        assert!(matches!(single, Ok(Subtable::SingleSubst(pairs)) if pairs.is_empty()));
        let error = subtable(
            Table::Gpos,
            1,
            FontData::new(&words(&[1, 0, 0])),
            &mut glyphs,
        )
        .unwrap_err();
        assert!(error.contains("NULL offset"), "{error}");
        assert!(
            coverage_at(FontData::new(&words(&[3, 9, 9])), &mut glyphs)
                .unwrap()
                .is_empty()
        );
        assert!(
            class_def_at(FontData::new(&words(&[7, 9])), &mut glyphs)
                .unwrap()
                .0
                .is_empty()
        );
        // A GSUB of one lookup, of type 9 and no subtable: script list at 10, feature list at 12, lookup list at 14, the lookup at 18.
        let gsub = words(&[1, 0, 10, 12, 14, 0, 0, 1, 4, 9, 0, 0]);
        let error = layout(Table::Gsub, &gsub, &mut glyphs).unwrap_err();
        assert!(error.contains("lookup type 9"), "{error}");
    }

    /// The cmap reads as fontTools reads it: a subtable of length 0 is skipped, a subtable whose offset a later record names is decoded with its faults, a format-4 segment that ends before it starts maps nothing, segments out of order read, and segments that overlap are refused.
    #[test]
    fn a_cmap_reads_as_fonttools_reads_it() {
        let glyphs = order(&["n", "a", "b", "c"]);
        // A format-4 subtable of the segments given, (start, end, range offset), each of delta 0, and the final segment.
        let format_4 = |segments: &[(u16, u16, u16)]| -> Vec<u8> {
            let count = segments.len() + 1;
            let field = |pick: fn(&(u16, u16, u16)) -> u16, last: u16| -> Vec<u16> {
                segments.iter().map(pick).chain([last]).collect()
            };
            let mut body = words(&[u16::try_from(2 * count).unwrap(), 0, 0, 0]);
            body.extend(words(&field(|segment| segment.1, 0xFFFF)));
            body.extend(words(&[0]));
            body.extend(words(&field(|segment| segment.0, 0xFFFF)));
            body.extend(words(&vec![0; count]));
            body.extend(words(&field(|segment| segment.2, 0)));
            let mut bytes = words(&[4, u16::try_from(6 + body.len()).unwrap(), 0]);
            bytes.extend(body);
            bytes
        };
        let mut format_12 = words(&[12, 0]);
        for field in [28u32, 0, 1, 1, 1, 1] {
            format_12.extend(field.to_be_bytes());
        }
        // A cmap of the records given, (platform, encoding, subtable), over the subtables given.
        let table = |records: &[(u16, u16, usize)], subtables: &[Vec<u8>]| -> Vec<u8> {
            let mut offsets = Vec::new();
            let mut at = 4 + 8 * records.len();
            for subtable in subtables {
                offsets.push(u32::try_from(at).unwrap());
                at += subtable.len();
            }
            let mut bytes = words(&[0, u16::try_from(records.len()).unwrap()]);
            for (platform, encoding, subtable) in records {
                bytes.extend(words(&[*platform, *encoding]));
                bytes.extend(offsets[*subtable].to_be_bytes());
            }
            for subtable in subtables {
                bytes.extend(subtable);
            }
            bytes
        };
        let best = |bytes: &[u8]| cmap(bytes, &mut glyphs.clone()).map(|found| found.best);
        let one = |segments: &[(u16, u16, u16)]| best(&table(&[(3, 1, 0)], &[format_4(segments)]));
        assert_eq!(one(&[(3, 3, 0), (1, 1, 0)]).unwrap(), Some(vec![1, 3]));
        assert_eq!(one(&[(2, 1, 0), (3, 3, 0)]).unwrap(), Some(vec![3]));
        assert!(
            one(&[(1, 2, 0), (2, 3, 0)])
                .unwrap_err()
                .contains("overlap")
        );
        let empty = words(&[4, 0, 0]);
        assert_eq!(
            best(&table(
                &[(3, 1, 0), (3, 1, 1)],
                &[empty, format_4(&[(2, 2, 0)])]
            ))
            .unwrap(),
            Some(vec![2])
        );
        let past = format_4(&[(1, 1, 100)]);
        assert_eq!(
            best(&table(
                &[(0, 3, 0), (3, 10, 1)],
                &[past.clone(), format_12.clone()]
            ))
            .unwrap(),
            Some(vec![1])
        );
        let error = best(&table(
            &[(0, 3, 0), (3, 1, 0), (3, 10, 1)],
            &[past, format_12],
        ))
        .unwrap_err();
        assert!(error.contains("glyph index array"), "{error}");
    }

    /// The metrics are read at the lengths fontTools reads them: `maxp` of 6 bytes at version 0.5 and 32 otherwise, `hhea` of 36, an `hmtx` that holds every glyph's metric, `hhea`'s count of long metrics cut to `maxp`'s glyph count, and `OS/2` at its version's length.
    #[test]
    fn metrics_are_read_at_the_lengths_fonttools_reads() {
        let maxp = |version: u32, count: u16, extra: usize| -> Vec<u8> {
            let mut bytes = version.to_be_bytes().to_vec();
            bytes.extend(count.to_be_bytes());
            bytes.extend(vec![0; extra]);
            bytes
        };
        let hhea = |metrics: u16, length: usize| -> Vec<u8> {
            let mut bytes = vec![0; length];
            bytes[34..36].copy_from_slice(&metrics.to_be_bytes());
            bytes
        };
        let hmtx = words(&[500, 0, 600, 0, 0]);
        assert_eq!(
            advances(&hhea(2, 36), &maxp(0x5000, 3, 0), &hmtx).unwrap(),
            [500, 600, 600]
        );
        assert_eq!(
            advances(&hhea(9, 36), &maxp(0x5000, 2, 0), &hmtx).unwrap(),
            [500, 600]
        );
        assert!(advances(&hhea(2, 36), &maxp(0x1_0000, 3, 26), &hmtx).is_ok());
        for (hhea, maxp, phrase) in [
            (hhea(2, 36), maxp(0x5000, 3, 1), "maxp"),
            (hhea(2, 36), maxp(0x1_0000, 3, 0), "maxp"),
            (hhea(2, 37), maxp(0x5000, 3, 0), "hhea"),
            (hhea(0, 36), maxp(0x5000, 3, 0), "no long metric"),
            (hhea(2, 36), maxp(0x5000, 4, 0), "hmtx"),
        ] {
            let error = advances(&hhea, &maxp, &hmtx).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        let os2 = |version: u16, length: usize| -> Vec<u8> {
            let mut bytes = vec![0; length];
            bytes[0..2].copy_from_slice(&version.to_be_bytes());
            bytes[94..96].copy_from_slice(&3u16.to_be_bytes());
            bytes
        };
        assert_eq!(max_context(&os2(4, 96)).unwrap(), 3);
        assert!(max_context(&os2(5, 96)).unwrap_err().contains("short"));
        assert!(max_context(&os2(1, 96)).unwrap_err().contains("version 1"));
    }
}
