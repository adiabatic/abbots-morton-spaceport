//! How a certificate's tokens and a window diff's witness labels spell out as text over the spec ([`Spelling`]): a boundary label is its boundary token's code point, labeled as `table.BOUNDARY_LEFT_LABELS` labels the registry's boundary tokens, and any other token names a rune, whose sequence's members, or the rune itself, give their code points. The table diff's module doc specifies the spelling of a certificate ([`crate::table_diff`]). The table diff, the snapshot's take ([`crate::snapshot`]), the accept's sweep ([`crate::accept_sweep`]) and the targeted sweep ([`crate::sweep_targeted`]) spell with it.

use ams_kernel::certificate::GUARD_MARKER;
use ams_kernel::hash::HashMap;

/// `table.BOUNDARY_LEFT_LABELS`: the label a certificate spells each registry boundary token with.
const BOUNDARY_LABELS: [(&str, &str); 4] = [
    ("edge", "#EDGE"),
    ("space", "space"),
    ("zwnj", "uni200C"),
    ("namer-dot", "periodcentered"),
];

/// The largest Unicode scalar range a certificate's code point may take.
pub(crate) const MAX_CODE_POINT: u32 = 0x10_FFFF;

/// What spelling a certificate reads of the spec: each boundary label's code point, or why the registry's boundary tokens give none, and each rune's code point and sequence.
pub(crate) struct Spelling {
    boundary: Result<HashMap<String, i64>, String>,
    runes: HashMap<String, (Option<i64>, Vec<String>)>,
}

impl Spelling {
    pub(crate) fn of(spec: &ams_kernel::model::Spec) -> Self {
        let resolve = |symbol| spec.symbols.resolve(symbol).to_owned();
        let mut boundary: HashMap<String, i64> = HashMap::default();
        let mut unlabeled = None;
        for (name, token) in &spec.root.registry.boundary_tokens {
            let name = resolve(*name);
            match BOUNDARY_LABELS.iter().find(|(kind, _)| *kind == name) {
                Some((_, label)) => {
                    boundary.insert((*label).to_owned(), token.codepoint);
                }
                None => {
                    unlabeled = Some(format!("the boundary token {name} has no label"));
                }
            }
        }
        let runes = spec
            .root
            .runes
            .iter()
            .map(|(name, rune)| {
                let sequence = rune
                    .sequence
                    .as_ref()
                    .map(|parts| parts.iter().map(|part| resolve(*part)).collect())
                    .unwrap_or_default();
                (resolve(*name), (rune.codepoint, sequence))
            })
            .collect();
        Self {
            boundary: unlabeled.map_or(Ok(boundary), Err),
            runes,
        }
    }

    /// The code points a certificate's tokens spell, as the module docstring says.
    pub(crate) fn spell(&self, tokens: &[String]) -> Result<Vec<u32>, String> {
        let boundary = self.boundary.as_ref().map_err(Clone::clone)?;
        let point = |value: i64| {
            u32::try_from(value)
                .ok()
                .filter(|value| *value <= MAX_CODE_POINT)
                .ok_or_else(|| format!("{value} is not a code point"))
        };
        let mut values = Vec::with_capacity(tokens.len());
        for token in tokens {
            if let Some(value) = boundary.get(token) {
                values.push(point(*value)?);
                continue;
            }
            let Some((_, sequence)) = self.runes.get(token) else {
                return Err(format!("{token:?} names no rune"));
            };
            let own = [token.clone()];
            let parts: &[String] = if sequence.is_empty() { &own } else { sequence };
            for part in parts {
                let Some((codepoint, _)) = self.runes.get(part) else {
                    return Err(format!("{token} names {part:?}, which names no rune"));
                };
                let Some(codepoint) = codepoint else {
                    return Err(format!(
                        "ligature rune {token} names {part}, which carries no code point"
                    ));
                };
                values.push(point(*codepoint)?);
            }
        }
        Ok(values)
    }

    /// The text a window diff's witness spells ([`crate::window_diff`]): a boundary label its boundary token's code point, any other label its base rune's letters, a ligature's components, or none for a label that spells nothing.
    pub(crate) fn witness(&self, labels: &[String]) -> Result<Option<Vec<u32>>, String> {
        let boundary = self.boundary.as_ref().map_err(Clone::clone)?;
        let mut values = Vec::new();
        for label in labels {
            if let Some(value) = boundary.get(label) {
                values.push(*value);
                continue;
            }
            let base = label.split('.').next().unwrap_or(label);
            let Some((_, sequence)) = self.runes.get(base) else {
                return Ok(None);
            };
            let own = [base.to_owned()];
            let parts: &[String] = if sequence.is_empty() { &own } else { sequence };
            for part in parts {
                let Some((Some(codepoint), _)) = self.runes.get(part) else {
                    return Ok(None);
                };
                values.push(*codepoint);
            }
        }
        values
            .into_iter()
            .map(|value| {
                u32::try_from(value)
                    .ok()
                    .filter(|value| char::from_u32(*value).is_some())
                    .ok_or_else(|| format!("{value} is not a character's code point"))
            })
            .collect::<Result<Vec<u32>, String>>()
            .map(Some)
    }

    /// A certificate's text: none for a token list left empty once a guard's marker and configuration are dropped.
    pub(crate) fn certificate(&self, tokens: &[String]) -> Result<Option<Vec<u32>>, String> {
        let tokens = if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
            tokens.get(2..).unwrap_or(&[])
        } else {
            tokens
        };
        if tokens.is_empty() {
            Ok(None)
        } else {
            self.spell(tokens).map(Some)
        }
    }
}
