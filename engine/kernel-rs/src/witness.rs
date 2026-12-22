//! The witness check behind the `witness-rules` subcommand: every rule of a configuration's table fires on its certificate.
//!
//! The table build writes one certificate a rule ([`crate::certificate`]): a token stream built from the shortest row chain of a row the rule first-matches. This check settles each certificate's text from the run edge through the settled-window walk ([`crate::walk`]) and first-matches the configuration's rules at each letter ([`crate::fold::first_match`]), as the emitted lookup does, and a rule is witnessed when it is the first match at some position. Together with the fold's partition check (`fold::assert_outcome_partition`), which fails a table holding a rule no replayed row first-matches, it fails the build on a rule that can never fire.
//!
//! Settling also checks the fixpoint's slot restrictions. A certificate's prefix is the chain of rows whose outcomes produce the rule's left state, and the fixpoint restricted only those rows' slots. Settling the text from the run edge derives that left again, so a wrong slot restriction settles the certificate to a different left, a different rule matches, and the rule is reported.
//!
//! A certificate's tokens are rune names and the three boundary labels ([`crate::fixpoint::right_token_label`]). A ligature rune stands for its components, which the walk's formation forms back into it. A guard rule's certificate is `[GUARD_MARKER, source, tokens…]` ([`crate::certificate::guard_certificate`]): the rule exists only because `source`, another configuration, keeps a window live, so its tokens are settled under `source`'s features, each window is spelled in this configuration's labels ([`Spellings::translate`]), and this configuration's rules must fire the rule at some position.
//!
//! The table `every-set` is checked over the spec it was folded from, the one [`crate::every_set`] derives, with every set on, so its certificates name copies, and one certificate may name copies of a letter that no text holds together: a rule only such a window reaches is in the table, and has to fire on it. A failure names each copy as its letter and the sets it is for.
//!
//! The check is O(rules) walks of a few tokens each, through one walk a configuration and one more for each configuration its guard certificates name, each keeping every window it settles.

use std::path::Path;

use crate::certificate::GUARD_MARKER;
use crate::crossconfig::Spellings;
use crate::engine::EngineModes;
use crate::every_set;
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
        let failed = |why: String| {
            format!(
                "{config} rule {position} ({}): {}",
                every_set::spoken_in_place(index, &rule_repr(rule)),
                every_set::spoken(index, &why)
            )
        };
        let (source, tokens, guard) = match certificate.split_first() {
            Some((marker, rest)) if marker == GUARD_MARKER => {
                let source = rest
                    .first()
                    .and_then(|token| configs.iter().position(|(other, _)| other == token));
                let Some(source) = source else {
                    report.failures.push(failed(format!(
                        "its guard certificate {certificate:?} names no configuration this check was given"
                    )));
                    continue;
                };
                (source, &rest[1..], true)
            }
            _ => (receiver, certificate.as_slice(), false),
        };
        let raw = match raw_tokens(index, tokens) {
            Ok(raw) => raw,
            Err(error) => {
                report.failures.push(failed(format!(
                    "its certificate {tokens:?} does not render as text ({error})"
                )));
                continue;
            }
        };
        let walk = walks
            .entry(source)
            .or_insert_with(|| Walk::new(index, configs[source].1.to_vec(), modes));
        if let Err(error) = walk.walk_text(&raw, &mut formed) {
            report.failures.push(failed(format!(
                "the engine refused its certificate {:?} ({error})",
                spell_text(index, &raw)
            )));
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
            report.failures.push(failed(format!(
                "its certificate {:?}{under} fires rules [{}] and never this one",
                spell_text(index, &raw),
                listed.join(", ")
            )));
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

    /// The position of the `qsTea` rule of `fixtures::deep_classes`' table whose third slot, or fourth when `third` is false, holds exactly the class of `qsIt` and `qsPea`.
    fn class_rule(rules: &[Rule], third: bool) -> usize {
        rules
            .iter()
            .position(|rule| {
                let slot = if third { &rule.look3 } else { &rule.look4 };
                &*rule.input_glyph == "qsTea"
                    && slot.as_ref().is_some_and(|members| {
                        members.iter().map(|member| &**member).eq(["qsIt", "qsPea"])
                    })
            })
            .expect("the table names the class at the slot")
    }

    /// Every rule of the two tables whose rules read the third and fourth right slots fires on its certificate: `fixtures::deep_classes`, whose `look3` rule and `look4` rule name the class of `qsIt` and `qsPea`, and the prospect fixture (`liveness::tests::prospect_spec`), whose third slot is live only through the simulated prospect.
    #[test]
    fn every_rule_of_a_table_that_reads_the_deep_slots_fires_on_its_certificate() {
        let (rules, _) = folded(&fixtures::deep_classes());
        assert_ne!(class_rule(&rules, true), class_rule(&rules, false));
        for (name, index) in [
            ("deep classes", fixtures::deep_classes()),
            ("prospect", crate::liveness::tests::prospect_spec()),
        ] {
            let (rules, certificates) = folded(&index);
            assert!(rules.iter().any(|rule| rule.look3.is_some()), "{name}");
            let report = checked(&index, &rules, &certificates);
            assert_eq!(report.failures, Vec::<String>::new(), "{name}");
            assert_eq!(
                (report.rules, report.witnessed),
                (rules.len(), rules.len()),
                "{name}"
            );
        }
    }

    /// A rule of `fixtures::deep_classes`' table that loses its window at a deep slot is reported, and no other rule is. Moved behind the rule after it, the same rule with the fourth slot open, the `look4` rule over the class of `qsIt` and `qsPea` is shadowed: its certificate fires the open rule in its place. With the member its certificate carries dropped from its class, the `look3` rule or the `look4` rule does not match its certificate's window.
    #[test]
    fn a_rule_shadowed_or_mismatched_at_a_deep_slot_is_reported() {
        let index = fixtures::deep_classes();
        let (rules, certificates) = folded(&index);
        let fourth = class_rule(&rules, false);
        let open = &rules[fourth + 1];
        assert!(
            open.input_glyph == rules[fourth].input_glyph
                && open.look3 == rules[fourth].look3
                && open.look4.is_none(),
            "the rule after the look4 rule is that rule with the fourth slot open"
        );
        let (mut swapped, mut swapped_certificates) = (rules.clone(), certificates.clone());
        swapped.swap(fourth, fourth + 1);
        swapped_certificates.swap(fourth, fourth + 1);
        let report = checked(&index, &swapped, &swapped_certificates);
        assert_eq!(report.witnessed, rules.len() - 1);
        assert_eq!(report.failures.len(), 1, "{:?}", report.failures);
        assert!(
            report.failures[0].starts_with(&format!("default rule {} (", fourth + 1))
                && report.failures[0].contains(&format!("fires rules [{fourth}, ")),
            "{}",
            report.failures[0]
        );

        for third in [true, false] {
            let position = class_rule(&rules, third);
            let mut narrowed = rules.clone();
            let rule = &mut narrowed[position];
            let slot = if third {
                &mut rule.look3
            } else {
                &mut rule.look4
            };
            let members = slot.as_mut().expect("the rule names the class");
            members.retain(|member| {
                !certificates[position]
                    .iter()
                    .any(|token| token == &**member)
            });
            assert_eq!(
                members.len(),
                1,
                "its certificate carries one member of the class"
            );
            let report = checked(&index, &narrowed, &certificates);
            assert_eq!(report.witnessed, rules.len() - 1, "{third}");
            assert_eq!(report.failures.len(), 1, "{:?}", report.failures);
            assert!(
                report.failures[0].starts_with(&format!("default rule {position} ("))
                    && report.failures[0].ends_with("and never this one"),
                "{}",
                report.failures[0]
            );
        }
    }

    /// A rule's class at the third or fourth right slot fires on a certificate whose window carries a member there, and on no window that carries `#EDGE`, `#NA` or a boundary there. The rules are built by hand over the mini fixture's `qsTea` after `qsMay qsMay`: the class of `qsIt` and `qsPea` at the third slot, the same class at the fourth, `qsIt` alone at the third, which the first rule shadows, and copies of the first two whose certificates put `#EDGE`, `#NA` or a boundary at the class's slot. The two class rules are witnessed, the second through its fourth slot alone, and every other rule is reported with the rules its certificate fires instead.
    #[test]
    fn a_class_at_a_deep_slot_fires_on_its_members_and_never_past_a_stop() {
        let index = fixtures::mini();
        let class = |members: &[&str]| -> Option<Vec<std::rc::Rc<str>>> {
            Some(members.iter().map(|member| (*member).into()).collect())
        };
        let rule = |third: bool, members: &[&str]| Rule {
            input_glyph: "qsTea".into(),
            backtrack: None,
            look1: class(&["qsMay"]),
            look2: class(&["qsMay"]),
            look3: if third { class(members) } else { None },
            look4: if third { None } else { class(members) },
            outcome: "qsTea.class".into(),
            provenance: Vec::new(),
            joint: false,
        };
        let pair: &[&str] = &["qsIt", "qsPea"];
        let stopped = "[none, none, none, none]";
        let cases: [(Rule, &[&str], Option<&str>); 8] = [
            (
                rule(true, pair),
                &["qsTea", "qsMay", "qsMay", "qsPea"],
                None,
            ),
            (
                rule(false, pair),
                &["qsTea", "qsMay", "qsMay", "qsMay", "qsIt"],
                None,
            ),
            (
                rule(true, &["qsIt"]),
                &["qsTea", "qsMay", "qsMay", "qsIt"],
                Some("[0, none, none, none]"),
            ),
            (
                rule(true, pair),
                &["qsTea", "qsMay", "qsMay"],
                Some("[none, none, none]"),
            ),
            (
                rule(true, pair),
                &["qsTea", "qsMay", "qsMay", "space", "qsPea"],
                Some(stopped),
            ),
            (
                rule(false, pair),
                &["qsTea", "qsMay", "qsMay", "qsMay"],
                Some(stopped),
            ),
            (
                rule(false, pair),
                &["qsTea", "qsMay", "qsMay", "uni200C", "qsIt"],
                Some(stopped),
            ),
            (
                rule(false, pair),
                &["qsTea", "qsMay", "qsMay", "qsMay", "periodcentered"],
                Some(stopped),
            ),
        ];
        let rules: Vec<Rule> = cases.iter().map(|(rule, _, _)| rule.clone()).collect();
        let certificates: Vec<Vec<String>> = cases
            .iter()
            .map(|(_, tokens, _)| tokens.iter().map(|token| (*token).to_owned()).collect())
            .collect();
        let report = checked(&index, &rules, &certificates);
        assert_eq!(report.witnessed, 2);
        let expected: Vec<(usize, &str)> = cases
            .iter()
            .enumerate()
            .filter_map(|(position, (_, _, fired))| fired.map(|fired| (position, fired)))
            .collect();
        assert_eq!(
            report.failures.len(),
            expected.len(),
            "{:?}",
            report.failures
        );
        for (failure, (position, fired)) in report.failures.iter().zip(expected) {
            assert!(
                failure.starts_with(&format!("default rule {position} ("))
                    && failure.ends_with(&format!("fires rules {fired} and never this one")),
                "{failure}"
            );
        }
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

    /// A rule over `input` and at most its first right slot, with an outcome no cell has: the check reads only which rule fires.
    fn rule_before(input: &str, look1: Option<&str>) -> Rule {
        use std::rc::Rc;
        Rule {
            input_glyph: Rc::from(input),
            backtrack: None,
            look1: look1.map(|label| vec![Rc::from(label)]),
            look2: None,
            look3: None,
            look4: None,
            outcome: Rc::from(format!("{input}.fired").as_str()),
            provenance: Vec::new(),
            joint: false,
        }
    }

    /// [`check`] of `rules` as the table of the configuration at `receiver` of the fixture's `default` and `ss03`, where `ss03` unlocks a `qsMay` entry, so `qsMay` is a marker rune the two spell differently.
    fn checked_beside_ss03(
        index: &SpecIndex,
        receiver: usize,
        rules: &[Rule],
        certificates: &[Vec<String>],
    ) -> Report {
        let ss03 = [fixtures::sym(index, "ss03")];
        let configs: [(&str, &[Sym]); 2] = [("default", &[]), ("ss03", &ss03)];
        let spellings = Spellings::new(index, configs);
        check(
            index,
            &configs,
            &spellings,
            receiver,
            EngineModes::default(),
            rules,
            certificates,
        )
    }

    fn tokens(tokens: &[&str]) -> Vec<String> {
        tokens.iter().map(|token| (*token).to_owned()).collect()
    }

    /// Under a configuration's features a marker rune's raw label is that configuration's marker copy, so a guard certificate's window, spelled in the receiver's labels, names the source's copy of `qsMay` as a tag: `qsMay@ss03` in `default`'s labels and `qsMay@` in `ss03`'s. The tag fires the receiver's rule that names it, and the same text settled under the receiver fires the rule that names the receiver's own copy, the raw `qsMay`, and never the tag's.
    #[test]
    fn a_guard_certificate_reads_a_marker_rune_as_its_source_s_copy() {
        let index = fixtures::mini();
        for (receiver, source, tag) in [(0, "ss03", "qsMay@ss03"), (1, "default", "qsMay@")] {
            let rules = [
                rule_before("qsPea", Some("qsMay")),
                rule_before("qsPea", Some(tag)),
            ];
            let own = tokens(&["qsPea", "qsMay"]);
            let guard = tokens(&[GUARD_MARKER, source, "qsPea", "qsMay"]);
            let report = checked_beside_ss03(&index, receiver, &rules, &[own.clone(), guard]);
            assert_eq!(report.failures, Vec::<String>::new(), "{tag}");
            assert_eq!((report.witnessed, report.guards), (2, 1), "{tag}");
            let unguarded = checked_beside_ss03(&index, receiver, &rules, &[own.clone(), own]);
            assert_eq!(unguarded.witnessed, 1, "{tag}");
            assert!(
                unguarded.failures.len() == 1
                    && unguarded.failures[0].contains(" rule 1 (")
                    && unguarded.failures[0].contains("fires rules [0, none]"),
                "{:?}",
                unguarded.failures
            );
        }
    }

    /// The marker renaming and the ZWNJ lock compose: after a ZWNJ the walk reads `qsMay` under its locked name, and a guard certificate's window, spelled in the receiver's labels, names the source's locked copy as a tag, `qsMay.noentry@ss03` in `default`'s labels and `qsMay.noentry@` in `ss03`'s. The tag fires the receiver's rule whose input it is, and the same text settled under the receiver fires the rule whose input is the receiver's own locked copy, `qsMay.noentry`.
    #[test]
    fn a_guard_certificate_reads_a_locked_marker_rune_as_its_source_s_locked_copy() {
        let index = fixtures::mini();
        for (receiver, source, tag) in [
            (0, "ss03", "qsMay.noentry@ss03"),
            (1, "default", "qsMay.noentry@"),
        ] {
            let rules = [rule_before("qsMay.noentry", None), rule_before(tag, None)];
            let own = tokens(&["uni200C", "qsMay"]);
            let guard = tokens(&[GUARD_MARKER, source, "uni200C", "qsMay"]);
            let report = checked_beside_ss03(&index, receiver, &rules, &[own.clone(), guard]);
            assert_eq!(report.failures, Vec::<String>::new(), "{tag}");
            assert_eq!((report.witnessed, report.guards), (2, 1), "{tag}");
            let unguarded = checked_beside_ss03(&index, receiver, &rules, &[own.clone(), own]);
            assert_eq!(unguarded.witnessed, 1, "{tag}");
            assert!(
                unguarded.failures.len() == 1
                    && unguarded.failures[0].contains(" rule 1 (")
                    && unguarded.failures[0].contains("fires rules [0]"),
                "{:?}",
                unguarded.failures
            );
        }
    }
}
