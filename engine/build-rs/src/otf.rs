//! The font reader read-back ([`crate::readback`]) parses a compiled font with: a thin adapter over read-fonts, which reads the table directory, the GSUB, GPOS and GDEF tables, the cmap, `maxp`, `hhea`, `hmtx` and `OS/2`'s `usMaxContext`, into the decoded tables read-back compares with the plan; [`crate::cff`] reads the glyph order and the outlines, and [`crate::otf_tables`] the other tables. It shares nothing with the font compile, so read-back stays an independent check of what the compile wrote.
//!
//! The reader reads the tables the font compile writes and the lookups the feature compiler writes for the Latin features beside the runes, and refuses, with a message naming it, a table a shaper would read otherwise than the reader does, rather than guess how the shaper would take it. read-fonts reads a table's fixed header when it reads the table and any other field when asked for it, a field past the table's data as 0 and an array past it as empty, so the adapter holds every table it reads whole ([`whole`]), follows an offset only when it is not NULL and lies inside its data ([`follow`]), and checks the format word of a subtable type of one format, which read-fonts does not read ([`format_one`]). Nothing is expanded before its count is bounded by the glyph order or by the table's own bytes.
//!
//! A table the compile writes is sorted where a shaper searches it, holds each key once, and names no glyph past the glyph order; a shaper that rejects a part of a table drops it or the whole table, and one that meets a key twice applies the first. So the reader refuses, in the tables it reads:
//!
//! - a font that is not a CFF-flavored sfnt (`OTTO`), a table directory that holds a table the font compiles do not write ([`COMPILED_TABLES`], since a shaper may read one, an AAT `morx` or `mort` in place of GSUB and GPOS among them) or whose tags are not in ascending order, and a table that starts inside the table directory (a NULL offset among them, which read-fonts reads as no table and a shaper as the table at the start of the file) or lies past the end of the file;
//! - a GSUB or GPOS table of another major version, of minor version 2 or more, or of minor version 1 with a FeatureVariations offset; a script list whose tags are not in ascending order; a language system that registers two features of one tag, of which a shaper applies only the first; a lookup type the specification does not define, and GSUB's type 8 (reverse chaining), which neither the compile nor the Latin features use; an extension lookup that wraps another extension or whose subtables are of two types; a subtable or a coverage, ClassDef or anchor of a format the specification does not define for it; feature params on a tag other than `size`, `ss01` to `ss20` and `cv01` to `cv99`, and params of those tags that run past their table;
//! - any field, record or array past the end of its table, and a NULL offset where the compile writes a table (every offset but a default language system's, a contextual or chained-context rule set's, and a cursive anchor's);
//! - a glyph id past the glyph order wherever a table names a glyph; a coverage whose glyphs are not in ascending glyph order, or whose ranges overlap, run backwards or do not count their coverage indices from 0; a ClassDef whose ranges overlap or run backwards, or that gives a class past the glyph count; a format-2 pair adjustment whose class counts pass what its ClassDefs define;
//! - a count that differs from the coverage it pairs with (a format-2 single substitution's substitutes, a multiple substitution's sequences, an alternate or ligature substitution's sets, a format-1 contextual or chained-context subtable's rule sets, a format-2 single adjustment's values, a format-1 pair adjustment's pair sets, a cursive attachment's records, a mark attachment's mark records and its base, ligature or mark2 records); a mark record with no anchor or a class past its attachment's class count; a pair set whose second glyphs are not in ascending order;
//! - a glyph that two subtables of one single substitution cover, of which a shaper applies the first; a ligature set that holds one component sequence twice, or that lists a ligature after one whose components are a prefix of its own, which a shaper, forming the first ligature of the set that matches, never forms, and the same of a glyph's ligatures joined across the subtables of one ligature substitution in subtable order, the order a shaper tries them in, falling through from a covering subtable none of whose ligatures matches to the next;
//! - a contextual or chained-context rule or format-3 subtable of no input glyph, and a ligature of no component;
//! - a ValueRecord with a device or variation-index field or a bit past the eight fields, and an anchor of format 3 with a device or variation-index offset;
//! - a cmap of a version other than 0; an encoding record other than the Unicode BMP (0, 3), full (0, 4) and variation (0, 5) records and the Windows BMP (3, 1) and full (3, 10) records, records not in ascending order, a subtable of another format than its record's (4, 12, 14), a subtable longer than the cmap, a format-4 subtable whose segments are not in ascending order, overlap, run backwards, end without the 0xFFFF segment or reach past their glyph index array, a format-12 subtable whose length is not its groups' or whose groups are not in ascending order, overlap, run backwards or pass U+10FFFF, two format-14 subtables, a format-14 subtable whose selectors or base characters are not in ascending order or that holds a base character in both the default and the non-default table of one selector, a format-4 and a format-12 subtable that map a BMP character differently, and a character or sequence mapped to a glyph past the glyph order;
//! - a `maxp` of a version other than 0.5, the CFF font's; an `hhea` of a version other than 1.0, or that counts no long metric or more than `maxp`'s glyphs; an `hmtx` shorter than its metrics; and an `OS/2` table of a version before 2, which holds no `usMaxContext`, or after 5;
//! - a GDEF of a version other than 1.0 and 1.2 (1.3 adds an item variation store, which the compile does not write), one that holds an attachment point list or a ligature caret list, which the compile does not write, a mark glyph sets table of a format other than 1 or of more sets than the font has glyphs, and a glyph class or mark attachment class definition or a mark glyph set's coverage that the rules above refuse for any ClassDef or coverage.
//!
//! The reader reads no other table and no other part of these: `head`, `name`, `post`, `gasp`, the rest of `OS/2` and `hhea`, and `hmtx`'s side bearings are [`crate::otf_tables`]'s, and it does not read GDEF past its glyph classes, mark attachment classes and mark glyph sets. It holds a table to what a shaper reads, not to what the build meant: a well-formed table that maps, positions or classes a glyph otherwise than the build intended reads without complaint, and [`crate::readback`]'s module docs say which of those read-back compares with the plan or the build's intent and which it does not check.
//!
//! The decoded tables hold what read-back's messages name: a ClassDef leaves out class 0, a subtable keeps the format its messages give (none for the substitution subtables, whose messages give no format), a contextual subtable is held as the chained-context subtable of no backtrack and no lookahead that matches what it matches, the cmap read-back reads characters through is the full Windows subtable when the font holds one and the BMP subtable otherwise, which map the same, and the format-14 subtable's default sequences are kept beside its others.

use read_fonts::tables::cmap::{Cmap4, Cmap12, Cmap14, PlatformId};
use read_fonts::tables::gpos::{
    AnchorTable, BaseArray, CursivePosFormat1, LigatureArray, LigatureAttach, Mark2Array,
    MarkArray, MarkBasePosFormat1, MarkLigPosFormat1, MarkMarkPosFormat1, PairPos, PairSet,
    SinglePos, ValueFormat, ValueRecord,
};
use read_fonts::tables::gsub::{
    AlternateSet, AlternateSubstFormat1, Ligature as GsubLigature, LigatureSet,
    LigatureSubstFormat1, MultipleSubstFormat1, Sequence as GsubSequence, SingleSubst,
};
use read_fonts::tables::layout::{
    ChainedClassSequenceRule, ChainedClassSequenceRuleSet, ChainedSequenceContext,
    ChainedSequenceRule, ChainedSequenceRuleSet, ClassDef as RawClassDef, ClassSequenceRule,
    ClassSequenceRuleSet, CoverageTable, Feature as RawFeature, FeatureList, FeatureParams,
    LangSys as RawLangSys, Lookup as RawLookup, LookupList, Script as RawScript, ScriptList,
    SequenceContext, SequenceLookupRecord, SequenceRule, SequenceRuleSet,
};
use read_fonts::types::{BigEndian, GlyphId16, Nullable, Offset16, Tag};
use read_fonts::{FontData, FontRead, FontRef, MinByteRange, ReadError, TableProvider};

use ams_kernel::hash::HashMap;

/// A glyph: an index into [`Glyphs`]' names. The glyphs of the font's glyph order come first, each at its glyph id; then every name the plan holds that the font does not, in the order it is met.
pub type Sym = u32;

/// The glyph names read-back meets, interned, with the font's glyph order first.
#[derive(Clone, Debug, Default)]
pub struct Glyphs {
    names: Vec<String>,
    index: HashMap<String, Sym>,
    order: usize,
}

impl Glyphs {
    /// The glyph order, refused when it names a glyph twice, which no font compile writes.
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

    /// The glyph of the order a glyph id names, refused past the order.
    pub fn gid(&self, gid: u32) -> Result<Sym, String> {
        if usize::try_from(gid).is_ok_and(|at| at < self.order) {
            return Ok(gid);
        }
        Err(format!(
            "a table names glyph {gid}, past the {} glyphs of the font",
            self.order
        ))
    }

    fn gid16(&self, gid: BigEndian<GlyphId16>) -> Result<Sym, String> {
        self.gid(u32::from(gid.get().to_u16()))
    }

    fn gids(&self, gids: &[BigEndian<GlyphId16>]) -> Result<Vec<Sym>, String> {
        gids.iter().map(|gid| self.gid16(*gid)).collect()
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

    /// The glyph id of the glyph of the order `name` names, or none when the font holds none.
    pub fn gid_of(&self, name: &str) -> Option<usize> {
        self.find(name)
            .and_then(|sym| usize::try_from(sym).ok())
            .filter(|gid| *gid < self.order)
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

/// A read error in `what`, as a refusal.
fn read(what: &str) -> impl Fn(ReadError) -> String + '_ {
    move |error| format!("{what} does not read: {error}")
}

/// A tag's four bytes, each a Latin-1 character.
pub fn tag_text(tag: [u8; 4]) -> String {
    tag.iter().map(|byte| char::from(*byte)).collect()
}

/// The tables the font compile writes into a Senior ([`crate::font_tables`]), the only tables a font read-back reads may hold, the layout tables present only when the feature text gives them. A shaper reads some tables it does not find here, `morx` and `mort` among them, in place of GSUB and GPOS, so a table outside the list is refused rather than passed over.
pub const COMPILED_TABLES: [&[u8; 4]; 13] = [
    b"CFF ", b"GDEF", b"GPOS", b"GSUB", b"OS/2", b"cmap", b"gasp", b"head", b"hhea", b"hmtx",
    b"maxp", b"name", b"post",
];

/// A font's table directory: its tags among [`COMPILED_TABLES`] and in ascending order, and every table past the directory and inside the file.
pub struct Sfnt<'a> {
    font: FontRef<'a>,
}

impl<'a> Sfnt<'a> {
    pub fn parse(data: &'a [u8]) -> Result<Self, String> {
        let font = FontRef::new(data).map_err(read("its table directory"))?;
        let directory = font.table_directory();
        if directory.sfnt_version() != u32::from_be_bytes(*b"OTTO") {
            return Err(
                "it is not a CFF-flavored OpenType font (its sfnt version is not OTTO), the only kind the font compile writes"
                    .to_owned(),
            );
        }
        let records = directory.table_records();
        if records
            .windows(2)
            .any(|pair| pair[0].tag() >= pair[1].tag())
        {
            return Err(
                "its table directory's tags are not in ascending order, as the font compile writes them"
                    .to_owned(),
            );
        }
        let directory_end = 12 + 16 * records.len() as u64;
        for record in records {
            let tag = record.tag().to_be_bytes();
            if !COMPILED_TABLES.contains(&&tag) {
                return Err(format!(
                    "its table directory holds a {} table, which the font compiles do not write",
                    tag_text(tag)
                ));
            }
            if u64::from(record.offset()) < directory_end {
                return Err(format!(
                    "its {} table starts inside the table directory",
                    tag_text(record.tag().to_be_bytes())
                ));
            }
            let end = u64::from(record.offset()) + u64::from(record.length());
            if end > data.len() as u64 {
                return Err(format!(
                    "its {} table lies past the end of the file",
                    tag_text(record.tag().to_be_bytes())
                ));
            }
        }
        Ok(Self { font })
    }

    /// The bytes of the table `tag` names, or none when the font holds none.
    pub fn table(&self, tag: &[u8; 4]) -> Option<&'a [u8]> {
        self.font
            .table_data(Tag::new(tag))
            .map(|data| data.as_bytes())
    }

    /// The bytes of a table read-back needs, refused when absent.
    pub fn required(&self, tag: &[u8; 4]) -> Result<&'a [u8], String> {
        self.table(tag)
            .ok_or_else(|| format!("it has no {} table", tag_text(*tag)))
    }

    /// The font as read-fonts reads it, for the tables read through it.
    pub fn font(&self) -> &FontRef<'a> {
        &self.font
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

#[derive(Clone, Debug)]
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

/// A ClassDef: each glyph it gives a class other than 0, with that class, in glyph order.
#[derive(Clone, Debug, Default)]
pub struct ClassDef(pub Vec<(Sym, u16)>);

impl ClassDef {
    /// The highest class the ClassDef gives, 0 when it classes no glyph.
    pub fn top_class(&self) -> u16 {
        self.0.iter().map(|(_, class)| *class).max().unwrap_or(0)
    }
}

/// A contextual or chained-context rule of format 1 (`T` a glyph) or 2 (`T` a class): its backtrack nearest first, its input after the first, its lookahead, and its records; a contextual rule's backtrack and lookahead are empty.
#[derive(Clone, Debug)]
pub struct Rule<T> {
    pub backtrack: Vec<T>,
    pub input: Vec<T>,
    pub lookahead: Vec<T>,
    pub records: Vec<Record>,
}

/// A contextual or chained-context subtable (GSUB type 5 or 6, GPOS type 7 or 8) in its own format. A contextual subtable is held as the chained-context subtable of no backtrack and no lookahead that matches what it matches: its ClassDefs of format 2 for the two sides class no glyph.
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

/// A pair-adjustment subtable: per first glyph its pair records, or the two ClassDefs and the (first class, second class) pairs whose values move a glyph, with those values.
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
        moving: Vec<ClassPair>,
    },
}

/// A class pair whose values move a glyph: its first and second class, and the values its first and its second glyph take.
pub type ClassPair = (u16, u16, Option<Value>, Option<Value>);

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
    /// A multiple substitution's sequences in coverage order: each covered glyph with the glyphs it is replaced by, none for a deletion.
    MultipleSubst(Vec<(Sym, Vec<Sym>)>),
    AlternateSubst(Vec<(Sym, Vec<Sym>)>),
    /// Each first glyph with its ligatures in set order.
    LigatureSubst(Vec<(Sym, Vec<Ligature>)>),
    ContextSubst(Chain),
    ChainSubst(Chain),
    SinglePos {
        format: u16,
        value_format: u16,
        coverage: Vec<Sym>,
        /// One value for format 1, one per covered glyph for format 2.
        values: Vec<Option<Value>>,
    },
    PairPos(Pair),
    CursivePos {
        coverage: Vec<Sym>,
        /// One record per covered glyph.
        records: Vec<(Option<Anchor>, Option<Anchor>)>,
    },
    /// A mark attachment's marks and its bases (ligatures, second marks), each in coverage order, with each mark's class and anchor, and each base's anchor for each class, none where it gives the class none. A mark-to-ligature attachment's anchors, which no font of the build holds one of, are read and left out.
    MarkPos {
        kind: MarkKind,
        marks: Vec<Sym>,
        bases: Vec<Sym>,
        mark_anchors: Vec<(u16, Anchor)>,
        base_anchors: Vec<Vec<Option<Anchor>>>,
    },
    ContextPos(Chain),
    ChainPos(Chain),
}

impl Subtable {
    /// The subtable's kind, by the name read-back's messages give it.
    pub fn kind(&self) -> &'static str {
        match self {
            Subtable::SingleSubst(_) => "SingleSubst",
            Subtable::MultipleSubst(_) => "MultipleSubst",
            Subtable::AlternateSubst(_) => "AlternateSubst",
            Subtable::LigatureSubst(_) => "LigatureSubst",
            Subtable::ContextSubst(_) => "ContextSubst",
            Subtable::ChainSubst(_) => "ChainContextSubst",
            Subtable::SinglePos { .. } => "SinglePos",
            Subtable::PairPos(_) => "PairPos",
            Subtable::CursivePos { .. } => "CursivePos",
            Subtable::MarkPos { kind, .. } => match kind {
                MarkKind::Base => "MarkBasePos",
                MarkKind::Ligature => "MarkLigPos",
                MarkKind::Mark => "MarkMarkPos",
            },
            Subtable::ContextPos(_) => "ContextPos",
            Subtable::ChainPos(_) => "ChainContextPos",
        }
    }

    /// The subtable's format as read-back's messages give it: none for the substitution subtables, whose messages name no format.
    pub fn format(&self) -> Option<u16> {
        match self {
            Subtable::SingleSubst(_)
            | Subtable::MultipleSubst(_)
            | Subtable::AlternateSubst(_)
            | Subtable::LigatureSubst(_) => None,
            Subtable::ContextSubst(chain)
            | Subtable::ChainSubst(chain)
            | Subtable::ContextPos(chain)
            | Subtable::ChainPos(chain) => Some(chain.format()),
            Subtable::SinglePos { format, .. } => Some(*format),
            Subtable::PairPos(Pair::Glyphs { .. }) => Some(1),
            Subtable::PairPos(Pair::Classes { .. }) => Some(2),
            Subtable::CursivePos { .. } | Subtable::MarkPos { .. } => Some(1),
        }
    }

    /// The contextual or chained-context subtable this is, in either table.
    pub fn chain(&self) -> Option<&Chain> {
        match self {
            Subtable::ContextSubst(chain)
            | Subtable::ChainSubst(chain)
            | Subtable::ContextPos(chain)
            | Subtable::ChainPos(chain) => Some(chain),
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

/// `what` with its indefinite article.
fn article(what: &str) -> String {
    let vowel = what.starts_with(['a', 'e', 'i', 'o', 'u']);
    format!("{} {what}", if vowel { "an" } else { "a" })
}

fn unknown(what: &str, format: u16) -> String {
    format!(
        "{} of format {format}, which the specification does not define",
        article(what)
    )
}

/// Refuses a table any of whose fields or arrays lies past its data, which read-fonts would read as 0 or as an empty array.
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

/// The data from `offset` on, refused when the offset is NULL or lies past the data.
fn split<'a>(data: FontData<'a>, offset: u32, what: &str) -> Result<FontData<'a>, String> {
    if offset == 0 {
        return Err(format!(
            "{what} has a NULL offset where the font compile writes a table"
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

/// The table `offset` names from the start of `data`, read whole, or none when the offset is NULL.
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

/// Refuses a subtable of a single-format type whose format word is not 1, which read-fonts reads as format 1 whatever the word says.
fn format_one(data: FontData<'_>, what: &str) -> Result<(), String> {
    match data.read_at::<u16>(0).map_err(read(what))? {
        1 => Ok(()),
        format => Err(unknown(what, format)),
    }
}

/// Refuses a table whose format word is none of `formats`, before read-fonts reads it as a format of its own or of a later specification.
fn one_of(data: FontData<'_>, formats: &[u16], what: &str) -> Result<(), String> {
    let format = data.read_at::<u16>(0).map_err(read(what))?;
    if !formats.contains(&format) {
        return Err(unknown(what, format));
    }
    Ok(())
}

/// Refuses a count that is not its coverage's.
fn paired(count: usize, covered: usize, what: &str) -> Result<(), String> {
    if count != covered {
        return Err(format!(
            "{what} holds {count} for its {covered} covered glyphs"
        ));
    }
    Ok(())
}

/// The glyphs of the coverage table at the start of `data`, in coverage order: a format-1 coverage's glyphs in ascending glyph order, and a format-2 coverage's ranges, in ascending glyph order and apart, taken in the order of their start coverage indices, which count every covered glyph once from 0. The order pairs each glyph with its subtable's records, as a shaper pairs them; the Mono fonts' coverages, renumbered after their compile, hold their ranges' indices out of glyph order.
fn coverage_at(data: FontData<'_>, glyphs: &Glyphs) -> Result<Vec<Sym>, String> {
    let order = glyphs.order_len();
    one_of(data, &[1, 2], "coverage table")?;
    match read_whole::<CoverageTable>(data, (), "a coverage table")? {
        CoverageTable::Format1(table) => {
            let covered = glyphs.gids(table.glyph_array())?;
            if covered.windows(2).any(|pair| pair[0] >= pair[1]) {
                return Err("a coverage's glyphs are not in ascending glyph order".to_owned());
            }
            Ok(covered)
        }
        CoverageTable::Format2(table) => {
            let mut ranges: Vec<(u16, u16, u16)> = Vec::new();
            for range in table.range_records() {
                let (start, end) = (
                    range.start_glyph_id().to_u16(),
                    range.end_glyph_id().to_u16(),
                );
                if end < start || usize::from(end) >= order {
                    return Err(format!(
                        "a coverage range runs from glyph {start} to {end}, which ends before it starts or past the {order} glyphs of the font"
                    ));
                }
                if ranges.last().is_some_and(|last| last.2 >= start) {
                    return Err(
                        "a coverage's ranges overlap or are not in ascending glyph order"
                            .to_owned(),
                    );
                }
                ranges.push((range.start_coverage_index(), start, end));
            }
            ranges.sort_unstable();
            let mut covered: Vec<Sym> = Vec::new();
            for (index, start, end) in ranges {
                if usize::from(index) != covered.len() {
                    return Err(
                        "a coverage's ranges do not count their coverage indices once each from 0"
                            .to_owned(),
                    );
                }
                covered.extend((start..=end).map(u32::from));
            }
            Ok(covered)
        }
        _ => unreachable!("the format word was checked"),
    }
}

/// The glyphs of the coverage table `offset` names from the start of `data`.
fn coverage(data: FontData<'_>, offset: u32, glyphs: &Glyphs) -> Result<Vec<Sym>, String> {
    coverage_at(split(data, offset, "a coverage table")?, glyphs)
}

/// The ClassDef at the start of `data`: each glyph it classes other than 0, in glyph order.
fn class_def_at(data: FontData<'_>, glyphs: &Glyphs) -> Result<ClassDef, String> {
    let order = glyphs.order_len();
    one_of(data, &[1, 2], "ClassDef")?;
    let past = |class: u16| -> Result<(), String> {
        if usize::from(class) > order {
            return Err(format!(
                "a ClassDef gives the class {class}, past the font's {order} glyphs"
            ));
        }
        Ok(())
    };
    let mut entries: Vec<(Sym, u16)> = Vec::new();
    match read_whole::<RawClassDef>(data, (), "a ClassDef")? {
        RawClassDef::Format1(table) => {
            let start = usize::from(table.start_glyph_id().to_u16());
            let values = table.class_value_array();
            if start + values.len() > order {
                return Err(format!("a ClassDef classes glyphs past the font's {order}"));
            }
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
        }
        RawClassDef::Format2(table) => {
            let mut last: Option<u16> = None;
            for range in table.class_range_records() {
                let (start, end, class) = (
                    range.start_glyph_id().to_u16(),
                    range.end_glyph_id().to_u16(),
                    range.class(),
                );
                if end < start
                    || usize::from(end) >= order
                    || last.is_some_and(|last| start <= last)
                {
                    return Err(format!(
                        "a ClassDef range runs from glyph {start} to {end}, which ends before it starts, past the {order} glyphs of the font or over the range before it"
                    ));
                }
                last = Some(end);
                past(class)?;
                if class != 0 {
                    entries.extend((start..=end).map(|gid| (u32::from(gid), class)));
                }
            }
        }
        #[allow(unreachable_patterns)]
        _ => unreachable!("the format word was checked"),
    }
    Ok(ClassDef(entries))
}

/// The ClassDef `offset` names from the start of `data`.
fn class_def(data: FontData<'_>, offset: u32, glyphs: &Glyphs) -> Result<ClassDef, String> {
    class_def_at(split(data, offset, "a ClassDef")?, glyphs)
}

fn records(found: &[SequenceLookupRecord]) -> Vec<Record> {
    found
        .iter()
        .map(|record| (record.sequence_index(), record.lookup_list_index()))
        .collect()
}

/// Refuses an input glyph count of 0: a rule (`what`) must hold its input glyph.
fn input_count(count: u16, what: &str) -> Result<(), String> {
    if count == 0 {
        return Err(format!("{what} has no input glyph"));
    }
    Ok(())
}

/// A contextual subtable of any of the three formats, held as the chained-context subtable of no backtrack and no lookahead that matches what it matches.
fn context(data: FontData<'_>, glyphs: &Glyphs) -> Result<Chain, String> {
    one_of(data, &[1, 2, 3], "contextual subtable")?;
    match read_whole::<SequenceContext>(data, (), "a contextual subtable")? {
        SequenceContext::Format1(table) => {
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.seq_rule_set_offsets();
            paired(
                offsets.len(),
                covered.len(),
                "a format-1 contextual subtable's rule sets",
            )?;
            let mut sets = Vec::with_capacity(offsets.len());
            for offset in offsets {
                let Some(set) = nullable::<SequenceRuleSet>(
                    table.offset_data(),
                    offset.get().offset().to_u32(),
                    (),
                    "a contextual rule set",
                )?
                else {
                    sets.push(None);
                    continue;
                };
                let mut rules = Vec::new();
                for offset in set.seq_rule_offsets() {
                    let rule: SequenceRule = follow(
                        set.offset_data(),
                        offset.get().to_u32(),
                        (),
                        "a contextual rule",
                    )?;
                    input_count(rule.glyph_count(), "a contextual rule")?;
                    rules.push(Rule {
                        backtrack: Vec::new(),
                        input: glyphs.gids(rule.input_sequence())?,
                        lookahead: Vec::new(),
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
        SequenceContext::Format2(table) => {
            let data = table.offset_data();
            let covered = coverage(data, table.coverage_offset().to_u32(), glyphs)?;
            let input = class_def(data, table.class_def_offset().to_u32(), glyphs)?;
            let mut sets = Vec::new();
            for offset in table.class_seq_rule_set_offsets() {
                let Some(set) = nullable::<ClassSequenceRuleSet>(
                    data,
                    offset.get().offset().to_u32(),
                    (),
                    "a contextual class rule set",
                )?
                else {
                    sets.push(None);
                    continue;
                };
                let mut rules = Vec::new();
                for offset in set.class_seq_rule_offsets() {
                    let rule: ClassSequenceRule = follow(
                        set.offset_data(),
                        offset.get().to_u32(),
                        (),
                        "a contextual class rule",
                    )?;
                    input_count(rule.glyph_count(), "a contextual rule")?;
                    rules.push(Rule {
                        backtrack: Vec::new(),
                        input: rule
                            .input_sequence()
                            .iter()
                            .map(|class| class.get())
                            .collect(),
                        lookahead: Vec::new(),
                        records: records(rule.seq_lookup_records()),
                    });
                }
                sets.push(Some(rules));
            }
            Ok(Chain::Classes {
                coverage: covered,
                backtrack: ClassDef::default(),
                input,
                lookahead: ClassDef::default(),
                sets,
            })
        }
        SequenceContext::Format3(table) => {
            input_count(table.glyph_count(), "a contextual rule")?;
            let data = table.offset_data();
            Ok(Chain::Coverages {
                backtrack: Vec::new(),
                input: table
                    .coverage_offsets()
                    .iter()
                    .map(|offset| coverage(data, offset.get().to_u32(), glyphs))
                    .collect::<Result<_, _>>()?,
                lookahead: Vec::new(),
                records: records(table.seq_lookup_records()),
            })
        }
        #[allow(unreachable_patterns)]
        _ => Err(unknown(
            "contextual subtable",
            data.read_at::<u16>(0).unwrap_or(0),
        )),
    }
}

/// A chained-context subtable of any of the three formats.
fn chain(data: FontData<'_>, glyphs: &Glyphs) -> Result<Chain, String> {
    match read_whole::<ChainedSequenceContext>(data, (), "a chained-context subtable")? {
        ChainedSequenceContext::Format1(table) => {
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.chained_seq_rule_set_offsets();
            paired(
                offsets.len(),
                covered.len(),
                "a format-1 chained-context subtable's rule sets",
            )?;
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
                    input_count(rule.input_glyph_count(), "a chained-context rule")?;
                    rules.push(Rule {
                        backtrack: glyphs.gids(rule.backtrack_sequence())?,
                        input: glyphs.gids(rule.input_sequence())?,
                        lookahead: glyphs.gids(rule.lookahead_sequence())?,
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
            let data = table.offset_data();
            let covered = coverage(data, table.coverage_offset().to_u32(), glyphs)?;
            let backtrack = class_def(data, table.backtrack_class_def_offset().to_u32(), glyphs)?;
            let input = class_def(data, table.input_class_def_offset().to_u32(), glyphs)?;
            let lookahead = class_def(data, table.lookahead_class_def_offset().to_u32(), glyphs)?;
            let mut sets = Vec::new();
            for offset in table.chained_class_seq_rule_set_offsets() {
                let Some(set) = nullable::<ChainedClassSequenceRuleSet>(
                    data,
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
                    input_count(rule.input_glyph_count(), "a chained-context rule")?;
                    let classes = |found: &[BigEndian<u16>]| -> Vec<u16> {
                        found.iter().map(|class| class.get()).collect()
                    };
                    rules.push(Rule {
                        backtrack: classes(rule.backtrack_sequence()),
                        input: classes(rule.input_sequence()),
                        lookahead: classes(rule.lookahead_sequence()),
                        records: records(rule.seq_lookup_records()),
                    });
                }
                sets.push(Some(rules));
            }
            Ok(Chain::Classes {
                coverage: covered,
                backtrack,
                input,
                lookahead,
                sets,
            })
        }
        ChainedSequenceContext::Format3(table) => {
            input_count(table.input_glyph_count(), "a chained-context rule")?;
            let data = table.offset_data();
            let side = |offsets: &[BigEndian<Offset16>]| -> Result<Vec<Vec<Sym>>, String> {
                offsets
                    .iter()
                    .map(|offset| coverage(data, offset.get().to_u32(), glyphs))
                    .collect()
            };
            Ok(Chain::Coverages {
                backtrack: side(table.backtrack_coverage_offsets())?,
                input: side(table.input_coverage_offsets())?,
                lookahead: side(table.lookahead_coverage_offsets())?,
                records: records(table.seq_lookup_records()),
            })
        }
        #[allow(unreachable_patterns)]
        _ => Err(unknown(
            "chained-context subtable",
            data.read_at::<u16>(0).unwrap_or(0),
        )),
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

/// A mark array, held to its coverage: a record for each covered mark, each with an anchor and a class under the attachment's class count, as (class, anchor) pairs.
fn mark_array(
    data: FontData<'_>,
    offset: u32,
    covered: usize,
    classes: u16,
) -> Result<Vec<(u16, Anchor)>, String> {
    let array: MarkArray = follow(data, offset, (), "a mark array")?;
    let records = array.mark_records();
    paired(records.len(), covered, "a mark array's records")?;
    let mut found = Vec::with_capacity(records.len());
    for record in records {
        if record.mark_class() >= classes {
            return Err(format!(
                "a mark record gives the class {}, past its attachment's {classes} classes",
                record.mark_class()
            ));
        }
        let anchor = anchor(array.offset_data(), record.mark_anchor_offset().to_u32())?
            .ok_or("a mark record has a NULL anchor offset")?;
        found.push((record.mark_class(), anchor));
    }
    Ok(found)
}

/// Every anchor a base, ligature-component or mark2 record names, any of them NULL, as a class no glyph of the row takes.
fn anchors(
    data: FontData<'_>,
    offsets: &[BigEndian<Nullable<Offset16>>],
) -> Result<Vec<Option<Anchor>>, String> {
    offsets
        .iter()
        .map(|offset| anchor(data, offset.get().offset().to_u32()))
        .collect()
}

/// How a list of ligatures, in the order a shaper tries them, holds one it never forms.
#[derive(Debug, PartialEq, Eq)]
enum Shadowed {
    /// A component sequence given twice: a shaper forms the first.
    Twice,
    /// A ligature listed after one whose components are a prefix of its own: a shaper forms the shorter.
    Prefix,
}

/// Whether ligatures' component sequences, in the order a shaper tries them, give one sequence twice or list one after a prefix of it. Sorted, equal sequences sit side by side, and the sequences that are a prefix of one come before it, each a prefix of the next, so one pass with a stack of them finds the earliest in the shaper's order of a sequence's prefixes.
fn shadowed(sequences: &[&[Sym]]) -> Option<Shadowed> {
    let mut order: Vec<usize> = (0..sequences.len()).collect();
    order.sort_by(|one, other| sequences[*one].cmp(sequences[*other]));
    if order
        .windows(2)
        .any(|pair| sequences[pair[0]] == sequences[pair[1]])
    {
        return Some(Shadowed::Twice);
    }
    // Each entry: a sequence, and the earliest position among it and the entries under it, every one a prefix of it.
    let mut prefixes: Vec<(usize, usize)> = Vec::new();
    for index in order {
        while prefixes
            .last()
            .is_some_and(|(top, _)| !sequences[index].starts_with(sequences[*top]))
        {
            prefixes.pop();
        }
        let earliest = prefixes
            .last()
            .map_or(usize::MAX, |(_, earliest)| *earliest);
        if earliest < index {
            return Some(Shadowed::Prefix);
        }
        prefixes.push((index, earliest.min(index)));
    }
    None
}

/// A lookup type the specification defines and read-back does not read: GSUB's type 8, reverse chaining, the one type neither the font compile nor the Latin features use.
fn unsupported(table: Table, kind: u16) -> String {
    let named = match (table, kind) {
        (Table::Gsub, 8) => " (reverse chaining)",
        _ => "",
    };
    format!(
        "a {} lookup of type {kind}{named}, which read-back does not read",
        table.name()
    )
}

/// One subtable of lookup type `kind` in `table`.
fn subtable(
    table: Table,
    kind: u16,
    data: FontData<'_>,
    glyphs: &Glyphs,
) -> Result<Subtable, String> {
    match (table, kind) {
        (Table::Gsub, 1) => match read_whole::<SingleSubst>(data, (), "a single substitution")? {
            SingleSubst::Format1(table) => {
                let covered = coverage(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let delta = i32::from(table.delta_glyph_id());
                let mut pairs = Vec::with_capacity(covered.len());
                for sym in covered {
                    let target = (i32::try_from(sym).expect("a glyph id fits i32") + delta)
                        .rem_euclid(65536);
                    pairs.push((sym, glyphs.gid(target.unsigned_abs())?));
                }
                Ok(Subtable::SingleSubst(pairs))
            }
            SingleSubst::Format2(table) => {
                let covered = coverage(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let substitutes = glyphs.gids(table.substitute_glyph_ids())?;
                paired(
                    substitutes.len(),
                    covered.len(),
                    "a format-2 single substitution's substitutes",
                )?;
                Ok(Subtable::SingleSubst(
                    covered.into_iter().zip(substitutes).collect(),
                ))
            }
            #[allow(unreachable_patterns)]
            _ => Err(unknown(
                "single substitution",
                data.read_at::<u16>(0).unwrap_or(0),
            )),
        },
        (Table::Gsub, 2) => {
            format_one(data, "multiple substitution")?;
            let table: MultipleSubstFormat1 = read_whole(data, (), "a multiple substitution")?;
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.sequence_offsets();
            paired(
                offsets.len(),
                covered.len(),
                "a multiple substitution's sequences",
            )?;
            let mut sequences = Vec::with_capacity(covered.len());
            for (glyph, offset) in covered.into_iter().zip(offsets) {
                let sequence: GsubSequence =
                    follow(table.offset_data(), offset.get().to_u32(), (), "a sequence")?;
                sequences.push((glyph, glyphs.gids(sequence.substitute_glyph_ids())?));
            }
            Ok(Subtable::MultipleSubst(sequences))
        }
        (Table::Gsub, 3) => {
            format_one(data, "alternate substitution")?;
            let table: AlternateSubstFormat1 = read_whole(data, (), "an alternate substitution")?;
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.alternate_set_offsets();
            paired(
                offsets.len(),
                covered.len(),
                "an alternate substitution's sets",
            )?;
            let mut sets = Vec::with_capacity(covered.len());
            for (glyph, offset) in covered.into_iter().zip(offsets) {
                let set: AlternateSet = follow(
                    table.offset_data(),
                    offset.get().to_u32(),
                    (),
                    "an alternate set",
                )?;
                sets.push((glyph, glyphs.gids(set.alternate_glyph_ids())?));
            }
            Ok(Subtable::AlternateSubst(sets))
        }
        (Table::Gsub, 4) => {
            format_one(data, "ligature substitution")?;
            let table: LigatureSubstFormat1 = read_whole(data, (), "a ligature substitution")?;
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let offsets = table.ligature_set_offsets();
            paired(
                offsets.len(),
                covered.len(),
                "a ligature substitution's sets",
            )?;
            let mut sets = Vec::with_capacity(covered.len());
            for (first, offset) in covered.into_iter().zip(offsets) {
                let set: LigatureSet = follow(
                    table.offset_data(),
                    offset.get().to_u32(),
                    (),
                    "a ligature set",
                )?;
                let mut found: Vec<Ligature> = Vec::new();
                for offset in set.ligature_offsets() {
                    let ligature: GsubLigature =
                        follow(set.offset_data(), offset.get().to_u32(), (), "a ligature")?;
                    if ligature.component_count() == 0 {
                        return Err("a ligature has no component".to_owned());
                    }
                    found.push(Ligature {
                        glyph: glyphs.gid(u32::from(ligature.ligature_glyph().to_u16()))?,
                        components: glyphs.gids(ligature.component_glyph_ids())?,
                    });
                }
                let sequences: Vec<&[Sym]> = found
                    .iter()
                    .map(|ligature| ligature.components.as_slice())
                    .collect();
                match shadowed(&sequences) {
                    Some(Shadowed::Twice) => {
                        return Err(format!(
                            "the ligature set of {} holds one component sequence twice",
                            glyphs.name(first)
                        ));
                    }
                    Some(Shadowed::Prefix) => {
                        return Err(format!(
                            "the ligature set of {} lists a ligature after one whose components are a prefix of its own, which a shaper, forming the first ligature of the set that matches, never forms",
                            glyphs.name(first)
                        ));
                    }
                    None => {}
                }
                sets.push((first, found));
            }
            Ok(Subtable::LigatureSubst(sets))
        }
        (Table::Gsub, 5) => Ok(Subtable::ContextSubst(context(data, glyphs)?)),
        (Table::Gsub, 6) => Ok(Subtable::ChainSubst(chain(data, glyphs)?)),
        (Table::Gpos, 7) => Ok(Subtable::ContextPos(context(data, glyphs)?)),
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
                let covered = coverage(
                    table.offset_data(),
                    table.coverage_offset().to_u32(),
                    glyphs,
                )?;
                let values: Vec<Option<Value>> = table
                    .value_records()
                    .iter()
                    .map(|record| {
                        record
                            .map_err(read("a ValueRecord"))
                            .and_then(|record| value(&record))
                    })
                    .collect::<Result<_, _>>()?;
                paired(
                    values.len(),
                    covered.len(),
                    "a format-2 single adjustment's values",
                )?;
                Ok(Subtable::SinglePos {
                    format: 2,
                    value_format,
                    coverage: covered,
                    values,
                })
            }
            #[allow(unreachable_patterns)]
            _ => Err(unknown(
                "single adjustment",
                data.read_at::<u16>(0).unwrap_or(0),
            )),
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
                let offsets = table.pair_set_offsets();
                paired(
                    offsets.len(),
                    covered.len(),
                    "a format-1 pair adjustment's pair sets",
                )?;
                let mut sets = Vec::with_capacity(offsets.len());
                for offset in offsets {
                    let set: PairSet = follow(
                        table.offset_data(),
                        offset.get().to_u32(),
                        (table.value_format1(), table.value_format2()),
                        "a pair set",
                    )?;
                    let mut found: Vec<PairRecord> = Vec::new();
                    for record in set.pair_value_records().iter() {
                        let record = record.map_err(read("a pair value record"))?;
                        let second = glyphs.gid(u32::from(record.second_glyph().to_u16()))?;
                        if found.last().is_some_and(|last| last.0 >= second) {
                            return Err(
                                "a pair set's second glyphs are not in ascending glyph order"
                                    .to_owned(),
                            );
                        }
                        found.push((
                            second,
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
                                one,
                                two,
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
            #[allow(unreachable_patterns)]
            _ => Err(unknown(
                "pair adjustment",
                data.read_at::<u16>(0).unwrap_or(0),
            )),
        },
        (Table::Gpos, 3) => {
            format_one(data, "cursive attachment")?;
            let table: CursivePosFormat1 = read_whole(data, (), "a cursive attachment")?;
            let covered = coverage(
                table.offset_data(),
                table.coverage_offset().to_u32(),
                glyphs,
            )?;
            let found = table.entry_exit_record();
            paired(
                found.len(),
                covered.len(),
                "a cursive attachment's entry and exit records",
            )?;
            let mut records = Vec::with_capacity(found.len());
            for record in found {
                records.push((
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
                records,
            })
        }
        (Table::Gpos, 4) => {
            format_one(data, "mark-to-base attachment")?;
            let table: MarkBasePosFormat1 = read_whole(data, (), "a mark-to-base attachment")?;
            let data = table.offset_data();
            let classes = table.mark_class_count();
            let marks = coverage(data, table.mark_coverage_offset().to_u32(), glyphs)?;
            let bases = coverage(data, table.base_coverage_offset().to_u32(), glyphs)?;
            let mark_anchors = mark_array(
                data,
                table.mark_array_offset().to_u32(),
                marks.len(),
                classes,
            )?;
            let array: BaseArray = follow(
                data,
                table.base_array_offset().to_u32(),
                classes,
                "a base array",
            )?;
            let rows = array.base_records();
            paired(rows.len(), bases.len(), "a base array's records")?;
            let mut base_anchors = Vec::with_capacity(rows.len());
            for row in rows.iter() {
                let row = row.map_err(read("a base record"))?;
                base_anchors.push(anchors(array.offset_data(), row.base_anchor_offsets())?);
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Base,
                marks,
                bases,
                mark_anchors,
                base_anchors,
            })
        }
        (Table::Gpos, 5) => {
            format_one(data, "mark-to-ligature attachment")?;
            let table: MarkLigPosFormat1 = read_whole(data, (), "a mark-to-ligature attachment")?;
            let data = table.offset_data();
            let classes = table.mark_class_count();
            let marks = coverage(data, table.mark_coverage_offset().to_u32(), glyphs)?;
            let bases = coverage(data, table.ligature_coverage_offset().to_u32(), glyphs)?;
            let mark_anchors = mark_array(
                data,
                table.mark_array_offset().to_u32(),
                marks.len(),
                classes,
            )?;
            let array: LigatureArray = follow(
                data,
                table.ligature_array_offset().to_u32(),
                classes,
                "a ligature array",
            )?;
            let attaches = array.ligature_attach_offsets();
            paired(
                attaches.len(),
                bases.len(),
                "a ligature array's attachments",
            )?;
            for offset in attaches {
                let attach: LigatureAttach = follow(
                    array.offset_data(),
                    offset.get().to_u32(),
                    classes,
                    "a ligature attachment",
                )?;
                for row in attach.component_records().iter() {
                    let row = row.map_err(read("a component record"))?;
                    anchors(attach.offset_data(), row.ligature_anchor_offsets())?;
                }
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Ligature,
                marks,
                bases,
                mark_anchors,
                base_anchors: Vec::new(),
            })
        }
        (Table::Gpos, 6) => {
            format_one(data, "mark-to-mark attachment")?;
            let table: MarkMarkPosFormat1 = read_whole(data, (), "a mark-to-mark attachment")?;
            let data = table.offset_data();
            let classes = table.mark_class_count();
            let marks = coverage(data, table.mark1_coverage_offset().to_u32(), glyphs)?;
            let bases = coverage(data, table.mark2_coverage_offset().to_u32(), glyphs)?;
            let mark_anchors = mark_array(
                data,
                table.mark1_array_offset().to_u32(),
                marks.len(),
                classes,
            )?;
            let array: Mark2Array = follow(
                data,
                table.mark2_array_offset().to_u32(),
                classes,
                "a mark2 array",
            )?;
            let rows = array.mark2_records();
            paired(rows.len(), bases.len(), "a mark2 array's records")?;
            let mut base_anchors = Vec::with_capacity(rows.len());
            for row in rows.iter() {
                let row = row.map_err(read("a mark2 record"))?;
                base_anchors.push(anchors(array.offset_data(), row.mark2_anchor_offsets())?);
            }
            Ok(Subtable::MarkPos {
                kind: MarkKind::Mark,
                marks,
                bases,
                mark_anchors,
                base_anchors,
            })
        }
        _ => Err(unsupported(table, kind)),
    }
}

/// Whether a feature of the tag holds params: `size`, `ss01` to `ss20` and `cv01` to `cv99`.
fn holds_params(tag: [u8; 4]) -> bool {
    let number = tag[2..]
        .iter()
        .all(u8::is_ascii_digit)
        .then(|| (tag[2] - b'0') * 10 + (tag[3] - b'0'));
    &tag == b"size"
        || (&tag[..2] == b"ss" && number.is_some_and(|number| (1..=20).contains(&number)))
        || (&tag[..2] == b"cv" && number.is_some_and(|number| (1..=99).contains(&number)))
}

/// A feature's params, read whole for a tag that holds them, and refused on any other tag.
fn feature_params(feature: &RawFeature<'_>, tag: Tag) -> Result<(), String> {
    let offset = feature.feature_params_offset().offset().to_u32();
    if offset == 0 {
        return Ok(());
    }
    if !holds_params(tag.to_be_bytes()) {
        return Err(format!(
            "its {} feature holds params, which no feature of that tag holds",
            tag_text(tag.to_be_bytes())
        ));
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

/// The `required` of a language system that requires no feature.
const NO_FEATURE: u16 = 0xFFFF;

/// The first glyph that two subtables of a single substitution cover, with the two subtables' positions: a shaper applies the first subtable that covers a glyph, and read-back compares the substitutions as one mapping.
fn covered_twice(subtables: &[Subtable]) -> Option<(Sym, usize, usize)> {
    let mut first: HashMap<Sym, usize> = HashMap::default();
    for (position, subtable) in subtables.iter().enumerate() {
        let Subtable::SingleSubst(pairs) = subtable else {
            return None;
        };
        for (glyph, _) in pairs {
            if let Some(earlier) = first.insert(*glyph, position) {
                return Some((*glyph, earlier, position));
            }
        }
    }
    None
}

/// Refuses a ligature substitution whose ligatures of one first glyph, joined across its subtables in subtable order, give a component sequence twice or list a ligature after one whose components are a prefix of its own. A shaper tries a subtable that covers the glyph and falls through to the next when none of its ligatures matches, so it tries the joined list in that order, forming the first that matches; read-back compares the ligatures as one mapping.
fn ligatures_across_subtables(subtables: &[Subtable], glyphs: &Glyphs) -> Result<(), String> {
    let mut joined: HashMap<Sym, Vec<&[Sym]>> = HashMap::default();
    let mut order: Vec<Sym> = Vec::new();
    for subtable in subtables {
        let Subtable::LigatureSubst(sets) = subtable else {
            return Ok(());
        };
        for (first, ligatures) in sets {
            let held = joined.entry(*first).or_insert_with(|| {
                order.push(*first);
                Vec::new()
            });
            held.extend(
                ligatures
                    .iter()
                    .map(|ligature| ligature.components.as_slice()),
            );
        }
    }
    for first in order {
        let shadow = match shadowed(&joined[&first]) {
            Some(Shadowed::Twice) => {
                "hold one component sequence twice, of which a shaper forms the first"
            }
            Some(Shadowed::Prefix) => {
                "list a ligature after one whose components are a prefix of its own, which a shaper never forms"
            }
            None => continue,
        };
        return Err(format!(
            "the ligatures of {}, joined across its subtables in the order a shaper tries them, {shadow}",
            glyphs.name(first)
        ));
    }
    Ok(())
}

/// Reads a GSUB or GPOS table whole.
pub fn layout(table: Table, bytes: &[u8], glyphs: &Glyphs) -> Result<Layout, String> {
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
    let records = scripts.script_records();
    if records
        .windows(2)
        .any(|pair| pair[0].script_tag() >= pair[1].script_tag())
    {
        return Err(format!(
            "its {name} script list's tags are not in ascending order"
        ));
    }
    let mut decoded_scripts = Vec::new();
    // Every language system, by its script's tag and its own label, with the features it registers.
    let mut systems: Vec<(String, String, LangSys)> = Vec::new();
    let lang_sys = |lang: RawLangSys| LangSys {
        required: lang.required_feature_index(),
        features: lang
            .feature_indices()
            .iter()
            .map(|index| index.get())
            .collect(),
    };
    for record in records {
        let script: RawScript = follow(
            scripts.offset_data(),
            record.script_offset().to_u32(),
            (),
            "a script",
        )?;
        let tag = tag_text(record.script_tag().to_be_bytes());
        let default = nullable::<RawLangSys>(
            script.offset_data(),
            script.default_lang_sys_offset().offset().to_u32(),
            (),
            "a default language system",
        )?
        .map(lang_sys);
        if let Some(default) = &default {
            systems.push((tag.clone(), "default".to_owned(), default.clone()));
        }
        for lang in script.lang_sys_records() {
            let found: RawLangSys = follow(
                script.offset_data(),
                lang.lang_sys_offset().to_u32(),
                (),
                "a language system",
            )?;
            systems.push((
                tag.clone(),
                format!("{:?}", tag_text(lang.lang_sys_tag().to_be_bytes())),
                lang_sys(found),
            ));
        }
        decoded_scripts.push(Script {
            tag,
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
    for (script, label, system) in &systems {
        let mut seen: Vec<&str> = Vec::new();
        let registered = system
            .features
            .iter()
            .chain((system.required != NO_FEATURE).then_some(&system.required));
        for index in registered {
            let Some(feature) = decoded_features.get(usize::from(*index)) else {
                continue;
            };
            if seen.contains(&feature.tag.as_str()) {
                return Err(format!(
                    "its {name} script {script}'s {label} language system registers two {} features, of which a shaper applies only the first",
                    feature.tag
                ));
            }
            seen.push(&feature.tag);
        }
    }
    let (extension, last) = match table {
        Table::Gsub => (7, 8),
        Table::Gpos => (9, 9),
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
        if kind == 0 || kind > last {
            return Err(format!("{name} lookup {index}: {}", undefined(kind)));
        }
        let mut subtables = Vec::new();
        let mut inner_kind: Option<u16> = None;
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
                if inner == 0 || inner > last {
                    return Err(undefined(inner));
                }
                if inner_kind.is_some_and(|kind| kind != inner) {
                    return Err("an extension lookup whose subtables are of two types".to_owned());
                }
                inner_kind = Some(inner);
                let offset = raw.read_at::<u32>(4).map_err(read("an extension"))?;
                subtable(table, inner, split(raw, offset, "its extension")?, glyphs)
            })();
            subtables.push(decoded.map_err(|error| format!("{where_}: {error}"))?);
        }
        if let Some((glyph, earlier, later)) = covered_twice(&subtables) {
            return Err(format!(
                "{name} lookup {index}: subtables {earlier} and {later} both cover {}, where a shaper applies only the first",
                glyphs.name(glyph)
            ));
        }
        if subtables.len() > 1 {
            ligatures_across_subtables(&subtables, glyphs)
                .map_err(|error| format!("{name} lookup {index}: {error}"))?;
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

/// The cmap as read-back reads it: each character's glyph, the glyphs the font maps a character to, and the format-14 subtable's sequences.
#[derive(Debug, Default)]
pub struct CmapRead {
    /// The glyphs the full Windows subtable, or the BMP subtable when the font holds none, maps a character to, in glyph order, each once; none when the font holds neither.
    pub best: Option<Vec<Sym>>,
    /// Each (character, glyph) pair of that subtable, in character order; none when the font holds neither. A format-12 group may map a character to glyph 0, which a shaper takes for no glyph; a format-4 subtable's characters mapped to glyph 0 are left out.
    pub mapping: Option<Vec<(u32, Sym)>>,
    /// Each selector's (base character, glyph) sequences, selectors and bases in ascending order.
    pub sequences: Vec<Selector>,
    /// Each selector's default sequences, the ranges of base characters (first, last) its default table holds, which select the base character's own glyph; selectors and ranges in ascending order.
    pub defaults: Vec<(u32, Vec<(u32, u32)>)>,
}

/// A variation selector and its (base character, glyph) sequences.
pub type Selector = (u32, Vec<(u32, Sym)>);

/// A format-14 subtable's selectors with their sequences, and its selectors with their default ranges.
type DecodedSequences = (Vec<Selector>, Vec<(u32, Vec<(u32, u32)>)>);

/// The highest Unicode code point.
const LAST_CODE_POINT: u32 = 0x10_FFFF;

/// A cmap subtable's bytes, from its offset to its `length`, refused past the cmap.
fn cmap_subtable(bytes: &[u8], offset: u32, length: u32) -> Result<&[u8], String> {
    let start = usize::try_from(offset).expect("u32 fits usize");
    start
        .checked_add(usize::try_from(length).expect("u32 fits usize"))
        .and_then(|end| bytes.get(start..end))
        .ok_or_else(|| "a cmap subtable runs past the end of its cmap".to_owned())
}

/// Reads the cmap, as the module docs say: every encoding record, every subtable whole, and each character's glyph.
pub fn cmap(font: &FontRef<'_>, glyphs: &Glyphs) -> Result<CmapRead, String> {
    let order = glyphs.order_len();
    let table = font.cmap().map_err(read("its cmap"))?;
    let table = whole(table, "its cmap")?;
    if table.version() != 0 {
        return Err(format!(
            "its cmap is of version {}, where the font compile writes 0",
            table.version()
        ));
    }
    let bytes = table.offset_data().as_bytes();
    let records = table.encoding_records();
    let pairs: Vec<(u16, u16)> = records
        .iter()
        .map(|record| {
            let platform = match record.platform_id() {
                PlatformId::Unicode => 0,
                PlatformId::Windows => 3,
                _ => u16::MAX,
            };
            (platform, record.encoding_id())
        })
        .collect();
    if pairs.windows(2).any(|pair| pair[0] >= pair[1]) {
        return Err("its cmap's encoding records are not in ascending order".to_owned());
    }
    let mut bmp: Option<Vec<(u32, u32)>> = None;
    let mut full: Option<Vec<(u32, u32)>> = None;
    let mut found = CmapRead::default();
    let mut variation = false;
    for (record, pair) in records.iter().zip(&pairs) {
        let offset = record.subtable_offset().to_u32();
        let header = FontData::new(bytes);
        let format = header
            .read_at::<u16>(usize::try_from(offset).expect("u32 fits usize"))
            .map_err(|_| "a cmap subtable lies past the end of its cmap".to_owned())?;
        let wanted = match pair {
            (0, 3) | (3, 1) => 4,
            (0, 4) | (3, 10) => 12,
            (0, 5) => 14,
            (platform, encoding) => {
                return Err(format!(
                    "its cmap holds an encoding record ({platform}, {encoding}), which the font compile does not write"
                ));
            }
        };
        if format != wanted {
            return Err(format!(
                "its cmap's ({}, {}) record names a subtable of format {format}, where the font compile writes {wanted}",
                pair.0, pair.1
            ));
        }
        let at = usize::try_from(offset).expect("u32 fits usize");
        match format {
            4 => {
                let length = header
                    .read_at::<u16>(at + 2)
                    .map_err(|_| "a cmap subtable lies past the end of its cmap".to_owned())?;
                let mapped = format_4(cmap_subtable(bytes, offset, u32::from(length))?, order)?;
                if let Some(held) = &bmp
                    && *held != mapped
                {
                    return Err("its cmap's BMP subtables map characters differently".to_owned());
                }
                bmp = Some(mapped);
            }
            12 => {
                let length = header
                    .read_at::<u32>(at + 4)
                    .map_err(|_| "a cmap subtable lies past the end of its cmap".to_owned())?;
                let mapped = format_12(cmap_subtable(bytes, offset, length)?, order)?;
                if let Some(held) = &full
                    && *held != mapped
                {
                    return Err("its cmap's full subtables map characters differently".to_owned());
                }
                full = Some(mapped);
            }
            _ => {
                if variation {
                    return Err(
                        "its cmap holds two format-14 subtables, where the font compile writes one"
                            .to_owned(),
                    );
                }
                variation = true;
                let length = header
                    .read_at::<u32>(at + 2)
                    .map_err(|_| "a cmap subtable lies past the end of its cmap".to_owned())?;
                (found.sequences, found.defaults) =
                    format_14(cmap_subtable(bytes, offset, length)?, glyphs)?;
            }
        }
    }
    if let (Some(bmp), Some(full)) = (&bmp, &full) {
        let below: Vec<(u32, u32)> = full
            .iter()
            .copied()
            .filter(|(code, _)| *code <= 0xFFFF)
            .collect();
        if *bmp != below {
            return Err(
                "its cmap's format-4 and format-12 subtables map a BMP character differently"
                    .to_owned(),
            );
        }
    }
    if let Some(mapped) = full.or(bmp) {
        let mut held: Vec<Sym> = mapped.iter().map(|(_, gid)| *gid).collect();
        held.sort_unstable();
        held.dedup();
        found.best = Some(held);
        found.mapping = Some(mapped);
    }
    Ok(found)
}

/// Refuses a glyph id past the glyph order that a cmap maps `code` to.
fn mapped_glyph(code: u32, gid: u32, order: usize) -> Result<u32, String> {
    if gid as usize >= order {
        return Err(format!(
            "the cmap maps U+{code:04X} to glyph {gid}, past the glyph order"
        ));
    }
    Ok(gid)
}

/// The (character, glyph id) pairs of a format-4 subtable, in character order, those mapped to glyph 0 left out; its segments in ascending order, apart, ending with the 0xFFFF segment, each index inside the glyph index array.
fn format_4(bytes: &[u8], order: usize) -> Result<Vec<(u32, u32)>, String> {
    let refuse = |what: &str| format!("a format-4 cmap subtable {what}");
    let table = read_whole::<Cmap4>(FontData::new(bytes), (), "a format-4 cmap subtable")?;
    if table.seg_count_x2() % 2 == 1 {
        return Err(refuse("counts an odd number of bytes of segments"));
    }
    let (ends, starts, deltas, offsets) = (
        table.end_code(),
        table.start_code(),
        table.id_delta(),
        table.id_range_offsets(),
    );
    let array = table.glyph_id_array();
    if ends.last().map(|end| end.get()) != Some(0xFFFF) {
        return Err(refuse("does not end with the 0xFFFF segment"));
    }
    let mut mapped = Vec::new();
    let mut last: Option<u16> = None;
    for segment in 0..ends.len() {
        let (start, end) = (starts[segment].get(), ends[segment].get());
        if end < start || last.is_some_and(|last| start <= last) {
            return Err(refuse(
                "holds segments that run backwards, overlap or are not in ascending order",
            ));
        }
        last = Some(end);
        let (delta, range_offset) = (deltas[segment].get(), offsets[segment].get());
        for code in start..=end {
            let gid = if range_offset == 0 {
                code.wrapping_add_signed(delta)
            } else {
                let at = usize::from(range_offset / 2) + usize::from(code - start);
                let index = at
                    .checked_sub(offsets.len() - segment)
                    .filter(|index| *index < array.len())
                    .ok_or_else(|| refuse("reaches past its glyph index array"))?;
                match array[index].get() {
                    0 => 0,
                    held => held.wrapping_add_signed(delta),
                }
            };
            if gid != 0 {
                mapped.push((
                    u32::from(code),
                    mapped_glyph(u32::from(code), u32::from(gid), order)?,
                ));
            }
        }
    }
    Ok(mapped)
}

/// The (character, glyph id) pairs of a format-12 subtable, in character order; its length exactly its groups', its groups in ascending order and apart, each bounded by U+10FFFF and the glyph order before it is expanded.
fn format_12(bytes: &[u8], order: usize) -> Result<Vec<(u32, u32)>, String> {
    let table = read_whole::<Cmap12>(FontData::new(bytes), (), "a format-12 cmap subtable")?;
    let groups = table.groups();
    if bytes.len() != 16 + 12 * groups.len() {
        return Err(format!(
            "a format-12 cmap subtable's length {} is not what its {} groups hold",
            bytes.len(),
            groups.len()
        ));
    }
    let mut mapped = Vec::new();
    let mut last: Option<u32> = None;
    for group in groups {
        let (start, end, first) = (
            group.start_char_code(),
            group.end_char_code(),
            group.start_glyph_id(),
        );
        if end < start || end > LAST_CODE_POINT || last.is_some_and(|last| start <= last) {
            return Err(format!(
                "a format-12 cmap group runs from U+{start:04X} to U+{end:04X}, which ends before it starts, past U+10FFFF or over the group before it"
            ));
        }
        last = Some(end);
        let top = u64::from(first) + u64::from(end - start);
        if top >= order as u64 {
            return Err(format!(
                "the cmap maps U+{end:04X} to glyph {top}, past the glyph order"
            ));
        }
        mapped.extend((start..=end).map(|code| (code, first + (code - start))));
    }
    Ok(mapped)
}

/// Each selector of a format-14 subtable that maps a sequence to a glyph of its own, with its (base character, glyph) sequences, and each selector whose default table holds a range, with its ranges; selectors and base characters in ascending order, each once, every table they name inside the subtable.
fn format_14(bytes: &[u8], glyphs: &Glyphs) -> Result<DecodedSequences, String> {
    let refuse = |what: &str| format!("a format-14 cmap subtable {what}");
    let data = FontData::new(bytes);
    let table = read_whole::<Cmap14>(data, (), "a format-14 cmap subtable")?;
    let mut found = Vec::new();
    let mut defaults = Vec::new();
    let mut last: Option<u32> = None;
    for record in table.var_selector() {
        let selector = record.var_selector().to_u32();
        if last.is_some_and(|last| selector <= last) {
            return Err(refuse("holds selectors not in ascending order"));
        }
        last = Some(selector);
        let mut ranges: Vec<(u32, u32)> = Vec::new();
        if let Some(table) = record
            .default_uvs(data)
            .transpose()
            .map_err(read("a default UVS table"))?
        {
            let table = whole(table, "a default UVS table")?;
            let mut previous: Option<u32> = None;
            for range in table.ranges() {
                let start = range.start_unicode_value().to_u32();
                let end = start + u32::from(range.additional_count());
                if end > LAST_CODE_POINT || previous.is_some_and(|previous| start <= previous) {
                    return Err(refuse(
                        "holds default ranges past U+10FFFF, overlapping or not in ascending order",
                    ));
                }
                previous = Some(end);
                ranges.push((start, end));
            }
        }
        if !ranges.is_empty() {
            defaults.push((selector, ranges.clone()));
        }
        let Some(mappings) = record
            .non_default_uvs(data)
            .transpose()
            .map_err(read("a non-default UVS table"))?
        else {
            continue;
        };
        let mappings = whole(mappings, "a non-default UVS table")?;
        let mut sequences: Vec<(u32, Sym)> = Vec::new();
        for mapping in mappings.uvs_mapping() {
            let base = mapping.unicode_value().to_u32();
            if sequences.last().is_some_and(|(last, _)| base <= *last) {
                return Err(refuse("holds base characters not in ascending order"));
            }
            let in_default = ranges
                .binary_search_by(|(start, end)| {
                    if base < *start {
                        std::cmp::Ordering::Greater
                    } else if base > *end {
                        std::cmp::Ordering::Less
                    } else {
                        std::cmp::Ordering::Equal
                    }
                })
                .is_ok();
            if in_default {
                return Err(format!(
                    "a format-14 cmap subtable holds U+{base:04X} with selector U+{selector:04X} in both its default and its non-default table, where a shaper takes the default one"
                ));
            }
            let gid = u32::from(mapping.glyph_id());
            if gid as usize >= glyphs.order_len() {
                return Err(format!(
                    "a variation sequence maps to glyph {gid}, past the glyph order"
                ));
            }
            sequences.push((base, gid));
        }
        if !sequences.is_empty() {
            found.push((selector, sequences));
        }
    }
    Ok((found, defaults))
}

/// Each glyph's advance by glyph id, as `hmtx` gives it with `hhea`'s count of long metrics and `maxp`'s glyph count.
pub fn advances(font: &FontRef<'_>) -> Result<Vec<u16>, String> {
    let maxp = whole(font.maxp().map_err(read("its maxp"))?, "its maxp")?;
    let version = u32::from_be_bytes(maxp.version().to_be_bytes());
    if version != 0x0000_5000 {
        return Err(format!(
            "its maxp is of version 0x{version:08X}, where the font compile writes 0x00005000"
        ));
    }
    let count = usize::from(maxp.num_glyphs());
    let hhea = whole(font.hhea().map_err(read("its hhea"))?, "its hhea")?;
    if (hhea.version().major, hhea.version().minor) != (1, 0) {
        return Err(format!(
            "its hhea is of version {}.{}, where the font compile writes 1.0",
            hhea.version().major,
            hhea.version().minor
        ));
    }
    let metrics = usize::from(hhea.number_of_h_metrics());
    if metrics == 0 || metrics > count {
        return Err(format!(
            "its hhea counts {metrics} long metrics for its {count} glyphs"
        ));
    }
    let hmtx = font
        .table_data(Tag::new(b"hmtx"))
        .ok_or("it has no hmtx table")?;
    if hmtx.len() < 4 * metrics + 2 * (count - metrics) {
        return Err(format!(
            "its hmtx is {} bytes, short of the metrics of its {count} glyphs",
            hmtx.len()
        ));
    }
    let mut found: Vec<u16> = (0..metrics)
        .map(|gid| {
            hmtx.read_at::<u16>(4 * gid)
                .expect("the length was checked")
        })
        .collect();
    found.resize(count, found[metrics - 1]);
    Ok(found)
}

/// GDEF as read-back reads it: its glyph classes, its mark attachment classes and its mark glyph sets.
#[derive(Debug, Default)]
pub struct Gdef {
    /// The glyph class definition's classes, none when its offset is NULL, which a shaper takes for no class definition at all.
    pub glyph_classes: Option<ClassDef>,
    /// The mark attachment class definition's classes, empty when its offset is NULL.
    pub mark_attachment: ClassDef,
    /// Each mark glyph set's glyphs, in coverage order.
    pub mark_sets: Vec<Vec<Sym>>,
}

/// Reads the GDEF table `bytes` holds, as the module docs say: a version of 1.0, or 1.2 with its mark glyph sets offset, no attachment point list and no ligature caret list, and each ClassDef and coverage it names whole.
pub fn gdef(bytes: &[u8], glyphs: &Glyphs) -> Result<Gdef, String> {
    let data = FontData::new(bytes);
    let short = || "its GDEF runs past the end of its data".to_owned();
    let word = |at: usize| data.read_at::<u16>(at).map_err(|_| short());
    let (major, minor) = (word(0)?, word(2)?);
    if major != 1 || !matches!(minor, 0 | 2) {
        return Err(format!(
            "its GDEF is of version {major}.{minor}, where the font compile writes 1.0, or 1.2 with mark glyph sets"
        ));
    }
    let (classes, attachments, carets, marks) = (word(4)?, word(6)?, word(8)?, word(10)?);
    if attachments != 0 {
        return Err(
            "its GDEF holds an attachment point list, which the font compile does not write"
                .to_owned(),
        );
    }
    if carets != 0 {
        return Err(
            "its GDEF holds a ligature caret list, which the font compile does not write"
                .to_owned(),
        );
    }
    let glyph_classes = match classes {
        0 => None,
        offset => Some(class_def(data, u32::from(offset), glyphs)?),
    };
    let mark_attachment = match marks {
        0 => ClassDef::default(),
        offset => class_def(data, u32::from(offset), glyphs)?,
    };
    let mut mark_sets = Vec::new();
    if minor == 2 {
        let offset = word(12)?;
        if offset != 0 {
            let what = "its GDEF's mark glyph sets";
            let sets = split(data, u32::from(offset), what)?;
            format_one(sets, "a mark glyph sets table")?;
            let count = sets.read_at::<u16>(2).map_err(|_| short())?;
            if usize::from(count) > glyphs.order_len() {
                return Err(format!(
                    "{what} count {count} sets, more than the font's {} glyphs",
                    glyphs.order_len()
                ));
            }
            for index in 0..usize::from(count) {
                let at = sets.read_at::<u32>(4 + 4 * index).map_err(|_| short())?;
                mark_sets.push(coverage(sets, at, glyphs)?);
            }
        }
    }
    Ok(Gdef {
        glyph_classes,
        mark_attachment,
        mark_sets,
    })
}

/// `OS/2`'s `usMaxContext`, refusing a version that holds none (before 2) or that the font compile does not write (after 5).
pub fn max_context(font: &FontRef<'_>) -> Result<u16, String> {
    let os2 = whole(
        font.os2().map_err(read("its OS/2 table"))?,
        "its OS/2 table",
    )?;
    let version = os2.version();
    if !(2..=5).contains(&version) {
        return Err(format!(
            "its OS/2 table is of version {version}, where the font compile writes 3 or 4"
        ));
    }
    os2.us_max_context()
        .ok_or_else(|| "its OS/2 table holds no usMaxContext".to_owned())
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

    /// A glyph id past the order is refused; a glyph order that names a glyph twice is refused.
    #[test]
    fn a_glyph_past_the_order_or_named_twice_is_refused() {
        let glyphs = order(&[".notdef", "a"]);
        assert_eq!(glyphs.gid(1), Ok(1));
        assert!(glyphs.gid(2).unwrap_err().contains("past the 2 glyphs"));
        assert!(Glyphs::new(vec!["a".into(), "a".into()]).is_err());
    }

    /// A coverage reads its glyphs in coverage order, a format-2 coverage's ranges by their start indices; a range past the order, one that ends before it starts, ranges out of glyph order, overlapping or miscounted and format-1 glyphs out of order are refused. A ClassDef leaves out class 0; overlapping ranges and a class past the glyph count are refused.
    #[test]
    fn coverages_and_class_defs_read_strictly() {
        let glyphs = order(&["n", "a", "b", "c", "d"]);
        let read_coverage = |bytes: &[u8]| coverage_at(FontData::new(bytes), &glyphs);
        assert_eq!(
            read_coverage(&words(&[2, 2, 1, 1, 0, 3, 4, 1])).unwrap(),
            [1, 3, 4]
        );
        assert_eq!(
            read_coverage(&words(&[2, 2, 1, 1, 2, 3, 4, 0])).unwrap(),
            [3, 4, 1]
        );
        assert_eq!(read_coverage(&words(&[1, 2, 1, 4])).unwrap(), [1, 4]);
        for (bytes, phrase) in [
            (words(&[2, 1, 2, 9, 0]), "past the 5 glyphs"),
            (words(&[2, 1, 3, 2, 0]), "ends before it starts"),
            (words(&[2, 2, 1, 1, 0, 3, 4, 5]), "coverage indices"),
            (
                words(&[2, 2, 3, 4, 0, 1, 1, 2]),
                "not in ascending glyph order",
            ),
            (words(&[2, 2, 1, 2, 0, 2, 4, 2]), "overlap"),
            (words(&[1, 2, 4, 1]), "not in ascending glyph order"),
            (words(&[1, 2, 1, 1]), "not in ascending glyph order"),
            (words(&[3, 9, 9]), "format 3"),
        ] {
            let error = read_coverage(&bytes).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        let read_classes = |bytes: &[u8]| class_def_at(FontData::new(bytes), &glyphs);
        let found = read_classes(&words(&[2, 2, 1, 2, 5, 3, 3, 0])).unwrap();
        assert_eq!(found.0, [(1, 5), (2, 5)]);
        assert_eq!(found.top_class(), 5);
        for (bytes, phrase) in [
            (words(&[2, 1, 1, 1, 6]), "class 6"),
            (words(&[1, 4, 2, 1, 1]), "past the font"),
            (words(&[2, 2, 1, 2, 1, 2, 3, 2]), "over the range before it"),
            (words(&[7, 9]), "format 7"),
        ] {
            let error = read_classes(&bytes).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
    }

    /// A single adjustment of format 2 reads one value per covered glyph, its value format's fields alone; a device field and a count other than the coverage's are refused.
    #[test]
    fn a_single_adjustment_of_format_2_reads_each_record() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 2, coverage at 16, value format 0x0005 (x placement, x advance), two records.
        let mut bytes = words(&[2, 16, 0x0005, 2, 10, -50i16 as u16, 0, 20]);
        bytes.extend(words(&[1, 2, 1, 2]));
        let Subtable::SinglePos {
            format,
            value_format,
            coverage,
            values,
        } = subtable(Table::Gpos, 1, FontData::new(&bytes), &glyphs).unwrap()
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
        let mut device = bytes.clone();
        device[4..6].copy_from_slice(&0x0044u16.to_be_bytes());
        assert!(
            subtable(Table::Gpos, 1, FontData::new(&device), &glyphs)
                .unwrap_err()
                .contains("device")
        );
        // Format 2, coverage at 10 of two glyphs, value format 0x0004 (x advance), one record.
        let short = words(&[2, 10, 4, 1, 20, 1, 2, 1, 2]);
        let error = subtable(Table::Gpos, 1, FontData::new(&short), &glyphs).unwrap_err();
        assert!(error.contains("1 for its 2 covered glyphs"), "{error}");
    }

    /// A pair adjustment of format 1 reads each first glyph's pair set; a NULL pair-set offset and second glyphs out of order are refused.
    #[test]
    fn a_pair_adjustment_of_format_1_reads_its_pair_sets() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 1, coverage at 12, value formats 4 and 0, one pair set at 18: (b, -30).
        let mut bytes = words(&[1, 12, 4, 0, 1, 18]);
        bytes.extend(words(&[1, 1, 1]));
        bytes.extend(words(&[1, 2, -30i16 as u16]));
        let Subtable::PairPos(Pair::Glyphs { coverage, sets }) =
            subtable(Table::Gpos, 2, FontData::new(&bytes), &glyphs).unwrap()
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
            subtable(Table::Gpos, 2, FontData::new(&null), &glyphs)
                .unwrap_err()
                .contains("NULL")
        );
        let mut unsorted = words(&[1, 12, 4, 0, 1, 18]);
        unsorted.extend(words(&[1, 1, 1]));
        unsorted.extend(words(&[2, 2, 5, 1, 5]));
        assert!(
            subtable(Table::Gpos, 2, FontData::new(&unsorted), &glyphs)
                .unwrap_err()
                .contains("ascending")
        );
    }

    /// A mark-to-ligature attachment reads its mark and ligature coverages and every anchor of its arrays; an anchor with a device table, a mark class past the class count and an array whose count is not its coverage's are refused.
    #[test]
    fn a_mark_to_ligature_attachment_reads_its_coverages_and_anchors() {
        let glyphs = order(&["n", "mark", "lig"]);
        // Format 1: mark coverage at 12, ligature coverage at 18, one class, mark array at 24, ligature array at 36.
        let build = |class: u16, attaches: u16| -> Vec<u8> {
            let mut bytes = words(&[1, 12, 18, 1, 24, 36]);
            bytes.extend(words(&[1, 1, 1])); // mark coverage: glyph 1
            bytes.extend(words(&[1, 1, 2])); // ligature coverage: glyph 2
            bytes.extend(words(&[1, class, 6])); // mark array: the class, anchor at 6
            bytes.extend(words(&[1, 100, 200])); // its anchor
            bytes.extend(words(&[attaches, 4])); // ligature array: the attachments, the first at 4
            bytes.extend(words(&[1, 4])); // attach: one component, its anchor at 4
            bytes.extend(words(&[1, 50, 60])); // the component's anchor
            bytes
        };
        let Subtable::MarkPos {
            kind,
            marks,
            bases,
            mark_anchors,
            ..
        } = subtable(Table::Gpos, 5, FontData::new(&build(0, 1)), &glyphs).unwrap()
        else {
            panic!("a mark-to-ligature attachment");
        };
        assert_eq!((kind, marks, bases), (MarkKind::Ligature, vec![1], vec![2]));
        assert_eq!(mark_anchors, [(0, (100, 200))]);
        let mut device = build(0, 1);
        let last = device.len() - 6;
        device.splice(last..last + 2, 3u16.to_be_bytes());
        device.extend(words(&[30, 0]));
        for (bytes, phrase) in [
            (device, "device"),
            (build(1, 1), "past its attachment's 1 classes"),
            (build(0, 2), "2 for its 1 covered glyphs"),
        ] {
            let error = subtable(Table::Gpos, 5, FontData::new(&bytes), &glyphs).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
    }

    /// A format-2 pair adjustment whose class counts pass what its ClassDefs define is refused before any record is read, whatever its value formats.
    #[test]
    fn pair_class_counts_past_the_class_defs_are_refused() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 2, coverage at 16, value formats 0 and 0, ClassDefs at 22 and 26, 65535 classes each.
        let mut bytes = words(&[2, 16, 0, 0, 22, 26, 0xFFFF, 0xFFFF]);
        bytes.extend(words(&[1, 1, 1, 2, 0, 2, 0]));
        let error = subtable(Table::Gpos, 2, FontData::new(&bytes), &glyphs).unwrap_err();
        assert!(
            error.contains("counts 65535 and 65535 classes where its ClassDefs define 1 and 1"),
            "{error}"
        );
    }

    /// A GSUB or GPOS table with FeatureVariations is refused, a version 1.1 table with none reads, and script tags out of order are refused.
    #[test]
    fn feature_variations_and_unsorted_scripts_are_refused() {
        let glyphs = order(&["n", "a"]);
        // Version 1.minor; script list at `at`, empty; feature list holding ss01 at 8 with params at `params`; empty lookup list.
        let gsub = |minor: u16, variations: u32| -> Vec<u8> {
            let at = if minor == 1 { 14 } else { 10 };
            let mut bytes = words(&[1, minor, at, at + 2, at + 14]);
            if minor == 1 {
                bytes.extend(variations.to_be_bytes());
            }
            bytes.extend(words(&[0, 1]));
            bytes.extend(b"ss01");
            bytes.extend(words(&[8, 0, 0, 0]));
            bytes.extend(words(&[0, 0]));
            bytes
        };
        assert!(layout(Table::Gsub, &gsub(0, 0), &glyphs).is_ok());
        assert!(layout(Table::Gsub, &gsub(1, 0), &glyphs).is_ok());
        assert!(
            layout(Table::Gsub, &gsub(1, 40), &glyphs)
                .unwrap_err()
                .contains("FeatureVariations")
        );
        // Two scripts, latn before DFLT, each with no default language system and no record.
        let mut scripts = words(&[1, 0, 10, 30, 32, 2]);
        scripts.extend(b"latn");
        scripts.extend(words(&[14]));
        scripts.extend(b"DFLT");
        scripts.extend(words(&[14, 0, 0, 0, 0]));
        let error = layout(Table::Gsub, &scripts, &glyphs).unwrap_err();
        assert!(error.contains("not in ascending order"), "{error}");
    }

    /// A chained-context rule of no input glyph and a ligature set holding one sequence twice are refused.
    #[test]
    fn a_rule_of_no_input_and_a_repeated_ligature_are_refused() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 1, coverage at 8, one rule set at 14 holding one rule at 4: no backtrack, input count 0.
        let mut bytes = words(&[1, 8, 1, 14]);
        bytes.extend(words(&[1, 1, 1]));
        bytes.extend(words(&[1, 4, 0, 0, 0, 0]));
        assert!(
            chain(FontData::new(&bytes), &glyphs)
                .unwrap_err()
                .contains("no input glyph")
        );
        // Format 1, coverage at 8, one set at 14 holding two ligatures, at 6 and 12, each `a b -> b`.
        let mut ligatures = words(&[1, 8, 1, 14]);
        ligatures.extend(words(&[1, 1, 1]));
        ligatures.extend(words(&[2, 6, 12, 2, 2, 2, 2, 2, 2]));
        let error = subtable(Table::Gsub, 4, FontData::new(&ligatures), &glyphs).unwrap_err();
        assert!(error.contains("one component sequence twice"), "{error}");
    }

    /// A table whose records run past its data, which read-fonts reads as empty, is refused, as are a single-format subtable of another format, a lookup type the specification does not define, a NULL coverage and a substitution count other than its coverage's.
    #[test]
    fn what_read_fonts_reads_leniently_is_refused() {
        let glyphs = order(&["n", "a"]);
        // A feature list counting two records and holding one.
        let mut features = words(&[2]);
        features.extend(b"ss01");
        features.extend(words(&[8]));
        let error = read_whole::<FeatureList>(FontData::new(&features), (), "a feature list")
            .err()
            .unwrap();
        assert!(error.contains("runs past the end"), "{error}");
        let cursive = words(&[2, 6, 0, 1, 1, 1]);
        let error = subtable(Table::Gpos, 3, FontData::new(&cursive), &glyphs).unwrap_err();
        assert!(error.contains("cursive attachment of format 2"), "{error}");
        let error =
            subtable(Table::Gsub, 1, FontData::new(&words(&[1, 0, 1])), &glyphs).unwrap_err();
        assert!(error.contains("NULL offset"), "{error}");
        // Format 2, coverage at 8 of one glyph, two substitutes.
        let error = subtable(
            Table::Gsub,
            1,
            FontData::new(&words(&[2, 8, 2, 1, 1, 1, 1, 1])),
            &glyphs,
        )
        .unwrap_err();
        assert!(error.contains("2 for its 1 covered glyphs"), "{error}");
        // A GSUB of one lookup, of type 9 and no subtable: script list at 10, feature list at 12, lookup list at 14, the lookup at 18.
        let gsub = words(&[1, 0, 10, 12, 14, 0, 0, 1, 4, 9, 0, 0]);
        let error = layout(Table::Gsub, &gsub, &glyphs).unwrap_err();
        assert!(error.contains("lookup type 9"), "{error}");
    }

    /// A format-4 subtable of the segments given, (start, end, range offset), each of delta 0, and the final segment, with its glyph index array.
    fn format_4_table(segments: &[(u16, u16, u16)], array: &[u16]) -> Vec<u8> {
        let count = segments.len() + 1;
        let field = |pick: fn(&(u16, u16, u16)) -> u16, last: u16| -> Vec<u16> {
            segments.iter().map(pick).chain([last]).collect()
        };
        let mut body = words(&[u16::try_from(2 * count).unwrap(), 0, 0, 0]);
        body.extend(words(&field(|segment| segment.1, 0xFFFF)));
        body.extend(words(&[0]));
        body.extend(words(&field(|segment| segment.0, 0xFFFF)));
        body.extend(words(&field(|_| 0, 1)));
        body.extend(words(&field(|segment| segment.2, 0)));
        body.extend(words(array));
        let mut bytes = words(&[4, u16::try_from(6 + body.len()).unwrap(), 0]);
        bytes.extend(body);
        bytes
    }

    /// Format 4 maps through deltas and its glyph index array and leaves glyph 0 out; segments out of order, overlapping or running backwards, an index past the array and a mapping past the glyph order are refused. Format 12 is held to its groups.
    #[test]
    fn cmap_subtables_read_strictly() {
        let segments =
            |found: &[(u16, u16, u16)], array: &[u16]| format_4(&format_4_table(found, array), 4);
        assert_eq!(segments(&[(3, 3, 0)], &[]).unwrap(), [(3, 3)]);
        assert_eq!(
            segments(&[(1, 2, 4)], &[2, 0]).unwrap(),
            [(1, 2)],
            "the second character maps through the array to glyph 0"
        );
        for (found, array, phrase) in [
            (vec![(2, 3, 0), (1, 1, 0)], vec![], "ascending order"),
            (vec![(1, 2, 0), (2, 3, 0)], vec![], "overlap"),
            (vec![(2, 1, 0)], vec![], "backwards"),
            (vec![(1, 2, 4)], vec![1], "glyph index array"),
            (vec![(5, 5, 0)], vec![], "past the glyph order"),
        ] {
            let error = segments(&found, &array).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        let format_12_table = |groups: &[(u32, u32, u32)], extra: u32| -> Vec<u8> {
            let mut bytes = words(&[12, 0]);
            let length = 16 + 12 * u32::try_from(groups.len()).unwrap() + extra;
            for field in [length, 0, u32::try_from(groups.len()).unwrap()] {
                bytes.extend(field.to_be_bytes());
            }
            for (start, end, gid) in groups {
                for field in [*start, *end, *gid] {
                    bytes.extend(field.to_be_bytes());
                }
            }
            bytes.extend(vec![0; extra as usize]);
            bytes
        };
        assert_eq!(
            format_12(&format_12_table(&[(0x41, 0x42, 1)], 0), 3).unwrap(),
            [(0x41, 1), (0x42, 2)]
        );
        for (groups, extra, phrase) in [
            (vec![(0x20, 0xFFFF_FFFF, 1)], 0, "past U+10FFFF"),
            (vec![(0x20, 0x1F, 1)], 0, "ends before it starts"),
            (
                vec![(0x41, 0x42, 1), (0x42, 0x42, 1)],
                0,
                "over the group before it",
            ),
            (vec![(0x41, 0x43, 1)], 0, "past the glyph order"),
            (vec![(0x41, 0x42, 1)], 4, "length"),
        ] {
            let error = format_12(&format_12_table(&groups, extra), 3).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
    }

    /// A GSUB of one lookup of type `kind` whose subtables are `subtables`, with no script and no feature: script list at 10, feature list at 12, lookup list at 14, the lookup at 18 and its subtables after its offsets.
    fn one_lookup(kind: u16, subtables: &[Vec<u8>]) -> Vec<u8> {
        let count = u16::try_from(subtables.len()).unwrap();
        let mut bytes = words(&[1, 0, 10, 12, 14, 0, 0, 1, 4, kind, 0, count]);
        let mut at = 6 + 2 * count;
        for subtable in subtables {
            bytes.extend(words(&[at]));
            at += u16::try_from(subtable.len()).unwrap();
        }
        for subtable in subtables {
            bytes.extend(subtable);
        }
        bytes
    }

    /// A reverse chaining lookup is named as the type the specification defines and read-back does not read, and an extension subtable of another format takes its article.
    #[test]
    fn a_reverse_chaining_lookup_and_an_extension_of_another_format_are_named() {
        let glyphs = order(&["n", "a"]);
        let error = layout(Table::Gsub, &one_lookup(8, &[words(&[1])]), &glyphs).unwrap_err();
        assert!(
            error.ends_with(
                "a GSUB lookup of type 8 (reverse chaining), which read-back does not read"
            ),
            "{error}"
        );
        let error = layout(
            Table::Gsub,
            &one_lookup(7, &[words(&[2, 1, 0, 8])]),
            &glyphs,
        )
        .unwrap_err();
        assert!(
            error.ends_with(
                "an extension subtable of format 2, which the specification does not define"
            ),
            "{error}"
        );
        let error = layout(
            Table::Gsub,
            &one_lookup(7, &[words(&[1, 9, 0, 8])]),
            &glyphs,
        )
        .unwrap_err();
        assert!(
            error.ends_with("a GSUB lookup type 9, which the specification does not define"),
            "{error}"
        );
    }

    /// A multiple substitution and the three formats of a contextual subtable read: a contextual rule is a chained-context rule of no backtrack and no lookahead.
    #[test]
    fn multiple_substitutions_and_contextual_subtables_read() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 1, coverage at 8 of glyph 1, one sequence at 14 of glyphs 2 and 1.
        let multiple = words(&[1, 8, 1, 14, 1, 1, 1, 2, 2, 1]);
        let Subtable::MultipleSubst(sequences) =
            subtable(Table::Gsub, 2, FontData::new(&multiple), &glyphs).unwrap()
        else {
            panic!("a multiple substitution");
        };
        assert_eq!(sequences, [(1, vec![2, 1])]);
        // Format 1, coverage at 8 of glyph 1, one rule set at 14 holding one rule at 4: input `a b`, one record (0, 3).
        let mut glyph_rules = words(&[1, 8, 1, 14, 1, 1, 1]);
        glyph_rules.extend(words(&[1, 4, 2, 1, 2, 0, 3]));
        // Format 2, coverage at 12 of glyph 1, ClassDef at 18 classing glyph 2 as 1, two rule sets, the second at 26 holding one rule at 4: input classes 1 1, no record.
        let mut class_rules = words(&[2, 12, 18, 2, 0, 26, 1, 1, 1]);
        class_rules.extend(words(&[1, 2, 1, 1]));
        class_rules.extend(words(&[1, 4, 2, 0, 1]));
        // Format 3, two input glyphs, coverages at 14 and 20, one record (1, 0).
        let mut coverages = words(&[3, 2, 1, 14, 20, 1, 0, 1, 1, 1]);
        coverages.extend(words(&[1, 1, 2]));
        for (bytes, format) in [(glyph_rules, 1), (class_rules, 2), (coverages, 3)] {
            let found = subtable(Table::Gsub, 5, FontData::new(&bytes), &glyphs).unwrap();
            assert_eq!(found.kind(), "ContextSubst");
            assert_eq!(found.format(), Some(format));
            let chain = found
                .chain()
                .expect("a contextual subtable reads as a chain");
            match chain {
                Chain::Glyphs { coverage, sets } => {
                    assert_eq!(coverage, &[1]);
                    let rule = &sets[0].as_ref().unwrap()[0];
                    assert!(rule.backtrack.is_empty() && rule.lookahead.is_empty());
                    assert_eq!(
                        (rule.input.as_slice(), rule.records.as_slice()),
                        (&[2][..], &[(0, 3)][..])
                    );
                }
                Chain::Classes {
                    input,
                    sets,
                    backtrack,
                    lookahead,
                    ..
                } => {
                    assert_eq!(input.0, [(2, 1)]);
                    assert!(backtrack.0.is_empty() && lookahead.0.is_empty());
                    assert!(sets[0].is_none());
                    assert_eq!(sets[1].as_ref().unwrap()[0].input, [1]);
                }
                Chain::Coverages {
                    input,
                    records,
                    backtrack,
                    lookahead,
                } => {
                    assert_eq!(input, &[vec![1], vec![2]]);
                    assert!(backtrack.is_empty() && lookahead.is_empty());
                    assert_eq!(records, &[(1, 0)]);
                }
            }
        }
        let found = subtable(
            Table::Gpos,
            7,
            FontData::new(&words(&[3, 1, 0, 8, 1, 1, 1])),
            &glyphs,
        )
        .unwrap();
        assert_eq!(found.kind(), "ContextPos");
        let error =
            subtable(Table::Gsub, 5, FontData::new(&words(&[3, 0, 0])), &glyphs).unwrap_err();
        assert!(
            error.contains("a contextual rule has no input glyph"),
            "{error}"
        );
    }

    /// A ligature subtable of format 1 covering glyph 1 alone, its one set holding `ligatures`, each (ligature glyph, components).
    fn ligature_subtable(ligatures: &[(u16, &[u16])]) -> Vec<u8> {
        let count = u16::try_from(ligatures.len()).unwrap();
        let mut set = words(&[count]);
        let mut at = 2 + 2 * count;
        for (_, components) in ligatures {
            set.extend(words(&[at]));
            at += 4 + 2 * u16::try_from(components.len()).unwrap();
        }
        for (glyph, components) in ligatures {
            set.extend(words(&[
                *glyph,
                u16::try_from(components.len()).unwrap() + 1,
            ]));
            set.extend(words(components));
        }
        let mut bytes = words(&[1, 8, 1, 14, 1, 1, 1]);
        bytes.extend(set);
        bytes
    }

    /// A glyph two subtables of a single substitution cover, a ligature listed after one whose components are the same or a prefix of its own, in one set or across the subtables of a ligature substitution in subtable order, and a language system that registers two features of one tag are refused, each where a shaper applies only the first; ligatures of one glyph spread over subtables read where the joined list holds no such pair.
    #[test]
    fn what_a_shaper_applies_only_the_first_of_is_refused() {
        let glyphs = order(&["n", "a", "b"]);
        // Format 1, coverage at 6 of glyph 1, delta 1.
        let single = words(&[1, 6, 1, 1, 1, 1]);
        let error = layout(
            Table::Gsub,
            &one_lookup(1, &[single.clone(), single.clone()]),
            &glyphs,
        )
        .unwrap_err();
        assert!(error.contains("subtables 0 and 1 both cover a"), "{error}");
        assert!(layout(Table::Gsub, &one_lookup(1, &[single]), &glyphs).is_ok());
        let short_first = ligature_subtable(&[(2, &[2]), (2, &[2, 1])]);
        let error = subtable(Table::Gsub, 4, FontData::new(&short_first), &glyphs).unwrap_err();
        assert!(error.contains("the ligature set of a lists a ligature after one whose components are a prefix of its own"), "{error}");
        let long_first = ligature_subtable(&[(2, &[2, 1]), (2, &[2])]);
        assert!(subtable(Table::Gsub, 4, FontData::new(&long_first), &glyphs).is_ok());
        let across = |first: &[(u16, &[u16])], second: &[(u16, &[u16])]| {
            layout(
                Table::Gsub,
                &one_lookup(4, &[ligature_subtable(first), ligature_subtable(second)]),
                &glyphs,
            )
        };
        assert!(
            across(&[(2, &[2])], &[(2, &[1])]).is_ok(),
            "a subtable break that reuses a first glyph"
        );
        assert!(
            across(&[(2, &[2, 1])], &[(2, &[2])]).is_ok(),
            "a set split for size, longest first"
        );
        let error = across(&[(2, &[2])], &[(2, &[2, 1])]).unwrap_err();
        assert!(error.contains("GSUB lookup 0: the ligatures of a, joined across its subtables in the order a shaper tries them, list a ligature after one whose components are a prefix of its own"), "{error}");
        let error = across(&[(2, &[2])], &[(1, &[2])]).unwrap_err();
        assert!(error.contains("the ligatures of a, joined across its subtables in the order a shaper tries them, hold one component sequence twice"), "{error}");
        let held = |sequences: &[&[Sym]]| shadowed(sequences);
        assert_eq!(held(&[&[1, 2, 3], &[1], &[1, 2]]), Some(Shadowed::Prefix));
        assert_eq!(held(&[&[1, 2], &[1], &[3]]), None);
        assert_eq!(held(&[&[2], &[1, 1], &[1]]), None);
        assert_eq!(held(&[&[1, 1], &[2], &[1, 1]]), Some(Shadowed::Twice));
        // DFLT's default language system, at 22, registers features 0 and 1, both `kern`, at 46; the lookup list at 50 is empty.
        let mut gsub = words(&[1, 0, 10, 32, 50, 1]);
        gsub.extend(b"DFLT");
        gsub.extend(words(&[8, 4, 0, 0, 0xFFFF, 2, 0, 1, 2]));
        gsub.extend(b"kern");
        gsub.extend(words(&[14]));
        gsub.extend(b"kern");
        gsub.extend(words(&[14, 0, 0, 0]));
        let error = layout(Table::Gsub, &gsub, &glyphs).unwrap_err();
        assert!(
            error.contains(
                "its GSUB script DFLT's default language system registers two kern features"
            ),
            "{error}"
        );
    }

    /// GDEF reads its glyph classes, mark attachment classes and mark glyph sets, and is refused at a version the compile does not write, with an attachment point list or a ligature caret list, with more mark glyph sets than glyphs, and with a ClassDef past its end.
    #[test]
    fn gdef_reads_its_classes_and_sets_strictly() {
        let glyphs = order(&[".notdef", "a", "acute"]);
        // Version 1.2: glyph classes at 14 (a format-2 ClassDef giving acute class 3), mark attachment classes at 24 (acute class 1), mark glyph sets at 34 (one set, its coverage at 8 from there, holding acute).
        let mut table = words(&[1, 2, 14, 0, 0, 24, 34]);
        table.extend(words(&[2, 1, 2, 2, 3]));
        table.extend(words(&[2, 1, 2, 2, 1]));
        table.extend(words(&[1, 1]));
        table.extend(8u32.to_be_bytes());
        table.extend(words(&[1, 1, 2]));
        let read = gdef(&table, &glyphs).unwrap();
        assert_eq!(read.glyph_classes.unwrap().0, [(2, 3)]);
        assert_eq!(read.mark_attachment.0, [(2, 1)]);
        assert_eq!(read.mark_sets, [vec![2]]);
        let plain = words(&[1, 0, 0, 0, 0, 0]);
        let read = gdef(&plain, &glyphs).unwrap();
        assert!(read.glyph_classes.is_none() && read.mark_sets.is_empty());
        for (edit, at, word, phrase) in [
            ("version", 2, 3, "its GDEF is of version 1.3"),
            ("attachments", 6, 40, "holds an attachment point list"),
            ("carets", 8, 40, "holds a ligature caret list"),
            ("sets", 36, 4, "count 4 sets, more than the font's 3 glyphs"),
            ("classes", 4, 200, "lies past the end of its table"),
        ] {
            let mut broken = table.clone();
            broken[at..at + 2].copy_from_slice(&u16::to_be_bytes(word));
            let error = gdef(&broken, &glyphs).unwrap_err();
            assert!(error.contains(phrase), "{edit}: {error}");
        }
        assert!(
            gdef(&words(&[1, 0, 0]), &glyphs)
                .unwrap_err()
                .contains("runs past the end")
        );
    }

    /// A format-14 subtable that holds a base character in both the default and the non-default table of one selector is refused, since a shaper takes the default one.
    #[test]
    fn a_base_character_in_both_tables_of_a_selector_is_refused() {
        let glyphs = order(&["n", "a"]);
        let table = |default_start: u32| -> Vec<u8> {
            // One selector, U+FE00, its default table at 21 holding one range of one character, its non-default table at 29 mapping U+0061 to glyph 1.
            let mut bytes = words(&[14]);
            bytes.extend(39u32.to_be_bytes());
            bytes.extend(1u32.to_be_bytes());
            bytes.extend(&0xFE00u32.to_be_bytes()[1..]);
            bytes.extend(21u32.to_be_bytes());
            bytes.extend(29u32.to_be_bytes());
            bytes.extend(1u32.to_be_bytes());
            bytes.extend(&default_start.to_be_bytes()[1..]);
            bytes.push(0);
            bytes.extend(1u32.to_be_bytes());
            bytes.extend(&0x61u32.to_be_bytes()[1..]);
            bytes.extend(words(&[1]));
            bytes
        };
        assert_eq!(
            format_14(&table(0x62), &glyphs).unwrap(),
            (
                vec![(0xFE00, vec![(0x61, 1)])],
                vec![(0xFE00, vec![(0x62, 0x62)])]
            )
        );
        let error = format_14(&table(0x61), &glyphs).unwrap_err();
        assert!(
            error.contains(
                "holds U+0061 with selector U+FE00 in both its default and its non-default table"
            ),
            "{error}"
        );
    }
}
