//! The compiled font's layout tables: GDEF, GSUB and GPOS from the feature file a font compiles ([`crate::latin_fea::assemble`]) and its glyph order, through the `fea-rs` feature compiler and write-fonts' serializer, with the settlement lookup dispatched between the two ([`crate::pack_gsub`]) and the `usMaxContext` the tables give. [`crate::compile`] hands the result to [`crate::font_tables`] as the font's [`Layout`].
//!
//! # The compile
//!
//! The feature text is compiled whole, in one pass, against the glyph names in glyph order: parsed, validated and compiled by `fea-rs` into write-fonts' owned tables. On the shipped font's feature text it builds the lookups feaLib builds, each of the same type and, but in the settlement lookup as compiled, the same subtables; `engine/tools/compile_parity.py` holds the tables to the Python compile's as fontTools parses them. One difference in what the two compilers hand the dispatch is known: `fea-rs` merges a chained rule into the rule before it when the two have one input slot and the same backtrack, lookahead and lookups, as the union of their input glyphs, so a rule that repeats the rule before it on the same input glyph is dropped, where feaLib keeps it. Such a rule can never match, and the emitter writes none, since it folds the rows of one input and one context into one. It is one file: an `include` is refused, and so is a statement that gives a table other than GDEF, GSUB and GPOS anything to hold (a `table` block for `head`, `hhea`, `vhea`, `OS/2`, `name`, `BASE` or `STAT`, and a `featureNames` or `cvParameters` block, whose names are `name` records), since this compile writes those tables from the font's own data ([`crate::font_tables`]). The feature compiler's warnings, a glyph class defined twice among them, do not stop the compile; each is returned on one line, by its place in the feature file as an error is. A font with no feature text has no layout tables. The Python compile builds GDEF and GSUB from one text and GPOS from another (`compile_font.RuneFea`), so that a kern edit recompiles GPOS alone over a kept GDEF and GSUB; this compile takes the whole text in one pass, fast enough to need no kept tables, and so a GPOS lookup may use a mark filtering set, which that split refuses.
//!
//! # The dispatch
//!
//! Every qualifying chained-context lookup of the compiled GSUB, the settlement lookup at the shipped alphabet's scale, is written as a dispatch on the glyph after the input ([`pack_gsub::pack`]) before the table is serialized, since the serializer cannot write that lookup as compiled: its subtables overflow their lookup's 16-bit offsets. Then no format-2 chained-context subtable of the GSUB may pass the size one subtable's own offsets reach ([`pack_gsub::check_group_sizes`]).
//!
//! # `usMaxContext`
//!
//! The longest context a lookup of GSUB or GPOS reads, as fontTools' `maxCtxFont` computes it over the tables as written: 1 for a single positioning and a single, multiple or alternate substitution; 2 for a pair positioning; a ligature's component count; a contextual rule's glyph count; a chained rule's input and lookahead glyphs together; one more than a reverse chained substitution's lookahead; and nothing for a cursive or mark attachment. The dispatch leaves it as the compiled lookup's: the nested lookups hold every rule whole.
//!
//! # Refusals
//!
//! Each is one line. A feature text that does not parse, validate or compile names the first error by its line and column in the feature file, which the `.fea` sidecar of a compile that succeeds holds, with the token there, that line's text and the compiler's message, and counts the others. A glyph class that holds no glyph (`[]`) is refused the same way before the compile: feaLib refuses one in a positioning rule and in a contextual rule, `fea-rs` compiles it into a lookup that matches nothing, and no emitter of this project writes one. A [`pack_gsub::PackError`] is given as it stands, and a table the serializer cannot write names the table.

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;

use fea_rs::compile::{NopFeatureProvider, NopVariationInfo, Opts};
use fea_rs::parse::SourceLoadError;
use fea_rs::{DiagnosticSet, GlyphMap};
use write_fonts::tables::gpos::{self, Gpos, PositionLookup};
use write_fonts::tables::gsub::{
    self, Gsub, LigatureSubst, ReverseChainSingleSubst, SubstitutionLookup,
};
use write_fonts::tables::layout::{ChainedSequenceContext, SequenceContext};
use write_fonts::types::Tag;

use crate::font_tables::Layout;
use crate::pack_gsub;

/// The name the feature text is compiled under, which no message shows.
const ROOT: &str = "features.fea";
/// The most characters of a feature-file line a refusal quotes.
const QUOTED: usize = 120;

/// The seconds each stage of a layout compile took: the feature compiler, the dispatch, and the serializer.
#[derive(Clone, Copy, Debug, Default)]
pub struct Stages {
    pub features: f64,
    pub pack: f64,
    pub serialize: f64,
}

/// A compiled layout: the tables as bytes with their `usMaxContext`, what the dispatch wrote, the feature compiler's warnings, each one line, and the stages' times.
pub struct Compiled {
    pub layout: Layout,
    pub dispatched: Vec<pack_gsub::Dispatched>,
    pub warnings: Vec<String>,
    pub stages: Stages,
}

/// Where a byte offset of `text` lies: its line and column, both from 1, the column in characters, and the line's text.
fn location(text: &str, offset: usize) -> (usize, usize, &str) {
    let offset = (0..=offset.min(text.len()))
        .rev()
        .find(|at| text.is_char_boundary(*at))
        .unwrap_or(0);
    let start = text[..offset].rfind('\n').map_or(0, |at| at + 1);
    let end = text[offset..]
        .find('\n')
        .map_or(text.len(), |at| offset + at);
    let line = text[..start].matches('\n').count() + 1;
    let column = text[start..offset].chars().count() + 1;
    (line, column, &text[start..end])
}

/// One diagnostic of the feature compiler on one line: its place in the feature file, the token its span covers when that is part of one line, the line there, and the message.
fn describe(text: &str, span: std::ops::Range<usize>, message: &str) -> String {
    let (line, column, source) = location(text, span.start);
    let mut quoted: String = source.trim().chars().take(QUOTED).collect();
    if source.trim().chars().count() > QUOTED {
        quoted.push('…');
    }
    let token = text
        .get(span)
        .map(str::trim)
        .filter(|token| !token.is_empty() && !token.contains('\n') && *token != source.trim())
        .map_or(String::new(), |token| {
            let token: String = token.chars().take(QUOTED).collect();
            format!(", at `{token}`")
        });
    let message = message.split_whitespace().collect::<Vec<_>>().join(" ");
    format!("line {line}, column {column}{token} (`{quoted}`): {message}")
}

/// Where the feature text first writes a glyph class of no glyphs, `[` and `]` with nothing but blanks between them outside a comment, as a byte offset.
fn empty_class(text: &str) -> Option<usize> {
    let mut open: Option<usize> = None;
    let mut comment = false;
    for (at, byte) in text.bytes().enumerate() {
        match byte {
            b'\n' => comment = false,
            _ if comment => {}
            b'#' => comment = true,
            b'[' => open = Some(at),
            b']' => {
                if let Some(open) = open {
                    return Some(open);
                }
            }
            byte if byte.is_ascii_whitespace() => {}
            _ => open = None,
        }
    }
    None
}

/// Takes the warnings out of `diagnostics` into `warnings`, and refuses the errors left, naming the first.
fn sift(
    diagnostics: &DiagnosticSet,
    text: &str,
    stage: &str,
    warnings: &mut Vec<String>,
) -> Result<(), String> {
    let mut errors = Vec::new();
    for diagnostic in diagnostics.diagnostics() {
        let described = describe(text, diagnostic.span(), diagnostic.text());
        if diagnostic.is_error() {
            errors.push(described);
        } else {
            warnings.push(described);
        }
    }
    match errors.as_slice() {
        [] => Ok(()),
        [only] => Err(format!("the feature text does not {stage}: {only}")),
        [first, ..] => Err(format!(
            "the feature text does not {stage}: {first} (the first of {} errors)",
            errors.len()
        )),
    }
}

/// Compiles the feature text `fea` for a font whose glyphs are `glyph_names`, in glyph order (the module docs).
pub fn compile(glyph_names: &[&str], fea: &str) -> Result<Compiled, String> {
    let mut stages = Stages::default();
    let mut warnings = Vec::new();
    let start = Instant::now();
    if let Some(at) = empty_class(fea) {
        return Err(format!(
            "the feature text does not compile: {}",
            describe(fea, at..at, "a glyph class holds no glyph")
        ));
    }
    let glyph_map = GlyphMap::new(glyph_names.iter().copied()).map_err(|error| {
        format!("the glyph order is none a feature file compiles against: {error}")
    })?;
    let source: Arc<str> = Arc::from(fea);
    let resolver = move |path: &Path| -> Result<Arc<str>, SourceLoadError> {
        if path == Path::new(ROOT) {
            Ok(source.clone())
        } else {
            Err(SourceLoadError::new(
                path.to_path_buf(),
                "the feature text is one file, and an `include` names another",
            ))
        }
    };
    let (tree, diagnostics) =
        fea_rs::parse::parse_root(PathBuf::from(ROOT), Some(&glyph_map), Box::new(resolver))
            .map_err(|error| {
                format!(
                    "the feature text does not parse: {}",
                    error.to_string().replace('\n', " ")
                )
            })?;
    sift(&diagnostics, fea, "parse", &mut warnings)?;
    let diagnostics = fea_rs::compile::validate(&tree, &glyph_map, None::<&NopVariationInfo>);
    sift(&diagnostics, fea, "validate", &mut warnings)?;
    let compilation = match fea_rs::compile::compile(
        &tree,
        &glyph_map,
        None::<&NopVariationInfo>,
        None::<&NopFeatureProvider>,
        Opts::new(),
    ) {
        Ok((compilation, diagnostics)) => {
            sift(&diagnostics, fea, "compile", &mut warnings)?;
            compilation
        }
        Err(diagnostics) => {
            sift(&diagnostics, fea, "compile", &mut warnings)?;
            return Err(
                "the feature text does not compile, and the compiler names no error".to_owned(),
            );
        }
    };
    let foreign: Vec<&str> = [
        ("head", compilation.head.is_some()),
        ("hhea", compilation.hhea.is_some()),
        ("vhea", compilation.vhea.is_some()),
        ("OS/2", compilation.os2.is_some()),
        ("name", compilation.name.is_some()),
        ("BASE", compilation.base.is_some()),
        ("STAT", compilation.stat.is_some()),
    ]
    .into_iter()
    .filter_map(|(tag, set)| set.then_some(tag))
    .collect();
    if !foreign.is_empty() {
        return Err(format!(
            "the feature text sets the table{} {}, which the compile writes from the font's own data, not from a feature file",
            if foreign.len() == 1 { "" } else { "s" },
            foreign.join(", ")
        ));
    }
    stages.features = start.elapsed().as_secs_f64();

    let packing = Instant::now();
    let mut gsub = compilation.gsub;
    let dispatched = match gsub.as_mut() {
        Some(gsub) => {
            let dispatched = pack_gsub::pack(gsub, glyph_names, pack_gsub::MIN_SUBTABLES)
                .map_err(|error| error.to_string())?;
            let outer: Vec<usize> = dispatched
                .iter()
                .map(|lookup| lookup.lookup_index)
                .collect();
            pack_gsub::check_group_sizes(gsub, &outer).map_err(|error| error.to_string())?;
            dispatched
        }
        None => Vec::new(),
    };
    let max_context = max_context(gsub.as_ref(), compilation.gpos.as_ref())?;
    stages.pack = packing.elapsed().as_secs_f64();

    let serializing = Instant::now();
    let mut tables: Vec<(Tag, Vec<u8>)> = Vec::new();
    let unwritten = |tag: &str, error: write_fonts::error::Error| {
        format!(
            "{tag} does not serialize: {}",
            error.to_string().replace('\n', " ")
        )
    };
    if let Some(gdef) = &compilation.gdef {
        let bytes = write_fonts::dump_table(gdef).map_err(|error| unwritten("GDEF", error))?;
        tables.push((Tag::new(b"GDEF"), bytes));
    }
    if let Some(gsub) = &gsub {
        let bytes = write_fonts::dump_table(gsub).map_err(|error| unwritten("GSUB", error))?;
        tables.push((Tag::new(b"GSUB"), bytes));
    }
    if let Some(gpos) = &compilation.gpos {
        let bytes = write_fonts::dump_table(gpos).map_err(|error| unwritten("GPOS", error))?;
        tables.push((Tag::new(b"GPOS"), bytes));
    }
    stages.serialize = serializing.elapsed().as_secs_f64();
    Ok(Compiled {
        layout: Layout {
            tables,
            max_context,
        },
        dispatched,
        warnings,
        stages,
    })
}

fn unread(what: &str) -> String {
    format!("the compiled layout holds {what}, whose context this compile does not measure")
}

fn context_length(table: &SequenceContext) -> Result<usize, String> {
    Ok(match table {
        SequenceContext::Format1(table) => table
            .seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.seq_rules.iter())
            .map(|rule| rule.input_sequence.len() + 1)
            .max()
            .unwrap_or(0),
        SequenceContext::Format2(table) => table
            .class_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.class_seq_rules.iter())
            .map(|rule| rule.input_sequence.len() + 1)
            .max()
            .unwrap_or(0),
        SequenceContext::Format3(table) => table.coverages.len(),
        _ => return Err(unread("a contextual subtable past format 3")),
    })
}

fn chain_length(table: &ChainedSequenceContext) -> Result<usize, String> {
    Ok(match table {
        ChainedSequenceContext::Format1(table) => table
            .chained_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.chained_seq_rules.iter())
            .map(|rule| rule.input_sequence.len() + 1 + rule.lookahead_sequence.len())
            .max()
            .unwrap_or(0),
        ChainedSequenceContext::Format2(table) => table
            .chained_class_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.chained_class_seq_rules.iter())
            .map(|rule| rule.input_sequence.len() + 1 + rule.lookahead_sequence.len())
            .max()
            .unwrap_or(0),
        ChainedSequenceContext::Format3(table) => {
            table.input_coverages.len() + table.lookahead_coverages.len()
        }
        _ => return Err(unread("a chained-context subtable past format 3")),
    })
}

fn ligature_length(table: &LigatureSubst) -> Result<usize, String> {
    match table {
        LigatureSubst::Format1(table) => Ok(table
            .ligature_sets
            .iter()
            .flat_map(|set| set.ligatures.iter())
            .map(|ligature| ligature.component_glyph_ids.len() + 1)
            .max()
            .unwrap_or(0)),
        _ => Err(unread("a ligature subtable past format 1")),
    }
}

fn reverse_length(table: &ReverseChainSingleSubst) -> Result<usize, String> {
    match table {
        ReverseChainSingleSubst::Format1(table) => Ok(1 + table.lookahead_coverages.len()),
        _ => Err(unread("a reverse chained subtable past format 1")),
    }
}

/// The greatest of each subtable's length.
fn longest<'t, T: 't>(
    subtables: impl Iterator<Item = &'t T>,
    length: impl Fn(&'t T) -> Result<usize, String>,
) -> Result<usize, String> {
    subtables
        .map(length)
        .try_fold(0, |longest, length| Ok(longest.max(length?)))
}

fn gsub_length(lookup: &SubstitutionLookup) -> Result<usize, String> {
    use gsub::ExtensionSubtable as Extension;
    match lookup {
        SubstitutionLookup::Single(lookup) => Ok(usize::from(!lookup.subtables.is_empty())),
        SubstitutionLookup::Multiple(lookup) => Ok(usize::from(!lookup.subtables.is_empty())),
        SubstitutionLookup::Alternate(lookup) => Ok(usize::from(!lookup.subtables.is_empty())),
        SubstitutionLookup::Ligature(lookup) => {
            longest(lookup.subtables.iter(), |table| ligature_length(table))
        }
        SubstitutionLookup::Contextual(lookup) => {
            longest(lookup.subtables.iter(), |table| context_length(table))
        }
        SubstitutionLookup::ChainContextual(lookup) => {
            longest(lookup.subtables.iter(), |table| chain_length(table))
        }
        SubstitutionLookup::Reverse(lookup) => {
            longest(lookup.subtables.iter(), |table| reverse_length(table))
        }
        SubstitutionLookup::Extension(lookup) => {
            longest(lookup.subtables.iter(), |table| match &**table {
                Extension::Single(_) | Extension::Multiple(_) | Extension::Alternate(_) => Ok(1),
                Extension::Ligature(table) => ligature_length(&table.extension),
                Extension::Contextual(table) => context_length(&table.extension),
                Extension::ChainContextual(table) => chain_length(&table.extension),
                Extension::Reverse(table) => reverse_length(&table.extension),
            })
        }
    }
}

fn gpos_length(lookup: &PositionLookup) -> Result<usize, String> {
    use gpos::ExtensionSubtable as Extension;
    match lookup {
        PositionLookup::Single(lookup) => Ok(usize::from(!lookup.subtables.is_empty())),
        PositionLookup::Pair(lookup) => Ok(2 * usize::from(!lookup.subtables.is_empty())),
        PositionLookup::Cursive(_)
        | PositionLookup::MarkToBase(_)
        | PositionLookup::MarkToLig(_)
        | PositionLookup::MarkToMark(_) => Ok(0),
        PositionLookup::Contextual(lookup) => {
            longest(lookup.subtables.iter(), |table| context_length(table))
        }
        PositionLookup::ChainContextual(lookup) => {
            longest(lookup.subtables.iter(), |table| chain_length(table))
        }
        PositionLookup::Extension(lookup) => {
            longest(lookup.subtables.iter(), |table| match &**table {
                Extension::Single(_) => Ok(1),
                Extension::Pair(_) => Ok(2),
                Extension::Cursive(_)
                | Extension::MarkToBase(_)
                | Extension::MarkToLig(_)
                | Extension::MarkToMark(_) => Ok(0),
                Extension::Contextual(table) => context_length(&table.extension),
                Extension::ChainContextual(table) => chain_length(&table.extension),
            })
        }
    }
}

/// The `usMaxContext` of the tables (the module docs' third section).
pub fn max_context(gsub: Option<&Gsub>, gpos: Option<&Gpos>) -> Result<u16, String> {
    let mut longest = 0usize;
    if let Some(list) = gsub.and_then(|gsub| gsub.lookup_list.as_ref()) {
        for lookup in &list.lookups {
            longest = longest.max(gsub_length(lookup)?);
        }
    }
    if let Some(list) = gpos.and_then(|gpos| gpos.lookup_list.as_ref()) {
        for lookup in &list.lookups {
            longest = longest.max(gpos_length(lookup)?);
        }
    }
    u16::try_from(longest).map_err(|_| format!("a lookup reads a context of {longest} glyphs"))
}

#[cfg(test)]
mod tests {
    use super::*;

    const GLYPHS: [&str; 8] = [".notdef", "space", "a", "b", "c", "f_i", "acute", "uni200C"];

    fn tables(fea: &str) -> (Vec<String>, u16) {
        let compiled = compile(&GLYPHS, fea).unwrap();
        assert_eq!(compiled.warnings, [""; 0]);
        (
            compiled
                .layout
                .tables
                .iter()
                .map(|(tag, _)| tag.to_string())
                .collect(),
            compiled.layout.max_context,
        )
    }

    /// Each lookup kind's context, as fontTools' `maxCtxFont` gives it for the feaLib compile of the same text.
    #[test]
    fn the_longest_context_is_the_one_fonttools_computes() {
        for (fea, held, context) in [
            ("feature ss01 { sub a by b; } ss01;", &["GSUB"][..], 1),
            ("feature ccmp { sub f_i by a b; } ccmp;", &["GSUB"], 1),
            ("feature kern { pos a b -50; } kern;", &["GPOS"], 2),
            (
                "feature liga { sub a b c by f_i; sub a b by f_i; } liga;",
                &["GSUB"],
                3,
            ),
            ("feature calt { sub b a' b c by b; } calt;", &["GSUB"], 3),
            (
                "lookup k { pos a -10; } k; feature kern { pos a' lookup k b' c' a; } kern;",
                &["GPOS"],
                4,
            ),
            (
                "feature mark { markClass acute <anchor 0 300> @top; pos base a <anchor 100 300> mark @top; } mark;",
                &["GDEF", "GPOS"],
                0,
            ),
            (
                "feature curs { pos cursive a <anchor 0 0> <anchor 100 0>; } curs;",
                &["GPOS"],
                0,
            ),
            ("feature rvrn { rsub a' b c by b; } rvrn;", &["GSUB"], 3),
            (
                "feature mark { markClass acute <anchor 0 300> @top; pos base a <anchor 100 300> mark @top; } mark;\nfeature liga { sub a b by f_i; } liga;\nfeature calt { sub a' b c by b; } calt;",
                &["GDEF", "GSUB", "GPOS"],
                3,
            ),
            ("feature kern {\n} kern;", &[], 0),
        ] {
            assert_eq!(
                tables(fea),
                (held.iter().map(|tag| (*tag).to_owned()).collect(), context),
                "{fea}"
            );
        }
    }

    /// A warning does not stop the compile and is returned by its place in the feature file.
    #[test]
    fn a_warning_of_the_feature_compiler_is_returned() {
        let compiled = compile(
            &GLYPHS,
            "@pair = [a b];\n@pair = [b c];\nfeature ss01 {\n    sub @pair by a;\n} ss01;",
        )
        .unwrap();
        assert_eq!(
            compiled.warnings,
            ["line 2, column 1, at `@pair` (`@pair = [b c];`): duplicate glyph class definition"]
        );
        assert_eq!(compiled.layout.tables.len(), 1);
    }

    /// A lookup short of the dispatch's minimum is written as compiled, and nothing is dispatched.
    #[test]
    fn a_small_chained_lookup_is_written_as_compiled() {
        let compiled = compile(
            &GLYPHS,
            "lookup out { sub a by b; } out;\nfeature calt { sub a' lookup out [b c]; sub a' lookup out c b; } calt;",
        )
        .unwrap();
        assert_eq!(compiled.dispatched, []);
        assert_eq!(compiled.layout.max_context, 3);
    }

    #[test]
    fn a_feature_text_that_does_not_compile_names_its_first_error_on_one_line() {
        let refused = |fea: &str| compile(&GLYPHS, fea).err().expect("a refusal");
        assert_eq!(
            refused("feature kern {\n    pos [a zed] [b] -50;\n} kern;"),
            "the feature text does not validate: line 2, column 12, at `zed` (`pos [a zed] [b] -50;`): glyph not in font"
        );
        assert_eq!(
            refused("feature liga {\n    sub a b by f_i\n} liga;"),
            "the feature text does not parse: line 2, column 19 (`sub a b by f_i`): Expected ';'"
        );
        assert_eq!(
            refused("lookup x {\n    sub a by b;\n} x;\nfeature liga {\n    lookup y;\n} liga;"),
            "the feature text does not validate: line 5, column 12, at `y` (`lookup y;`): lookup is not defined"
        );
        assert_eq!(
            refused("@c = [a b];\nfeature liga {\n    sub @d by zed;\n    sub @e by c;\n} liga;"),
            "the feature text does not validate: line 3, column 9, at `@d` (`sub @d by zed;`): undefined glyph class (the first of 3 errors)"
        );
        assert_eq!(
            refused("# none: []\nfeature kern {\n    pos [a] [ ] -50;\n} kern;"),
            "the feature text does not compile: line 3, column 13 (`pos [a] [ ] -50;`): a glyph class holds no glyph"
        );
        assert_eq!(
            refused("@none = [];\nfeature ss01 {\n    sub a by b;\n} ss01;"),
            "the feature text does not compile: line 1, column 9 (`@none = [];`): a glyph class holds no glyph"
        );
        assert_eq!(
            refused("include(other.fea);\nfeature kern {\n    pos a b -50;\n} kern;"),
            "the feature text does not parse: line 1, column 9, at `other.fea` (`include(other.fea);`): Failed to load source at 'other.fea': 'the feature text is one file, and an `include` names another'"
        );
        assert_eq!(
            refused(
                "table OS/2 {\n    TypoAscender 500;\n} OS/2;\ntable head {\n    FontRevision 1.500;\n} head;"
            ),
            "the feature text sets the tables head, OS/2, which the compile writes from the font's own data, not from a feature file"
        );
    }

    #[test]
    fn a_place_in_the_feature_text_is_a_line_and_a_column() {
        let text = "one\ntwo ·three\n";
        assert_eq!(location(text, 0), (1, 1, "one"));
        assert_eq!(location(text, 4), (2, 1, "two ·three"));
        assert_eq!(location(text, 10), (2, 6, "two ·three"));
        assert_eq!(location(text, 9), (2, 5, "two ·three"));
        assert_eq!(location(text, 999), (3, 1, ""));
        assert_eq!(empty_class("[a] # []\n[\t\n ]"), Some(9));
        assert_eq!(empty_class("[a] [b c] # [ ]"), None);
    }
}
