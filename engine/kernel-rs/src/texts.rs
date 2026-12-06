//! A text's code points read as the raw tokens a settled-window walk ([`crate::walk`]) forms and settles: [`Tokenizer`] reads a registered family's code point as its letter and a registered boundary token's as its boundary, as `settle.tokens_from_codepoints` reads them. The kern inventory's witness search reads every candidate text through it ([`crate::kern_ladder::WalkSettle`]) and refuses a text holding a code point that is neither a registered boundary token's nor a registered family's that the spec models.

use crate::hash::HashMap;
use crate::index::SpecIndex;
use crate::types::{RightToken, TokenKind};

/// The code points a text can hold, read as `settle.tokens_from_codepoints` reads them: a registered boundary token's code point is that boundary, and otherwise a registered family's code point is that family's letter, where the spec models the family. Where two entries share a code point, the boundary wins over the family and the later entry of either kind over the earlier, as in Python's two lookups.
pub struct Tokenizer {
    /// Each registered code point's token, or `None` for a registered family the spec does not model.
    tokens: HashMap<u32, Option<RightToken>>,
}

impl Tokenizer {
    /// The tokenizer for one spec. A registry boundary token that names no boundary kind other than the run edge is an error, because no text can hold it as a boundary.
    pub fn new(index: &SpecIndex) -> Result<Self, String> {
        let mut tokens: HashMap<u32, Option<RightToken>> = HashMap::default();
        for (family, info) in &index.registry().families {
            if let Some(codepoint) = info
                .codepoint
                .and_then(|codepoint| u32::try_from(codepoint).ok())
            {
                let letter = index
                    .is_modeled(*family)
                    .then(|| index.letter(*family))
                    .flatten();
                tokens.insert(codepoint, letter);
            }
        }
        for (name, token) in &index.registry().boundary_tokens {
            let kind = TokenKind::from_text(index.resolve(*name))
                .filter(|kind| kind.is_boundary() && *kind != TokenKind::Edge)
                .ok_or_else(|| {
                    format!(
                        "{} is a boundary token no text can hold, since it names no boundary kind",
                        index.resolve(*name)
                    )
                })?;
            if let Ok(codepoint) = u32::try_from(token.codepoint) {
                tokens.insert(codepoint, RightToken::of_kind(kind));
            }
        }
        Ok(Self { tokens })
    }

    /// Reads one text's code points into its raw tokens, returning false, with `raw` in no particular state, when a code point is not one a text can hold.
    pub fn read(&self, codepoints: &[u32], raw: &mut Vec<RightToken>) -> bool {
        raw.clear();
        for codepoint in codepoints {
            match self.tokens.get(codepoint) {
                Some(Some(token)) => raw.push(*token),
                _ => return false,
            }
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures;
    use crate::replay::alphabet;
    use crate::types::{NAMER_DOT, SPACE, ZWNJ};

    /// Over the mini fixture, a text reads as its letters and boundaries in order: each family's code point as its letter, and the space's and the ZWNJ's as those boundaries, which with the four letters are every symbol of the walk's alphabet. Over the kern fixture, which registers the namer dot, its code point reads as the namer dot. An empty text reads as no token.
    #[test]
    fn a_text_reads_as_its_letters_and_boundaries() {
        let index = fixtures::mini();
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        let letter = |name| fixtures::letter(&index, name);
        let tokens = [
            letter("qsPea"),
            SPACE,
            letter("qsTea"),
            ZWNJ,
            letter("qsMay"),
            letter("qsIt"),
        ];
        let mut raw = Vec::new();
        assert!(tokenizer.read(&[0xE650, 0x20, 0xE652, 0x200C, 0xE665, 0xE670], &mut raw));
        assert_eq!(raw, tokens);
        let symbols = alphabet(&index).expect("the fixture has an alphabet");
        assert_eq!(symbols.len(), tokens.len());
        assert!(symbols.iter().all(|symbol| tokens.contains(symbol)));
        assert!(tokenizer.read(&[], &mut raw));
        assert!(raw.is_empty());

        let kern = fixtures::index_of(&fixtures::kern_dump(true));
        let tokenizer = Tokenizer::new(&kern).expect("the fixture's boundaries are boundaries");
        assert!(tokenizer.read(&[0xB7, 0xE670], &mut raw));
        assert_eq!(raw, [NAMER_DOT, fixtures::letter(&kern, "qsIt")]);
    }

    /// A code point no registered family or boundary token has, and the code point of a registered family the spec does not model, are code points no text can hold: a text that holds one does not read, wherever it stands, and the modeled family's and the space's code points around them read.
    #[test]
    fn a_code_point_no_text_can_hold_does_not_read() {
        let registry = fixtures::registry(&[
            (
                "heights",
                &fixtures::map(&[("baseline", "0"), ("x-height", "5")]),
            ),
            (
                "boundary_tokens",
                &fixtures::map(&[("space", r#"{"codepoint":32,"splits_runs":true}"#)]),
            ),
            (
                "families",
                &fixtures::map(&[
                    ("qsPea", r#"{"codepoint":58960,"sequence":null}"#),
                    ("qsZoo", r#"{"codepoint":58961,"sequence":null}"#),
                ]),
            ),
        ]);
        let runes = fixtures::map(&[(
            "qsPea",
            &fixtures::rune(
                "qsPea",
                &[(
                    "stances",
                    &fixtures::map(&[("half", &fixtures::stance("half", &[]))]),
                )],
            ),
        )]);
        let index = fixtures::index_of(&fixtures::dump(&runes, &registry));
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        let pea = fixtures::letter(&index, "qsPea");
        let mut raw = Vec::new();
        assert!(tokenizer.read(&[0xE650, 0x20, 0xE650], &mut raw));
        assert_eq!(raw, [pea, SPACE, pea]);
        for text in [
            &[0xE650, 0x41, 0xE650][..],
            &[0xE651],
            &[0xE650, 0x20, 0xE651],
            &[0x1F600],
        ] {
            assert!(!tokenizer.read(text, &mut raw), "{text:X?}");
        }
    }
}
