//! Junior's Quikscript feature code, as `build_family.junior_fea` writes it, byte for byte: the registry's cosmetic sets and its isolated overlay as single substitutions, then the namer dot's `calt` lookup ([`crate::emit_gsub::namer_dot_lookup`] under no prefix). [`crate::compile`] writes it after the Latin features when a Junior request names its parts ([`JuniorCode`]).
//!
//! - Each cosmetic set (a registry feature whose `overlay` is `cosmetic`), in tag order, substitutes each letter by its cosmetic copy, `sub <letter> by <copy>;` in the letters' order, and is left out when it has no copy.
//! - Each isolated overlay (`overlay: isolated`, ss10), in tag order, substitutes every Junior glyph that is not a bare letter by its letter, in the glyphs' order.
//! - The namer dot lowers before each Junior glyph of a rune in the `shorts` predicate class, but before a ZWNJ and after a mid-word glyph ([`midword_glyphs`]) with no ZWNJ between them, as one `calt` lookup; it is left out when no glyph follows.
//!
//! The sets come first, one block a line apart from the next, then a blank line and the namer dot's lookup and its `calt` feature; an empty part is left out with its blank line.

use crate::emit_gsub::namer_dot_lookup;
use crate::font_data::{FontSources, GlyphNames, resolve_codepoint};

/// The namer dot and its lowered form (`build_family.NAMER_DOT`, `NAMER_DOT_LOWERED`).
const NAMER_DOT: (&str, &str) = ("periodcentered", "periodcentered.lowered");

/// What Junior's feature code is written from, as `build_family.family_glyphs` and the registry give it: the letter each Junior Quikscript glyph draws (`FamilyGlyphs.letters`, a bare letter naming itself), each cosmetic set's substitutions from letter to copy (`FamilyGlyphs.cosmetic`), the registry's cosmetic sets and isolated overlays, and the runes of the `shorts` predicate class.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct JuniorCode {
    pub letters: Vec<(String, String)>,
    pub cosmetic: Vec<(String, Vec<(String, String)>)>,
    pub cosmetic_sets: Vec<String>,
    pub isolated_sets: Vec<String>,
    pub shorts: Vec<String>,
}

/// `build_family._single_feature`: one feature of single substitutions in source order, or `None` for none.
fn single_feature(tag: &str, pairs: &[(&str, &str)]) -> Option<String> {
    if pairs.is_empty() {
        return None;
    }
    let mut pairs = pairs.to_vec();
    pairs.sort_unstable();
    let mut lines = vec![format!("feature {tag} {{")];
    lines.extend(
        pairs
            .iter()
            .map(|(source, target)| format!("    sub {source} by {target};")),
    );
    lines.push(format!("}} {tag};"));
    Some(lines.join("\n"))
}

/// `build_family.junior_fea` over `code` and the mid-word glyphs `midword` (the module docs).
pub fn feature_code(code: &JuniorCode, midword: &[String]) -> String {
    let sorted = |tags: &[String]| -> Vec<String> {
        let mut tags = tags.to_vec();
        tags.sort_unstable();
        tags
    };
    let mut blocks: Vec<Option<String>> = Vec::new();
    for tag in sorted(&code.cosmetic_sets) {
        let pairs: Vec<(&str, &str)> = code
            .cosmetic
            .iter()
            .filter(|(set, _)| *set == tag)
            .flat_map(|(_, pairs)| pairs.iter())
            .map(|(letter, copy)| (letter.as_str(), copy.as_str()))
            .collect();
        blocks.push(single_feature(&tag, &pairs));
    }
    let isolated: Vec<(&str, &str)> = code
        .letters
        .iter()
        .filter(|(glyph, letter)| glyph != letter)
        .map(|(glyph, letter)| (glyph.as_str(), letter.as_str()))
        .collect();
    for tag in sorted(&code.isolated_sets) {
        blocks.push(single_feature(&tag, &isolated));
    }
    let stylistic = blocks.into_iter().flatten().collect::<Vec<_>>().join("\n");
    let followers: Vec<String> = code
        .letters
        .iter()
        .filter(|(_, letter)| code.shorts.contains(letter))
        .map(|(glyph, _)| glyph.clone())
        .collect();
    let namer_dot = (!followers.is_empty()).then(|| {
        let lookup = namer_dot_lookup(NAMER_DOT.0, NAMER_DOT.1, &followers, midword, "");
        format!(
            "{}\nfeature calt {{\n    lookup {};\n}} calt;",
            lookup.lines.join("\n"),
            lookup.name
        )
    });
    [Some(stylistic), namer_dot]
        .into_iter()
        .flatten()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join("\n\n")
}

/// Whether a code point is an ASCII or Latin letter or digit (`font_assembly._is_orthodox_letter_or_digit`).
fn orthodox_letter_or_digit(codepoint: u32) -> bool {
    let latin = matches!(codepoint, 0x30..=0x39 | 0x41..=0x5A | 0x61..=0x7A | 0xC0..=0x24F);
    latin && char::from_u32(codepoint).is_some_and(char::is_alphanumeric)
}

/// The glyphs after which a `·` is a mid-word middot and keeps its height (`compile_font.FontSources.midword_glyphs`): each glyph name the proportional fonts take from the glyph files whose code point is an ASCII or Latin letter or digit, sorted.
pub fn midword_glyphs(sources: &FontSources, names: &GlyphNames) -> Vec<String> {
    let mut found: Vec<String> = crate::assembly::compiled_names(&sources.glyphs)
        .into_iter()
        .map(|(_, name)| name)
        .filter(|name| resolve_codepoint(name, names).is_some_and(orthodox_letter_or_digit))
        .collect();
    found.sort_unstable();
    found.dedup();
    found
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pairs(items: &[(&str, &str)]) -> Vec<(String, String)> {
        items
            .iter()
            .map(|(a, b)| ((*a).to_owned(), (*b).to_owned()))
            .collect()
    }

    /// The code `build_family.junior_fea` writes for the same family (`engine/test_build_family.py`'s shape): the cosmetic set, the isolated overlay over every glyph that is not a bare letter, and the namer dot over the `shorts` runes' glyphs.
    #[test]
    fn the_feature_code_is_the_python_writer_s() {
        let code = JuniorCode {
            letters: pairs(&[
                ("qsTea", "qsTea"),
                ("qsTea.ss06", "qsTea"),
                ("qsIt", "qsIt"),
                ("qsIt.half", "qsIt"),
                ("qsPea", "qsPea"),
            ]),
            cosmetic: vec![("ss06".to_owned(), pairs(&[("qsTea", "qsTea.ss06")]))],
            cosmetic_sets: vec!["ss06".to_owned(), "ss09".to_owned()],
            isolated_sets: vec!["ss10".to_owned()],
            shorts: vec!["qsIt".to_owned()],
        };
        assert_eq!(
            feature_code(&code, &["a".to_owned(), "zero".to_owned()]),
            "feature ss06 {\n    sub qsTea by qsTea.ss06;\n} ss06;\nfeature ss10 {\n    sub qsIt.half by qsIt;\n    sub qsTea.ss06 by qsTea;\n} ss10;\n\n@namer_short_followers = [qsIt qsIt.half];\n@namer_midword = [a zero];\nlookup namer_dot_word_start {\n    ignore sub periodcentered' uni200C;\n    sub uni200C periodcentered' @namer_short_followers by periodcentered.lowered;\n    ignore sub @namer_midword periodcentered' @namer_short_followers;\n    sub periodcentered' @namer_short_followers by periodcentered.lowered;\n} namer_dot_word_start;\nfeature calt {\n    lookup namer_dot_word_start;\n} calt;"
        );
        let bare = JuniorCode {
            letters: pairs(&[("qsPea", "qsPea")]),
            ..JuniorCode::default()
        };
        assert_eq!(feature_code(&bare, &[]), "");
        let dot_alone = JuniorCode {
            shorts: vec!["qsPea".to_owned()],
            ..bare
        };
        assert_eq!(
            feature_code(&dot_alone, &[]),
            "@namer_short_followers = [qsPea];\nlookup namer_dot_word_start {\n    ignore sub periodcentered' uni200C;\n    sub periodcentered' @namer_short_followers by periodcentered.lowered;\n} namer_dot_word_start;\nfeature calt {\n    lookup namer_dot_word_start;\n} calt;"
        );
    }

    #[test]
    fn a_mid_word_glyph_is_an_ascii_or_latin_letter_or_digit() {
        assert!(orthodox_letter_or_digit(u32::from('7')));
        assert!(orthodox_letter_or_digit(u32::from('Z')));
        assert!(orthodox_letter_or_digit(u32::from('é')));
        assert!(orthodox_letter_or_digit(0x24F));
        assert!(!orthodox_letter_or_digit(u32::from('×')));
        assert!(!orthodox_letter_or_digit(u32::from('÷')));
        assert!(!orthodox_letter_or_digit(0x250));
        assert!(!orthodox_letter_or_digit(u32::from('·')));
        assert!(!orthodox_letter_or_digit(0xE650));
    }
}
