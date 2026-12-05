//! The witness check behind the `witness-rules` subcommand: every rule of a configuration's table fires on its certificate.
//!
//! The table build writes one certificate a rule ([`crate::certificate`]): a token stream built from the shortest row chain of a row the rule first-matches. This check settles each certificate's text from the run edge through the settled-window walk ([`crate::walk`]) and first-matches the configuration's rules at each letter ([`crate::fold::first_match`]), as the emitted lookup does, and a rule is witnessed when it is the first match at some position. Together with the fold's partition check (`fold::assert_outcome_partition`), which fails a table holding a rule no replayed row first-matches, it fails the build on a rule that can never fire.
//!
//! Settling also checks the fixpoint's slot restrictions. A certificate's prefix is the chain of rows whose outcomes produce the rule's left state, and the fixpoint restricted only those rows' slots. Settling the text from the run edge derives that left again, so a wrong slot restriction settles the certificate to a different left, a different rule matches, and the rule is reported.
//!
//! A certificate's tokens are rune names and the three boundary labels ([`crate::fixpoint::right_token_label`]). A ligature rune stands for its components, which the walk's formation forms back into it. A guard rule's certificate is `[GUARD_MARKER, source, tokens…]` ([`crate::certificate::guard_certificate`]): the rule exists only because `source`, another configuration, keeps a window live, so its tokens are settled under `source`'s features, each window is spelled in this configuration's labels ([`Spellings::translate`]), and this configuration's rules must fire the rule at some position.
//!
//! The check is O(rules) walks of a few tokens each, through one walk a configuration and one more for each configuration its guard certificates name, each keeping every window it settles.

use std::path::Path;

use crate::certificate::GUARD_MARKER;
use crate::crossconfig::Spellings;
use crate::engine::EngineModes;
use crate::fold::{Rule, first_match, rule_repr, rules_by_input};
use crate::hash::HashMap;
use crate::index::SpecIndex;
use crate::model::Sym;
use crate::replay::codepoint_of;
use crate::types::{NAMER_DOT, RightToken, SPACE, ZWNJ};
use crate::walk::{Walk, spell_text};

/// What one configuration's check found: how many rules its table holds, how many fired on their certificates, how many of those are guard rules, and one line for each rule that did not, or for a table whose certificates are not one a rule.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub rules: usize,
    pub witnessed: usize,
    pub guards: usize,
    pub failures: Vec<String>,
}

/// Reads one configuration's certificates: a line a rule, in rule order, its tokens separated by tabs. An empty line is a certificate of no token.
pub fn read_certificates(text: &str) -> Vec<Vec<String>> {
    text.lines()
        .map(|line| {
            if line.is_empty() {
                Vec::new()
            } else {
                line.split('\t').map(str::to_owned).collect()
            }
        })
        .collect()
}

/// Reads the certificates at `path` ([`read_certificates`]).
pub fn read_certificates_at(path: &Path) -> Result<Vec<Vec<String>>, String> {
    std::fs::read_to_string(path)
        .map(|text| read_certificates(&text))
        .map_err(|error| format!("{}: {error}", path.display()))
}

/// A certificate's tokens as the raw tokens of its text: a boundary label as its boundary, a letter as itself, and a ligature rune as its components, one level deep. A token that names neither a rune nor a boundary, or a letter no text can spell because it carries no code point, is an error.
fn raw_tokens(index: &SpecIndex, tokens: &[String]) -> Result<Vec<RightToken>, String> {
    let mut raw: Vec<RightToken> = Vec::with_capacity(tokens.len());
    for token in tokens {
        let boundary = match token.as_str() {
            "space" => Some(SPACE),
            "uni200C" => Some(ZWNJ),
            "periodcentered" => Some(NAMER_DOT),
            _ => None,
        };
        if let Some(boundary) = boundary {
            raw.push(boundary);
            continue;
        }
        let Some((name, rune)) = index
            .sym_of(token)
            .and_then(|name| index.rune(name).map(|rune| (name, rune)))
        else {
            return Err(format!("{token:?} names no rune"));
        };
        let own = [name];
        let parts: &[Sym] = rune.sequence.as_deref().unwrap_or(&own);
        for part in parts {
            let letter = index
                .letter(*part)
                .filter(|_| codepoint_of(index, *part).is_some());
            let Some(letter) = letter else {
                return Err(format!(
                    "{token} names {}, which carries no code point",
                    index.resolve(*part)
                ));
            };
            raw.push(letter);
        }
    }
    Ok(raw)
}

/// Checks that every rule of `rules`, the table of the configuration at place `receiver` of `configs`, fires on its certificate (the module docs). `configs` are the configurations a guard certificate may name, each a token and its features, and `spellings` is theirs, in the same order. When the certificates are not one a rule, the report holds that one failure and no rule is witnessed.
pub fn check(
    index: &SpecIndex,
    configs: &[(&str, &[Sym])],
    spellings: &Spellings,
    receiver: usize,
    modes: EngineModes,
    rules: &[Rule],
    certificates: &[Vec<String>],
) -> Report {
    let config = configs[receiver].0;
    let mut report = Report {
        rules: rules.len(),
        ..Report::default()
    };
    if certificates.len() != rules.len() {
        report.failures.push(format!(
            "{config}: the table carries {} certificate(s) for {} rule(s), so nothing vouches for its rules — a build-tables run that folded the rules writes one certificate per rule beside them",
            certificates.len(),
            rules.len()
        ));
        return report;
    }
    let by_input = rules_by_input(rules);
    let mut walks: HashMap<usize, Walk<'_>> = HashMap::default();
    let mut formed: Vec<RightToken> = Vec::new();
    for (position, (rule, certificate)) in rules.iter().zip(certificates).enumerate() {
        let named = format!("{config} rule {position} ({})", rule_repr(rule));
        let (source, tokens, guard) = match certificate.split_first() {
            Some((marker, rest)) if marker == GUARD_MARKER => {
                let source = rest
                    .first()
                    .and_then(|token| configs.iter().position(|(other, _)| other == token));
                let Some(source) = source else {
                    report.failures.push(format!(
                        "{named}: its guard certificate {certificate:?} names no configuration this check was given"
                    ));
                    continue;
                };
                (source, &rest[1..], true)
            }
            _ => (receiver, certificate.as_slice(), false),
        };
        let raw = match raw_tokens(index, tokens) {
            Ok(raw) => raw,
            Err(error) => {
                report.failures.push(format!(
                    "{named}: its certificate {tokens:?} does not render as text ({error})"
                ));
                continue;
            }
        };
        let walk = walks
            .entry(source)
            .or_insert_with(|| Walk::new(index, configs[source].1.to_vec(), modes));
        if let Err(error) = walk.walk_text(&raw, &mut formed) {
            report.failures.push(format!(
                "{named}: the engine refused its certificate {:?} ({error})",
                spell_text(index, &raw)
            ));
            continue;
        }
        let fired: Vec<Option<usize>> = walk
            .rule_windows(&formed)
            .into_iter()
            .map(|window| {
                let spelled: [String; 6] = window.map(|label| {
                    let text = walk.labels.text(label);
                    if source == receiver {
                        text.to_owned()
                    } else {
                        spellings.translate(source, receiver, text)
                    }
                });
                first_match(&by_input, spelled.each_ref().map(String::as_str))
            })
            .collect();
        if fired.contains(&Some(position)) {
            report.witnessed += 1;
            report.guards += usize::from(guard);
        } else {
            let under = if source == receiver {
                String::new()
            } else {
                format!(" settled under {}", configs[source].0)
            };
            let listed: Vec<String> = fired
                .iter()
                .map(|rule| rule.map_or_else(|| "none".to_owned(), |rule| rule.to_string()))
                .collect();
            report.failures.push(format!(
                "{named}: its certificate {:?}{under} fires rules [{}] and never this one",
                spell_text(index, &raw),
                listed.join(", ")
            ));
        }
    }
    report
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixpoint::{EnumerationModes, enumerate_transitions};
    use crate::fold::fold_product;
    use crate::index::fixtures;

    /// The fixture's `default` table as the build folds it: its rules and their certificates.
    fn folded(index: &SpecIndex) -> (Vec<Rule>, Vec<Vec<String>>) {
        let product = enumerate_transitions(index, &[], EnumerationModes::default())
            .expect("the fixture's fixpoint closes");
        let decision = fold_product(index, product).expect("and folds").decision;
        (decision.rules, decision.certificates)
    }

    fn checked(index: &SpecIndex, rules: &[Rule], certificates: &[Vec<String>]) -> Report {
        let configs: [(&str, &[Sym]); 1] = [("default", &[])];
        let spellings = Spellings::new(index, configs);
        check(
            index,
            &configs,
            &spellings,
            0,
            EngineModes::default(),
            rules,
            certificates,
        )
    }

    #[test]
    fn every_rule_of_the_fixture_fires_on_its_certificate() {
        let index = fixtures::mini();
        let (rules, certificates) = folded(&index);
        assert!(!rules.is_empty());
        let report = checked(&index, &rules, &certificates);
        assert_eq!(report.failures, Vec::<String>::new());
        assert_eq!(
            (report.rules, report.witnessed, report.guards),
            (rules.len(), rules.len(), 0)
        );
    }

    #[test]
    fn a_certificate_naming_the_wrong_text_is_reported_against_its_rule() {
        let index = fixtures::mini();
        let (rules, mut certificates) = folded(&index);
        let (position, foreign) = rules
            .iter()
            .enumerate()
            .find_map(|(position, rule)| {
                ["qsPea", "qsTea", "qsMay", "qsIt"]
                    .into_iter()
                    .find(|letter| !rule.input_glyph.contains(letter))
                    .map(|letter| (position, letter))
            })
            .expect("some rule's input is not some letter");
        certificates[position] = vec![foreign.to_owned()];
        let report = checked(&index, &rules, &certificates);
        assert_eq!(report.witnessed, rules.len() - 1);
        assert_eq!(report.failures.len(), 1, "{:?}", report.failures);
        assert!(
            report.failures[0].starts_with(&format!("default rule {position} (")),
            "{}",
            report.failures[0]
        );
        assert!(
            report.failures[0].ends_with("and never this one"),
            "{}",
            report.failures[0]
        );
        certificates[position] = vec!["qsNowhere".to_owned()];
        let report = checked(&index, &rules, &certificates);
        assert_eq!(report.failures.len(), 1);
        assert!(
            report.failures[0].contains("does not render as text"),
            "{}",
            report.failures[0]
        );
    }

    #[test]
    fn certificates_that_are_not_one_a_rule_vouch_for_nothing() {
        let index = fixtures::mini();
        let (rules, certificates) = folded(&index);
        let report = checked(&index, &rules, &certificates[..certificates.len() - 1]);
        assert_eq!((report.rules, report.witnessed), (rules.len(), 0));
        assert_eq!(report.failures.len(), 1);
        assert!(
            report.failures[0].contains("certificate(s) for"),
            "{}",
            report.failures[0]
        );
    }

    #[test]
    fn a_guard_certificate_settles_under_the_configuration_it_names() {
        let index = fixtures::mini();
        let (rules, certificates) = folded(&index);
        let recast = |source: &str| -> Vec<Vec<String>> {
            certificates
                .iter()
                .map(|tokens| {
                    let mut guard = vec![GUARD_MARKER.to_owned(), source.to_owned()];
                    guard.extend(tokens.iter().cloned());
                    guard
                })
                .collect()
        };
        let report = checked(&index, &rules, &recast("default"));
        assert_eq!(report.failures, Vec::<String>::new());
        assert_eq!(
            (report.witnessed, report.guards),
            (rules.len(), rules.len())
        );
        let unnamed = checked(&index, &rules, &recast("ss03"));
        assert_eq!(
            (unnamed.witnessed, unnamed.failures.len()),
            (0, rules.len())
        );
        assert!(
            unnamed.failures[0].contains("names no configuration this check was given"),
            "{}",
            unnamed.failures[0]
        );
    }

    #[test]
    fn certificates_read_a_line_a_rule_and_an_empty_line_as_no_token() {
        assert_eq!(
            read_certificates("qsPea\tspace\tqsTea\n\n#guard\tss03\tqsMay\n"),
            vec![
                vec!["qsPea".to_owned(), "space".to_owned(), "qsTea".to_owned()],
                Vec::new(),
                vec!["#guard".to_owned(), "ss03".to_owned(), "qsMay".to_owned()],
            ]
        );
        assert_eq!(read_certificates(""), Vec::<Vec<String>>::new());
    }

    #[test]
    fn a_token_that_no_text_spells_does_not_render() {
        let index = fixtures::mini();
        let named = |tokens: &[&str]| -> Vec<String> {
            tokens.iter().map(|token| (*token).to_owned()).collect()
        };
        let raw = raw_tokens(&index, &named(&["qsPea", "space", "uni200C", "qsTea"]))
            .expect("the fixture spells these");
        assert_eq!(raw.len(), 4);
        assert_eq!((raw[1], raw[2]), (SPACE, ZWNJ));
        assert!(raw_tokens(&index, &named(&["qsNowhere"])).is_err());
        assert!(raw_tokens(&index, &named(&["#guard"])).is_err());
    }
}
