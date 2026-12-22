//! The compiled font's layout tables: GDEF, GSUB and GPOS from the feature file a font compiles ([`crate::latin_fea::assemble`]) and its glyph order, through the `fea-rs` feature compiler and write-fonts' serializer, with the settlement lookup dispatched between the two ([`crate::pack_gsub`]) and the `usMaxContext` the tables give. [`crate::compile`] hands the result to [`crate::font_tables`] as the font's [`Layout`].
//!
//! # The compile
//!
//! The feature text is compiled whole, in one pass, against the glyph names in glyph order: parsed, validated and compiled by `fea-rs` into write-fonts' owned tables. `fea-rs` merges a chained rule into the rule before it when the two have one input slot and the same backtrack, lookahead and lookups, as the union of their input glyphs, so a rule that repeats the rule before it on the same input glyph is dropped. Such a rule can never match, and the emitter writes none, since it folds the rows of one input and one context into one. Merged rules are fewer subtables, so whether a chained lookup reaches the dispatch's subtable minimum ([`pack_gsub::MIN_SUBTABLES`]) is counted after the merge; the settlement lookup lies far above the minimum. It is one file: an `include` is refused, and so is a statement that gives a table other than GDEF, GSUB and GPOS anything to hold (a `table` block for `head`, `hhea`, `vhea`, `OS/2`, `name`, `BASE` or `STAT`, and a `featureNames` or `cvParameters` block, whose names are `name` records), since this compile writes those tables from the font's own data ([`crate::font_tables`]). The feature compiler's warnings, a glyph class defined twice among them, do not stop the compile; each is returned on one line, by its place in the feature file as an error is. A font with no feature text has no layout tables. The parse, the validation, the checks and the feature compiler are [`front_end`], which a kern recompile ([`crate::kern_compile`]) runs over a kern text alone. The compile takes the whole text in one pass, fast enough to need no kept tables, so a GPOS lookup may use a mark filtering set.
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
//! Each is one line. A feature text that does not parse, validate or compile names the first error by its line and column in the feature file, which the `.fea` sidecar of a compile that succeeds holds, with the token there, that line's text and the compiler's message, and counts the others. Before the compile, the feature text on which `fea-rs` and feaLib compile differently with neither raising an error is refused the same way, by the statement that makes the difference ([`crate::fea_guard`], whose docs say how each was found): a `subtable;` break in a pair-positioning lookup; a glyph substituted, given alternates or positioned a second time in one lookup, or put a second time in one mark class; a lookup reference while a lookup of its block's rules is open; a rule after a `script` statement naming the language system in force that joins the lookup before it; a deletion (`sub … by NULL`) beside a rule of another type; two mark attachment classes that share a glyph; a `language` statement that inherits its feature's first rules; and a bare number as a value in a named lookup of a vertical feature. So is a number that does not fit its 16-bit field, at which `fea-rs` panics. After the compile, the lookups `fea-rs` built are held to the ones that check expects, and a disagreement is refused naming the feature or lookup ([`crate::fea_guard::cross_check`]). A glyph class that holds no glyph (`[]`) is refused the same way before the compile: feaLib refuses one in a positioning rule and in a contextual rule, `fea-rs` compiles it into a lookup that matches nothing, and no emitter of this project writes one. A [`pack_gsub::PackError`] is given as it stands, and a table the serializer cannot write names the table.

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

use crate::fea_guard;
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

/// Parses, validates, checks ([`crate::fea_guard`]) and compiles the feature text `fea` for a font whose glyphs are `glyph_names`, or for a rune kern text compiled alone when `kern_alone` ([`crate::fea_guard::kern_alone`]), into the feature compiler's owned tables, which it holds to the lookups the check expects ([`crate::fea_guard::cross_check`]), its warnings put in `warnings`; the refusals are the module docs'.
pub fn front_end(
    glyph_names: &[&str],
    fea: &str,
    kern_alone: bool,
    warnings: &mut Vec<String>,
) -> Result<fea_rs::compile::Compilation, String> {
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
    sift(&diagnostics, fea, "parse", warnings)?;
    let diagnostics = fea_rs::compile::validate(&tree, &glyph_map, None::<&NopVariationInfo>);
    sift(&diagnostics, fea, "validate", warnings)?;
    let refused = |(span, reason): fea_guard::Refusal| {
        format!(
            "the feature text does not compile: {}",
            describe(fea, span, &reason)
        )
    };
    if kern_alone {
        fea_guard::kern_alone(tree.root().iter_children()).map_err(refused)?;
    }
    let model = fea_guard::check(tree.root(), glyph_names).map_err(refused)?;
    let compilation = match fea_rs::compile::compile(
        &tree,
        &glyph_map,
        None::<&NopVariationInfo>,
        None::<&NopFeatureProvider>,
        Opts::new(),
    ) {
        Ok((compilation, diagnostics)) => {
            sift(&diagnostics, fea, "compile", warnings)?;
            compilation
        }
        Err(diagnostics) => {
            sift(&diagnostics, fea, "compile", warnings)?;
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
    fea_guard::cross_check(&model, compilation.gsub.as_ref(), compilation.gpos.as_ref())
        .map_err(|reason| format!("the feature text does not compile: {reason}"))?;
    Ok(compilation)
}

/// Compiles the feature text `fea` for a font whose glyphs are `glyph_names`, in glyph order (the module docs).
pub fn compile(glyph_names: &[&str], fea: &str) -> Result<Compiled, String> {
    let mut stages = Stages::default();
    let mut warnings = Vec::new();
    let start = Instant::now();
    let compilation = front_end(glyph_names, fea, false, &mut warnings)?;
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
            names: Vec::new(),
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

/// The longest context a GSUB lookup reads (the module docs' third section).
pub fn gsub_length(lookup: &SubstitutionLookup) -> Result<usize, String> {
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

/// The longest context a GPOS lookup reads (the module docs' third section).
pub fn gpos_length(lookup: &PositionLookup) -> Result<usize, String> {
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

    const LATIN: [&str; 21] = [
        ".notdef", "space", "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "o", "u", "A",
        "T", "V", "Y", "ae", "uni0300",
    ];

    /// The feature texts on which the two compilers differ without an error (`fea_guard`'s module docs), each from the cases the layout step's review compiled through both, refused by the statement that makes the difference.
    #[test]
    fn the_feature_text_fealib_and_fea_rs_compile_differently_is_refused() {
        let refused = |fea: &str| compile(&LATIN, fea).err().expect("a refusal");
        let pair_break = "a `subtable;` break in a pair-positioning lookup, which fea-rs keeps in its place where feaLib writes every glyph pair ahead of every class pair, so the two compilers kern differently";
        assert_eq!(
            refused(
                "feature kern {\n    pos [T Y] [o u] -30;\n    subtable;\n    pos Y o 15;\n} kern;"
            ),
            format!(
                "the feature text does not compile: line 3, column 5 (`subtable;`): {pair_break}"
            )
        );
        assert_eq!(
            refused(
                "feature kern {\n    lookup EN {\n        pos [T Y] [o u] -30;\n        subtable;\n        enum pos Y [o e] 15;\n    } EN;\n} kern;"
            ),
            format!(
                "the feature text does not compile: line 4, column 9 (`subtable;`): {pair_break}"
            )
        );
        let substituted = "is substituted a second time in one lookup, by another replacement, which feaLib refuses as already defined and fea-rs takes in place of the first";
        assert_eq!(
            refused("feature ss17 {\n    sub a by b;\n    sub a by c;\n} ss17;"),
            format!(
                "the feature text does not compile: line 3, column 5 (`sub a by c;`): `a` {substituted}"
            )
        );
        assert_eq!(
            refused("feature ss17 {\n    sub ae by a e;\n    sub ae by e a;\n} ss17;"),
            format!(
                "the feature text does not compile: line 3, column 5 (`sub ae by e a;`): `ae` {substituted}"
            )
        );
        assert_eq!(
            refused("feature ss15 {\n    sub a by b;\n    lookupflag 0;\n    sub a by c;\n} ss15;"),
            format!(
                "the feature text does not compile: line 4, column 5 (`sub a by c;`): `a` {substituted}"
            )
        );
        assert_eq!(
            refused("feature ss15 {\n    sub [a b] by [c d];\n    sub a by e;\n} ss15;"),
            format!(
                "the feature text does not compile: line 3, column 5 (`sub a by e;`): `a` {substituted}"
            )
        );
        assert_eq!(
            refused("feature ss15 {\n    sub a by b;\n    sub a by c d;\n} ss15;"),
            format!(
                "the feature text does not compile: line 3, column 5 (`sub a by c d;`): `a` {substituted}"
            )
        );
        assert_eq!(
            refused(
                "feature liga {\n    lookup SG {\n        sub [a b c] by d;\n        subtable;\n        sub a by e;\n    } SG;\n} liga;"
            ),
            format!(
                "the feature text does not compile: line 5, column 9 (`sub a by e;`): `a` {substituted}"
            )
        );
        assert_eq!(
            refused("feature ss01 { sub a from [b c]; sub a from [d e]; } ss01;"),
            "the feature text does not compile: line 1, column 34, at `sub a from [d e];` (`feature ss01 { sub a from [b c]; sub a from [d e]; } ss01;`): `a` is given alternates a second time in one lookup, which feaLib refuses as already defined and fea-rs takes in place of the first"
        );
        assert_eq!(
            refused("feature ss01 { pos a 10; pos a 20; } ss01;"),
            "the feature text does not compile: line 1, column 26, at `pos a 20;` (`feature ss01 { pos a 10; pos a 20; } ss01;`): `a` is positioned a second time in one lookup, by another value, which feaLib refuses as already defined and fea-rs takes in place of the first"
        );
        assert_eq!(
            refused(
                "feature ss15 {\n    pos [a b] 10;\n    subtable;\n    pos a <0 0 30 0>;\n} ss15;"
            ),
            "the feature text does not compile: line 4, column 5 (`pos a <0 0 30 0>;`): `a` is positioned a second time in one lookup, by another value, which feaLib refuses as already defined and fea-rs takes in place of the first"
        );
        assert_eq!(
            refused(
                "markClass [uni0300] <anchor 0 500> @TOPR;\nmarkClass [uni0300] <anchor 0 700> @TOPR;\nfeature ss03 { pos base a <anchor 100 400> mark @TOPR; } ss03;"
            ),
            "the feature text does not compile: line 2, column 1 (`markClass [uni0300] <anchor 0 700> @TOPR;`): `uni0300` is put in the mark class `@TOPR` a second time, which feaLib refuses as already defined and fea-rs takes in place of the first"
        );
        let deletion = "a deletion (`by NULL`) beside a rule of another type, with no `language` statement or `script` statement of another language system between them, whose lookups feaLib and fea-rs register differently";
        for (fea, line) in [
            (
                "feature ss15 {\n    sub a by b;\n    sub f by NULL;\n} ss15;",
                "line 3, column 5 (`sub f by NULL;`)",
            ),
            (
                "feature ss15 {\n    sub f by NULL;\n    sub g h by i;\n} ss15;",
                "line 2, column 5 (`sub f by NULL;`)",
            ),
            (
                "feature ss15 {\n    sub g h by i;\n    sub f by NULL;\n} ss15;",
                "line 3, column 5 (`sub f by NULL;`)",
            ),
            (
                "lookup L {\n    sub a by b;\n    sub f by NULL;\n} L;\nfeature ss15 {\n    lookup L;\n} ss15;",
                "line 3, column 5 (`sub f by NULL;`)",
            ),
            (
                "feature ss15 {\n    sub ae by a e;\n    sub b from [c d];\n    sub f by NULL;\n    sub g h by i;\n    sub g h j by k;\n} ss15;",
                "line 4, column 5 (`sub f by NULL;`)",
            ),
            (
                "feature ss15 {\n    sub b by c;\n    script DFLT;\n    sub a by NULL;\n} ss15;",
                "line 4, column 5 (`sub a by NULL;`)",
            ),
        ] {
            assert_eq!(
                refused(fea),
                format!("the feature text does not compile: {line}: {deletion}"),
                "{fea}"
            );
        }
    }

    /// A lookup reference while a lookup of the block's own rules is open, which `fea-rs` registers ahead of that lookup and leaves open, and a rule that joins the lookup before a `script` statement naming the language system in force, which `fea-rs` closes and feaLib keeps open, are refused; flags are compared as `fea-rs` resolves them, so two spellings of one flag, or two classes of one set of glyphs, are one lookup.
    #[test]
    fn what_fea_rs_groups_otherwise_than_fealib_is_refused() {
        let refused = |fea: &str| compile(&LATIN, fea).err().expect("a refusal");
        let reference = "a lookup reference after a rule of this block whose lookup is still open, which fea-rs registers ahead of that lookup and keeps it open past the reference, where feaLib registers it after that lookup and closes it, so the two compilers build different lookups";
        for fea in [
            "lookup L {\n    sub k by j;\n} L;\nfeature ss18 {\n    sub a by b;\n    lookup L;\n    sub b by c;\n} ss18;",
            "lookup L {\n    sub k by j;\n} L;\nfeature ss18 {\n    sub a by b;\n    lookup L;\n    sub a by c;\n} ss18;",
            "lookup L {\n    pos k 5;\n} L;\nfeature ss18 {\n    pos a 10;\n    lookup L;\n} ss18;",
            "lookup L {\n    sub k by j;\n} L;\nfeature ss18 {\n    sub a by b;\n    lookup L;\n    language dflt;\n    sub b by c;\n} ss18;",
        ] {
            assert_eq!(
                refused(fea),
                format!(
                    "the feature text does not compile: line 6, column 5 (`lookup L;`): {reference}"
                ),
                "{fea}"
            );
        }
        assert_eq!(
            refused("feature ss18 {\n    sub a by b;\n    script DFLT;\n    sub b by c;\n} ss18;"),
            "the feature text does not compile: line 4, column 5 (`sub b by c;`): a rule after a `script` statement that names the language system already in force, which fea-rs starts another lookup at where feaLib adds the rule to the lookup before the statement, so the two compilers build different lookups"
        );
        let substituted = "`a` is substituted a second time in one lookup, by another replacement, which feaLib refuses as already defined and fea-rs takes in place of the first";
        for fea in [
            "feature ss18 {\n    lookupflag IgnoreMarks;\n    sub a by b;\n    lookupflag 8;\n    sub a by c;\n} ss18;",
            "feature ss18 {\n    lookupflag RightToLeft IgnoreMarks;\n    sub a by b;\n    lookupflag IgnoreMarks RightToLeft;\n    sub a by c;\n} ss18;",
            "@M1 = [uni0300 e];\n@M2 = [e uni0300];\nfeature ss18 {\n    lookupflag UseMarkFilteringSet @M1;\n    sub a by b;\n    lookupflag UseMarkFilteringSet @M2;\n    sub a by c;\n} ss18;",
        ] {
            let line = fea
                .lines()
                .position(|line| line.trim() == "sub a by c;")
                .unwrap()
                + 1;
            assert_eq!(
                refused(fea),
                format!(
                    "the feature text does not compile: line {line}, column 5 (`sub a by c;`): {substituted}"
                ),
                "{fea}"
            );
        }
        for fea in [
            "lookup L {\n    sub k by j;\n} L;\nfeature ss18 {\n    lookup L;\n    sub a by b;\n    sub b by c;\n} ss18;",
            "lookup L {\n    sub k by j;\n} L;\nfeature ss18 {\n    sub a by b;\n    language dflt;\n    lookup L;\n    sub b by c;\n} ss18;",
            "feature ss18 {\n    sub a by b;\n    script latn;\n    sub b by c;\n} ss18;",
            "feature ss15 {\n    sub b by c;\n    language dflt;\n    sub a by NULL;\n} ss15;",
            "@M1 = [uni0300 e];\n@M2 = [e];\nfeature ss18 {\n    lookupflag UseMarkFilteringSet @M1;\n    sub a by b;\n    lookupflag UseMarkFilteringSet @M2;\n    sub a by c;\n} ss18;",
            "feature calt {\n    sub a' b by c;\n    sub d' e by f;\n    pos a' 10 b;\n} calt;\nfeature ss16 { sub a from [b c]; } ss16;\nfeature aalt {\n    feature ss16;\n} aalt;",
        ] {
            assert!(compile(&LATIN, fea).is_ok(), "{fea}");
        }
    }

    /// The constructs the two compilers part on in the classes of a flag, the languages a rule is registered under and the axis of a bare value are refused, and what is written so that they agree is not; so is a number past its field, at which `fea-rs` panics.
    #[test]
    fn a_class_a_language_an_axis_and_a_number_the_compilers_part_on_are_refused() {
        let refused = |fea: &str| compile(&LATIN, fea).err().expect("a refusal");
        let ok = |fea: &str| assert!(compile(&LATIN, fea).is_ok(), "{fea}");
        let attachment = |second: &str| {
            format!(
                "feature liga {{\n    lookupflag MarkAttachmentType [uni0300];\n    sub a b by c;\n    lookupflag MarkAttachmentType {second};\n    sub b c by a;\n}} liga;"
            )
        };
        assert_eq!(
            refused(&attachment("[a uni0300]")),
            "the feature text does not compile: line 4, column 5 (`lookupflag MarkAttachmentType [a uni0300];`): `uni0300` is in this mark attachment class and in another of other glyphs, where GDEF gives a glyph one, which feaLib refuses and fea-rs settles by an order that changes from run to run"
        );
        ok(&attachment("[uni0300 uni0300]"));
        ok(&attachment("[a]"));

        let inherits = "a `language` statement that inherits the rules before this feature's first `script` or `language` statement, which feaLib gives the language and fea-rs can leave out of it: write the rules again under the language, with `exclude_dflt`";
        for first in ["sub a by b;", "lookup L;", "lookup M { sub a by b; } M;"] {
            for script in ["script latn; ", ""] {
                let text = |language: &str| {
                    format!(
                        "languagesystem DFLT dflt;\nlanguagesystem latn dflt;\nlookup L {{ sub e by f; }} L;\nfeature locl {{\n    {first}\n    {script}\n    {language}\n    sub c by d;\n}} locl;"
                    )
                };
                assert_eq!(
                    refused(&text("language TRK;")),
                    format!(
                        "the feature text does not compile: line 7, column 5 (`language TRK;`): {inherits}"
                    )
                );
                ok(&text("language TRK exclude_dflt;"));
                ok(&text("language dflt;"));
            }
        }
        ok(
            "languagesystem DFLT dflt;\nfeature locl {\n    script latn;\n    sub a by b;\n    language TRK;\n    sub c by d;\n} locl;",
        );

        for statement in [
            "script latn;",
            "language TRK;",
            "language TRK exclude_dflt;",
        ] {
            assert_eq!(
                refused(&format!(
                    "feature locl {{\n    sub a by b;\n    lookup K {{\n        {statement}\n        sub c by d;\n    }} K;\n}} locl;"
                )),
                format!(
                    "the feature text does not compile: line 4, column 9 (`{statement}`): a `script` or `language` statement in a lookup block, whose language can inherit the rules before the block, which feaLib gives it and fea-rs can leave out of it: write the statement in the feature, outside its lookup blocks"
                )
            );
        }

        for (body, line, script) in [
            (
                "language TRK;\n    language dflt;\n    sub a by b;\n    language TRK;",
                5,
                "DFLT",
            ),
            (
                "script latn;\n    language TRK;\n    sub a by b;\n    language TRK;",
                5,
                "latn",
            ),
            (
                "script latn;\n    language TRK;\n    script DFLT;\n    script latn;\n    language TRK;",
                6,
                "latn",
            ),
        ] {
            assert_eq!(
                refused(&format!(
                    "feature locl {{\n    {body}\n    sub c by d;\n}} locl;"
                )),
                format!(
                    "the feature text does not compile: line {line}, column 5 (`language TRK;`): the feature names the language `TRK` a second time under the script `{script}`, where feaLib can give the language the rules the script's default language holds by then in place of those it had, and fea-rs keeps what the first statement gave it: write the language's rules under one statement"
                )
            );
        }
        // One language under two scripts or in two feature blocks, and `dflt` twice, compile alike.
        ok(
            "feature locl {\n    script latn;\n    language TRK;\n    sub a by b;\n    language dflt;\n    sub b by c;\n    language dflt;\n    sub e by f;\n    script cyrl;\n    language TRK;\n    sub c by d;\n} locl;\nfeature locl {\n    script latn;\n    language TRK;\n    sub d by e;\n} locl;",
        );

        let again = "a rule after a `script` statement that names the language system already in force, which fea-rs starts another lookup at where feaLib adds the rule to the lookup before the statement, so the two compilers build different lookups";
        for repeats in 1..4 {
            assert_eq!(
                refused(&format!(
                    "feature ss18 {{\n    sub a by b;\n    {}\n    sub b by c;\n}} ss18;",
                    "script DFLT; ".repeat(repeats)
                )),
                format!(
                    "the feature text does not compile: line 4, column 5 (`sub b by c;`): {again}"
                )
            );
        }

        let bare = "a bare number as a value record in a named lookup of a vertical feature, which feaLib reads as a y advance and fea-rs as an x advance: write the whole record, `<0 0 0 y>`";
        for rule in ["pos a b -50;", "pos a -50;", "pos a' -50 b;"] {
            let vertical = |tag: &str, rule: &str| {
                format!("feature {tag} {{\n    lookup K {{\n        {rule}\n    }} K;\n}} {tag};")
            };
            assert_eq!(
                refused(&vertical("vkrn", rule)),
                format!("the feature text does not compile: line 3, column 9 (`{rule}`): {bare}")
            );
            ok(&vertical("vkrn", &rule.replace("-50", "<0 0 0 -50>")));
            ok(&vertical("kern", rule));
            ok(&format!("feature vkrn {{\n    {rule}\n}} vkrn;"));
        }

        for (statement, number) in [
            ("pos a b 32768;", "32768"),
            ("pos a <0 0 -32769 0>;", "-32769"),
            ("pos cursive a <anchor 40000 0> <anchor NULL>;", "40000"),
        ] {
            let message = refused(&format!("feature kern {{\n    {statement}\n}} kern;"));
            assert!(
                message.starts_with("the feature text does not compile: line 2, column ")
                    && message.ends_with(&format!(
                        ": the number {number} does not fit its 16-bit field, -32,768 to 32,767"
                    )),
                "{message}"
            );
        }
        ok("feature kern {\n    lookupflag 32768;\n    pos a b 5;\n} kern;");
        ok("feature kern {\n    pos a <0 0 32767 -32768>;\n} kern;");
    }

    /// The compiled lookups are held to the ones the check expects, so a construct the check reads otherwise than `fea-rs` is refused, naming the feature.
    #[test]
    fn a_disagreement_with_fea_rs_s_lookups_is_refused() {
        let compilation = front_end(
            &LATIN,
            "feature ss18 {\n    sub a by b;\n} ss18;",
            false,
            &mut Vec::new(),
        )
        .unwrap();
        let expected = |kind, value| fea_guard::Model {
            gsub: vec![fea_guard::Expected {
                kind,
                flags: fea_guard::Flags {
                    value,
                    filter: None,
                },
                owner: "ss18".to_owned(),
            }],
            gpos: Vec::new(),
        };
        assert_eq!(
            fea_guard::cross_check(
                &expected(fea_guard::LookupKind::SingleSub, 0),
                compilation.gsub.as_ref(),
                None
            ),
            Ok(())
        );
        assert_eq!(
            fea_guard::cross_check(
                &expected(fea_guard::LookupKind::SingleSub, 8),
                compilation.gsub.as_ref(),
                None
            )
            .unwrap_err(),
            "fea-rs built GSUB lookup 0 for `ss18` as type 1 with flag 0x0000, where the check expects SingleSub with flag 0x0008: this compile's reading of the feature text and fea-rs's disagree, so the text is refused rather than compiled to lookups feaLib might not build"
        );
        assert_eq!(
            fea_guard::cross_check(
                &fea_guard::Model::default(),
                compilation.gsub.as_ref(),
                None
            )
            .unwrap_err(),
            "fea-rs built GSUB lookup 0, type 1 with flag 0x0000, which the check does not expect after no lookup: this compile's reading of the feature text and fea-rs's disagree, so the text is refused rather than compiled to lookups feaLib might not build"
        );
    }

    /// What both compilers compile alike passes the check: a rule repeated as it stands, the same glyph in lookups a `lookupflag`, a `script` or another rule type keeps apart, an `enum pos` rule with no break, class and glyph pairs with no break, a deletion beside multiple substitutions or with a ligature in a lookup block of its own, and alternates or substitutions inside `aalt`.
    #[test]
    fn the_feature_text_both_compilers_compile_alike_passes() {
        for fea in [
            "feature ss15 {\n    sub a by b;\n    sub a by b;\n} ss15;",
            "feature ss15 {\n    sub ae by a e;\n    sub ae by a e;\n} ss15;",
            "feature ss15 {\n    pos a 10;\n    pos a <0 0 10 0>;\n} ss15;",
            "@x = [a b];\nfeature ss15 {\n    sub @x by c;\n    lookupflag IgnoreMarks;\n    sub a by e;\n} ss15;",
            "feature ss15 {\n    sub a by b;\n    script latn;\n    sub a by e;\n} ss15;",
            "feature ss15 {\n    sub a by b;\n    lookup L {\n        sub a by c;\n    } L;\n    sub a by d;\n} ss15;",
            "feature kern {\n    pos [T Y] [o u] -30;\n    enum pos Y [o e] 15;\n} kern;",
            "@KL = [A V];\nfeature kern {\n    pos @KL [a o e] -50;\n    pos V o -90;\n    pos A <10 0 20 0> a <5 0 5 0>;\n} kern;",
            "feature ss15 {\n    sub ae by a e;\n    sub f by NULL;\n    sub g by NULL;\n} ss15;",
            "feature ss15 {\n    lookup L {\n        sub g h by i;\n    } L;\n    sub f by NULL;\n} ss15;",
            "feature ss16 { sub a from [b c]; } ss16;\nfeature aalt {\n    feature ss16;\n    sub a from [d e];\n} aalt;",
            "markClass [uni0300] <anchor 0 500> @A;\nmarkClass [a] <anchor 0 500> @A;\nfeature mark { pos base b <anchor 1 1> mark @A; } mark;",
        ] {
            assert!(compile(&LATIN, fea).is_ok(), "{fea}");
        }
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
