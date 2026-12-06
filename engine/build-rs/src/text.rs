//! A text from the command line to the token stream settlement reads: an explain sequence ([`parse_sequence`]) or a probe window ([`parse_window`]) read into code points, the code points read into raw tokens ([`Tokenizer`]), and the raw tokens formed into ligatures against the late-formation guard ([`Formation`]).
//!
//! The tokenizer reads a registered boundary token's code point as that boundary, and otherwise a registered family's code point as that family's letter; the Python side's `settle.tokens_from_codepoints` reads code points the same way. The first code point no text can hold refuses the text with one of three messages, where `<hex>` is the code point as [`HexInt::hex4`] writes it:
//!
//! - `U+<hex> is not in the registry`, for a code point no family and no boundary token registers, a negative or oversized integer among them;
//! - `U+<hex> (<family>) is registered but not modeled in this spec`, for a registered family the spec models no rune for;
//! - `U+<hex> (<name>) is a boundary token no text can hold, since it names no boundary kind`, for a registry boundary token whose name is not `space`, `zwnj` or `namer-dot`.
//!
//! Formation is greedy, left to right: at each letter, the modeled ligature runes whose sequence starts with it are tried longest first, ties in the spec's rune order, and the first whose components follow and whose formation the guard does not block replaces them; any other token stays. The guard is asked about the ligature and the two raw tokens after its sequence, the run edge past the end, and blocks nothing when the first of them is not a letter. Its verdicts are [`ams_kernel::guard::GuardState`]'s, quantified over every subset of the capability features as the font's formation lookup ships them, and each is computed the first time formation asks for it. A guard that cannot answer is an error with the engine's message.

use std::collections::HashMap;

use ams_kernel::guard::GuardState;
use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use ams_kernel::types::{EDGE, RightToken, TokenKind};

use crate::literals::{HexInt, repr, strip};

/// The code points of an explain sequence. Positions are separated by colons; each is stripped of the whitespace [`strip`] removes, and an empty one is skipped. Each other position is a registered family's name with a code point (`qsMay`), a registry boundary token's name (`space`, `zwnj`, `namer-dot`), or a hexadecimal integer ([`HexInt::parse`]) after at most one leading `U+`, `u+`, `0x` or `0X`, removed in that order of preference. A family name wins over a boundary name, and either over a hexadecimal reading. A position that is none of the three is the error `cannot parse sequence position <position>: not a qs-name, boundary token, or hex codepoint`, the stripped position quoted by [`repr`].
pub fn parse_sequence(index: &SpecIndex, text: &str) -> Result<Vec<HexInt>, String> {
    let registry = index.registry();
    let mut by_name: HashMap<&str, i64> = HashMap::new();
    for (name, family) in &registry.families {
        if let Some(codepoint) = family.codepoint {
            by_name.insert(index.resolve(*name), codepoint);
        }
    }
    let mut boundary_by_name: HashMap<&str, i64> = HashMap::new();
    for (name, token) in &registry.boundary_tokens {
        boundary_by_name.insert(index.resolve(*name), token.codepoint);
    }
    let mut codepoints = Vec::new();
    for part in text.split(':') {
        let part = strip(part);
        if part.is_empty() {
            continue;
        }
        if let Some(codepoint) = by_name.get(part).or_else(|| boundary_by_name.get(part)) {
            codepoints.push(HexInt::of(*codepoint));
            continue;
        }
        let cleaned = ["U+", "u+", "0x", "0X"]
            .iter()
            .find_map(|prefix| part.strip_prefix(prefix))
            .unwrap_or(part);
        codepoints.push(HexInt::parse(cleaned).ok_or_else(|| {
            format!(
                "cannot parse sequence position {}: not a qs-name, boundary token, or hex codepoint",
                repr(part)
            )
        })?);
    }
    Ok(codepoints)
}

/// The code points of a probe window, given its argument already uppercased: colon-separated hexadecimal integers ([`HexInt::parse`]), none of them empty, with no prefix removed beyond the `0X` the integer grammar takes. `None` for any other text.
pub fn parse_window(entry: &str) -> Option<Vec<HexInt>> {
    let fields: Vec<&str> = entry.split(':').collect();
    if fields.iter().any(|field| field.is_empty()) {
        return None;
    }
    fields.into_iter().map(HexInt::parse).collect()
}

/// What a registered code point reads as.
#[derive(Clone, Copy)]
enum Registered {
    /// A boundary token, or the name of a registry boundary token that names no boundary kind a text can hold.
    Boundary(Result<RightToken, Sym>),
    /// A family, modeled or not.
    Family(Sym),
}

/// The registry's code points, each read as the module documentation gives.
pub struct Tokenizer<'i> {
    index: &'i SpecIndex,
    registered: HashMap<i64, Registered>,
}

impl<'i> Tokenizer<'i> {
    /// The tokenizer for one spec. Where two entries share a code point, a boundary token wins over a family, and the later entry of one kind over the earlier.
    pub fn new(index: &'i SpecIndex) -> Self {
        let registry = index.registry();
        let mut registered: HashMap<i64, Registered> = HashMap::new();
        for (name, family) in &registry.families {
            if let Some(codepoint) = family.codepoint {
                registered.insert(codepoint, Registered::Family(*name));
            }
        }
        for (name, token) in &registry.boundary_tokens {
            let read = TokenKind::from_text(index.resolve(*name))
                .filter(|kind| kind.is_boundary() && *kind != TokenKind::Edge)
                .and_then(RightToken::of_kind)
                .ok_or(*name);
            registered.insert(token.codepoint, Registered::Boundary(read));
        }
        Self { index, registered }
    }

    /// The raw tokens of a text's code points, or the error for the first code point no text can hold: one the registry does not register, one of a registered family the spec does not model, and one of a registry boundary token that names no boundary kind.
    pub fn tokens(&self, codepoints: &[HexInt]) -> Result<Vec<RightToken>, String> {
        let mut tokens = Vec::with_capacity(codepoints.len());
        for codepoint in codepoints {
            let found = codepoint
                .value()
                .and_then(|value| self.registered.get(&value));
            match found {
                Some(Registered::Boundary(Ok(token))) => tokens.push(*token),
                Some(Registered::Boundary(Err(name))) => {
                    return Err(format!(
                        "U+{} ({}) is a boundary token no text can hold, since it names no boundary kind",
                        codepoint.hex4(),
                        self.index.resolve(*name)
                    ));
                }
                Some(Registered::Family(family)) => match self.index.letter(*family) {
                    Some(letter) if self.index.is_modeled(*family) => tokens.push(letter),
                    _ => {
                        return Err(format!(
                            "U+{} ({}) is registered but not modeled in this spec",
                            codepoint.hex4(),
                            self.index.resolve(*family)
                        ));
                    }
                },
                None => {
                    return Err(format!("U+{} is not in the registry", codepoint.hex4()));
                }
            }
        }
        Ok(tokens)
    }
}

/// Ligature formation over one spec: the modeled ligature sequences in the order formation tries them, longest first with ties in the spec's rune order, grouped by first component, and the guard that blocks a match.
pub struct Formation<'i> {
    by_lead: HashMap<Sym, Vec<(Vec<Sym>, Sym)>>,
    guard: GuardState<'i>,
}

impl<'i> Formation<'i> {
    pub fn new(index: &'i SpecIndex) -> Self {
        let mut sequences: Vec<(Vec<Sym>, Sym)> = index
            .runes()
            .iter()
            .filter_map(|(name, rune)| {
                rune.sequence
                    .as_ref()
                    .filter(|sequence| !sequence.is_empty())
                    .map(|sequence| (sequence.clone(), *name))
            })
            .collect();
        sequences.sort_by_key(|(sequence, _)| std::cmp::Reverse(sequence.len()));
        let mut by_lead: HashMap<Sym, Vec<(Vec<Sym>, Sym)>> = HashMap::new();
        for (sequence, name) in sequences {
            by_lead
                .entry(sequence[0])
                .or_default()
                .push((sequence, name));
        }
        Self {
            by_lead,
            guard: GuardState::new(index),
        }
    }

    /// The token stream the font's formation lookup makes of `tokens`: at each letter, the first of its ligatures whose components follow it and whose guard does not block over the two raw tokens after them, the run edge past the end, replaces the components; any other token stays. A guard that cannot answer is an error with the engine's message.
    pub fn form(&mut self, tokens: &[RightToken]) -> Result<Vec<RightToken>, String> {
        let index = self.guard.index();
        let mut formed = Vec::with_capacity(tokens.len());
        let mut at = 0;
        while at < tokens.len() {
            let mut matched: Option<(Sym, usize)> = None;
            if let Some(lead) = tokens[at].rune()
                && let Some(candidates) = self.by_lead.get(&lead)
            {
                for (sequence, name) in candidates {
                    let end = at + sequence.len();
                    if end > tokens.len()
                        || !sequence
                            .iter()
                            .zip(&tokens[at..end])
                            .all(|(part, token)| token.rune() == Some(*part))
                    {
                        continue;
                    }
                    let right1 = tokens.get(end).copied().unwrap_or(EDGE);
                    let right2 = tokens.get(end + 1).copied().unwrap_or(EDGE);
                    if self
                        .guard
                        .formation_blocked(*name, right1, right2)
                        .map_err(|error| error.to_string())?
                    {
                        continue;
                    }
                    matched = Some((*name, sequence.len()));
                    break;
                }
            }
            match matched {
                Some((name, width)) => {
                    formed.push(
                        index
                            .letter(name)
                            .expect("a ligature rune is a modeled rune"),
                    );
                    at += width;
                }
                None => {
                    formed.push(tokens[at]);
                    at += 1;
                }
            }
        }
        Ok(formed)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use ams_kernel::index::fixtures;
    use ams_kernel::types::{NAMER_DOT, SPACE, ZWNJ};

    fn hex(values: &[i64]) -> Vec<HexInt> {
        values.iter().copied().map(HexInt::of).collect()
    }

    /// A sequence mixes names, boundary names and hexadecimal in any of its prefixes, skips empty positions, and names a position that is none of the three, quoted by `repr`.
    #[test]
    fn a_sequence_reads_names_boundaries_and_hexadecimal() {
        let index = fixtures::mini();
        assert_eq!(
            parse_sequence(&index, "qsMay:zwnj: :E670:U+e650:u+E652:0x0x1:").expect("a sequence"),
            hex(&[0xE665, 0x200C, 0xE670, 0xE650, 0xE652, 0x1])
        );
        assert_eq!(parse_sequence(&index, "").expect("empty"), hex(&[]));
        assert_eq!(
            parse_sequence(&index, "qsMay:it's").expect_err("not a position"),
            "cannot parse sequence position \"it's\": not a qs-name, boundary token, or hex codepoint"
        );
        assert_eq!(
            parse_sequence(&index, " U+zz ").expect_err("not a position"),
            "cannot parse sequence position 'U+zz': not a qs-name, boundary token, or hex codepoint"
        );
    }

    /// A window is colon-separated hexadecimal with no empty field.
    #[test]
    fn a_window_is_hexadecimal_fields() {
        assert_eq!(
            parse_window("E665:0XE670:-1"),
            Some(hex(&[0xE665, 0xE670, -1]))
        );
        for entry in ["", "E665:", ":E665", "E665::E670", "E665:ZZ", "QSMAY"] {
            assert_eq!(parse_window(entry), None, "{entry}");
        }
    }

    /// Letters and boundaries read as their tokens; a code point the registry does not hold, a registered family the spec does not model, and a negative or oversized integer refuse the text with the first such code point's message.
    #[test]
    fn a_text_reads_as_its_tokens_or_names_what_it_cannot_hold() {
        let index = fixtures::index_of(&fixtures::ambiguous_dump(false));
        let tokenizer = Tokenizer::new(&index);
        let letter = |name| fixtures::letter(&index, name);
        assert_eq!(
            tokenizer
                .tokens(&hex(&[0xE670, 0x20, 0xE665, 0x200C]))
                .expect("a text"),
            [letter("qsIt"), SPACE, letter("qsMay"), ZWNJ]
        );
        assert_eq!(
            tokenizer.tokens(&hex(&[0xE670, 0x41, 0xE650])),
            Err("U+0041 is not in the registry".to_owned())
        );
        assert_eq!(
            tokenizer.tokens(&hex(&[0xE650, 0x41])),
            Err("U+E650 (qsPea) is registered but not modeled in this spec".to_owned())
        );
        assert_eq!(
            tokenizer.tokens(&hex(&[-1])),
            Err("U+-001 is not in the registry".to_owned())
        );
        let huge = HexInt::parse("FFFFFFFFFFFFFFFFFFFF").expect("an integer");
        assert_eq!(
            tokenizer.tokens(&[huge]),
            Err("U+FFFFFFFFFFFFFFFFFFFF is not in the registry".to_owned())
        );
        let kern = fixtures::index_of(&fixtures::kern_dump(true));
        assert_eq!(
            Tokenizer::new(&kern).tokens(&hex(&[0xB7])),
            Ok(vec![NAMER_DOT])
        );
    }

    /// A ligature forms over its components where the guard does not block it, and the guard is asked only where a letter follows the components; a guard that cannot answer is an error.
    #[test]
    fn formation_replaces_the_components_the_guard_lets_form() {
        let index = fixtures::index_of(&fixtures::ambiguous_dump(true));
        let tokenizer = Tokenizer::new(&index);
        let mut formation = Formation::new(&index);
        let letter = |name| fixtures::letter(&index, name);
        let raw = tokenizer
            .tokens(&hex(&[0xE670, 0xE665, 0xE670, 0x20]))
            .expect("a text");
        assert_eq!(
            formation.form(&raw).expect("formation"),
            [letter("qsIt"), letter("qsMay_qsIt"), SPACE]
        );
        let raw = tokenizer
            .tokens(&hex(&[0xE665, 0xE670, 0xE665]))
            .expect("a text");
        assert!(formation.form(&raw).is_err());
    }
}
