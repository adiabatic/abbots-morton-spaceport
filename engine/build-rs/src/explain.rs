//! The `explain` report: one text settled under one configuration, and for each position the candidate table, every elimination with the record that caused it, and the ranking stage that chose the winner. This documentation is its specification; `python -m engine.pipeline.explain` writes it through this binary. A position is a token of the formed stream, or under an isolated overlay, where nothing forms, a raw token ([`crate::settle`]).
//!
//! A report is these lines, each ending in a newline but the last:
//!
//! - `sequence <code points>   config <configuration>`: the text's code points before formation, each as uppercase hexadecimal of at least four digits, joined by colons; three spaces; `config `; and the configuration, its features sorted and joined by `+`, or `default` for none.
//! - `settled: <labels>`: each position's cell label, joined by single spaces. A letter's label is its rune and stance joined by a dot, then `.en-y<value>` where its entry joins and `.ex-y<value>` where its exit joins, each value the height's in the registry, then each adjustment token after a dot (`qsMay.loop.en-y0.ex-y5.en-ext-1`; [`ams_kernel::types::cell_label`]). A space labels as `space`, a ZWNJ as `uni200C` and a namer dot as `periodcentered`; a text with no position leaves `settled: ` with its trailing space.
//! - for each position, counted from 0: an empty line, `position <n>: <name>` with the position's rune, or for a boundary its kind (`space`, `zwnj`, `namer-dot`), and the position's body.
//!
//! A boundary's body is `  boundary token; splits run` for a space or a ZWNJ and `  boundary token; does not split the run` for a namer dot. A letter under an isolated overlay ([`crate::settle`]) has the one line `  isolated overlay: the ss10 input substitution renders the letter as its anchor-free copy before formation, so nothing settles and both junctions break   settled: <label>`. A settled letter's body is, in order:
//!
//! - `  candidates (join-count = left junction + own junction + optimistic prospect):`
//! - one line per ranked candidate, in ranking order: two spaces, a marker (`->` for the candidate whose stance, entry and junction are the settled cell's stance and entry and the settled junction, two spaces for any other), a space, the stance left-aligned in 16 characters, ` entry=` and the entry height left-aligned in 10, ` junction=` and the junction height left-aligned in 10, ` join-count=` and the join count, and ` prospect=` and the prospect. An absent height is `none`, and a value longer than its field runs on unpadded.
//! - where any candidate was eliminated, `  eliminated before ranking:` and one line per elimination: `    - (<stage>) <description>`, then two spaces and the record's pointer in brackets, `[<file>:<path>]`, where the elimination names one.
//! - `  decided by: <stage>`, followed where the ranking had a runner-up by ` (over <stance> entry=<entry> junction=<junction>)`, with `none` for an absent height.
//! - where the final tiebreak broke a realization tie, `  joint: the final tiebreak broke a realization tie — routed to the expensive test tier`.
//! - one line `  note: <note>` per note, in the trace's order.
//! - `  settled: <label>   junction=<junction>   extension=<extension>`: the cell label, the settled junction or `none`, and the connector pixels on it.
//!
//! The stages, descriptions, notes and pointers are the engine's own text. `ams-build explain` writes each report and a newline, and a blank line between two reports.

use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use ams_kernel::types::{Candidate, CellId, TokenKind, cell_label, provenance_pointer};

use crate::literals::Codepoint;
use crate::settle::Outcome;

/// The configuration a feature set names in a report and in the probe: its features sorted and joined by `+`, or `default` for none (`model.feature_config_token`).
pub fn config_token(features: &[String]) -> String {
    if features.is_empty() {
        return "default".to_owned();
    }
    let mut sorted = features.to_vec();
    sorted.sort();
    sorted.join("+")
}

/// The cell label of a boundary kind: the glyph it ships as.
pub fn boundary_label(kind: TokenKind) -> &'static str {
    match kind {
        TokenKind::Space => "space",
        TokenKind::Zwnj => "uni200C",
        TokenKind::NamerDot => "periodcentered",
        other => panic!(
            "the {} boundary has no cell label, exactly as settle.cell_label's mapping has no key for it",
            other.as_str()
        ),
    }
}

/// The cell label of one position's outcome.
pub fn outcome_label(index: &SpecIndex, outcome: &Outcome) -> String {
    match outcome {
        Outcome::Boundary(kind) => boundary_label(*kind).to_owned(),
        Outcome::Overlay { rune, stance } => cell_label(
            index,
            &CellId {
                rune: *rune,
                stance: *stance,
                entry: None,
                exit: None,
                adjustments: Vec::new(),
            },
        ),
        Outcome::Settled(trace) => cell_label(index, &trace.settled.cell),
    }
}

fn height(index: &SpecIndex, height: Option<Sym>) -> &str {
    height.map_or("none", |height| index.resolve(height))
}

/// One report, as the module documentation specifies it, without a final newline.
pub fn render(
    index: &SpecIndex,
    codepoints: &[Codepoint],
    features: &[String],
    outcomes: &[Outcome],
) -> String {
    let mut lines: Vec<String> = Vec::new();
    let sequence: Vec<String> = codepoints.iter().map(Codepoint::hex4).collect();
    lines.push(format!(
        "sequence {}   config {}",
        sequence.join(":"),
        config_token(features)
    ));
    let labels: Vec<String> = outcomes
        .iter()
        .map(|outcome| outcome_label(index, outcome))
        .collect();
    lines.push(format!("settled: {}", labels.join(" ")));
    for (position, outcome) in outcomes.iter().enumerate() {
        lines.push(String::new());
        match outcome {
            Outcome::Boundary(kind) => {
                lines.push(format!("position {position}: {}", kind.as_str()));
                lines.push(
                    if matches!(kind, TokenKind::Space | TokenKind::Zwnj) {
                        "  boundary token; splits run"
                    } else {
                        "  boundary token; does not split the run"
                    }
                    .to_owned(),
                );
            }
            Outcome::Overlay { rune, .. } => {
                lines.push(format!("position {position}: {}", index.resolve(*rune)));
                lines.push(format!(
                    "  isolated overlay: the ss10 input substitution renders the letter as its anchor-free copy before formation, so nothing settles and both junctions break   settled: {}",
                    labels[position]
                ));
            }
            Outcome::Settled(trace) => {
                let settled = &trace.settled;
                let ranking = trace.ranking();
                lines.push(format!(
                    "position {position}: {}",
                    index.resolve(settled.cell.rune)
                ));
                lines.push(
                    "  candidates (join-count = left junction + own junction + optimistic prospect):"
                        .to_owned(),
                );
                for ranked in &ranking.ranked {
                    let candidate = &ranked.candidate;
                    let marker = if (candidate.stance, candidate.entry, candidate.junction)
                        == (settled.cell.stance, settled.cell.entry, settled.junction)
                    {
                        "->"
                    } else {
                        "  "
                    };
                    lines.push(format!(
                        "  {marker} {:<16} entry={:<10} junction={:<10} join-count={} prospect={}",
                        index.resolve(candidate.stance),
                        height(index, candidate.entry),
                        height(index, candidate.junction),
                        ranked.join_count,
                        ranked.prospect
                    ));
                }
                if !ranking.eliminations.is_empty() {
                    lines.push("  eliminated before ranking:".to_owned());
                    for elimination in &ranking.eliminations {
                        let source = elimination
                            .provenance
                            .as_ref()
                            .map(|provenance| {
                                format!("  [{}]", provenance_pointer(index, provenance))
                            })
                            .unwrap_or_default();
                        lines.push(format!(
                            "    - ({}) {}{source}",
                            elimination.stage.as_str(),
                            elimination.description
                        ));
                    }
                }
                let mut decided = format!("  decided by: {}", trace.decided_stage.as_str());
                if let Some(runner) = &ranking.runner_up {
                    decided.push_str(&runner_up(index, runner));
                }
                lines.push(decided);
                if trace.joint_tiebreak {
                    lines.push(
                        "  joint: the final tiebreak broke a realization tie — routed to the expensive test tier"
                            .to_owned(),
                    );
                }
                for note in &trace.notes {
                    lines.push(format!("  note: {note}"));
                }
                lines.push(format!(
                    "  settled: {}   junction={}   extension={}",
                    labels[position],
                    height(index, settled.junction),
                    settled.extension
                ));
            }
        }
    }
    lines.join("\n")
}

fn runner_up(index: &SpecIndex, runner: &Candidate) -> String {
    format!(
        " (over {} entry={} junction={})",
        index.resolve(runner.stance),
        height(index, runner.entry),
        height(index, runner.junction)
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use ams_kernel::index::fixtures;
    use ams_kernel::model::Provenance;
    use ams_kernel::types::{
        DecidedStage, Elimination, EliminationStage, RankedCandidate, Settled, TraceRanking,
        TransitionTrace,
    };

    /// A report rendered from literal trace values, holding every line `render` can write, over the kernel's four-family fixture: a letter with a ranking, an elimination with a pointer and one without, a joint tiebreak, a note and a runner-up; a boundary that splits the run; a letter with one candidate; a boundary that does not; and a letter under an isolated overlay.
    #[test]
    fn a_report_renders_every_line_the_panel_reads() {
        let index = fixtures::mini();
        let sym = |text| fixtures::sym(&index, text);
        let (may, it) = (sym("qsMay"), sym("qsIt"));
        let (x_height, baseline) = (sym("x-height"), sym("baseline"));
        let loop_ = Candidate::joining(&index, may, sym("bare"), None, x_height, 0, 0);
        let grounded = Candidate::joining(&index, may, sym("alt"), None, baseline, 1, 1);
        let sole = Candidate::non_joining(&index, it, sym("solo"), Some(x_height), 0);
        let first = TransitionTrace {
            settled: Settled {
                cell: CellId {
                    rune: may,
                    stance: sym("bare"),
                    entry: None,
                    exit: Some(x_height),
                    adjustments: Vec::new(),
                },
                junction: Some(x_height),
                extension: 1,
            },
            joint_tiebreak: true,
            prospect: 1,
            decided_stage: DecidedStage::Tiebreak,
            notes: vec!["prefer applied: qsMay.yaml:policy.prefer[1]".to_owned()],
            ranking: Some(Box::new(TraceRanking {
                ranked: vec![
                    RankedCandidate {
                        candidate: loop_,
                        join_count: 2,
                        prospect: 1,
                    },
                    RankedCandidate {
                        candidate: grounded,
                        join_count: 1,
                        prospect: 0,
                    },
                ],
                eliminations: vec![
                    Elimination {
                        stage: EliminationStage::Refuse,
                        description: "qsMay.alt: exit baseline refused — the tail cannot reach"
                            .to_owned(),
                        provenance: Some(Provenance {
                            file: sym("qsTea.yaml"),
                            path: sym("policy.refuse[0]"),
                        }),
                    },
                    Elimination {
                        stage: EliminationStage::Require,
                        description: "qsMay.alt: requires a live entry".to_owned(),
                        provenance: None,
                    },
                ],
                runner_up: Some(grounded),
            })),
        };
        let third = TransitionTrace {
            settled: Settled {
                cell: CellId {
                    rune: it,
                    stance: sym("solo"),
                    entry: Some(x_height),
                    exit: None,
                    adjustments: Vec::new(),
                },
                junction: None,
                extension: 0,
            },
            joint_tiebreak: false,
            prospect: 0,
            decided_stage: DecidedStage::OnlyCandidate,
            notes: Vec::new(),
            ranking: Some(Box::new(TraceRanking {
                ranked: vec![RankedCandidate {
                    candidate: sole,
                    join_count: 1,
                    prospect: 0,
                }],
                eliminations: Vec::new(),
                runner_up: None,
            })),
        };
        let outcomes = [
            Outcome::Settled(Box::new(first)),
            Outcome::Boundary(TokenKind::Zwnj),
            Outcome::Settled(Box::new(third)),
            Outcome::Boundary(TokenKind::NamerDot),
            Outcome::Overlay {
                rune: sym("qsTea"),
                stance: sym("full"),
            },
        ];
        let codepoints: Vec<Codepoint> = [0xE665, 0x200C, 0xE670, 0xB7, 0xE652]
            .into_iter()
            .map(Codepoint::of)
            .collect();
        let report = render(
            &index,
            &codepoints,
            &["ss03".to_owned(), "ss02".to_owned()],
            &outcomes,
        );
        assert_eq!(
            report,
            "\
sequence E665:200C:E670:00B7:E652   config ss02+ss03
settled: qsMay.bare.ex-y5 uni200C qsIt.solo.en-y5 periodcentered qsTea.full

position 0: qsMay
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> bare             entry=none       junction=x-height   join-count=2 prospect=1
     alt              entry=none       junction=baseline   join-count=1 prospect=0
  eliminated before ranking:
    - (refuse) qsMay.alt: exit baseline refused — the tail cannot reach  [qsTea.yaml:policy.refuse[0]]
    - (require) qsMay.alt: requires a live entry
  decided by: tiebreak (over alt entry=none junction=baseline)
  joint: the final tiebreak broke a realization tie — routed to the expensive test tier
  note: prefer applied: qsMay.yaml:policy.prefer[1]
  settled: qsMay.bare.ex-y5   junction=x-height   extension=1

position 1: zwnj
  boundary token; splits run

position 2: qsIt
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> solo             entry=x-height   junction=none       join-count=1 prospect=0
  decided by: only-candidate
  settled: qsIt.solo.en-y5   junction=none   extension=0

position 3: namer-dot
  boundary token; does not split the run

position 4: qsTea
  isolated overlay: the ss10 input substitution renders the letter as its anchor-free copy before formation, so nothing settles and both junctions break   settled: qsTea.full"
        );
    }

    /// A text with no position still names its configuration and leaves the settled line's trailing space.
    #[test]
    fn an_empty_text_reports_its_header_alone() {
        let index = fixtures::mini();
        assert_eq!(
            render(&index, &[], &[], &[]),
            "sequence    config default\nsettled: "
        );
    }
}
