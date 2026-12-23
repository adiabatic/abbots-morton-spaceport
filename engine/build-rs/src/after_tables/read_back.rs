//! Read-back inside `ams-build after-tables` ([`super`]): the build's intent computed from its sources, and the compiled Regular and Bold read from their files and held to the emission's plan and to that intent ([`crate::readback`], [`crate::readback_intent`]), with what a build writes and says of the report.
//!
//! The run that calls this module compiled the fonts in the same process, so the module is the boundary that keeps read-back apart from that compile. It names read-back's modules and the JSON writer alone, and nothing of the run around it: its inputs are paths, texts and numbers ([`Glyph`], [`Subject`]), none a type of the glyph chain's or the compile's, so a record, a table or a font the compile holds in memory cannot be handed in. The fonts are read from the files the compile wrote, the plan is the serialized text the emission wrote, and the intent is computed by [`crate::readback_intent`]'s own reading of the glyph files. `engine/test_build_code_closure.py` holds the boundary: this module's closure in the crate is itself and read-back's, it shares the JSON writer alone with the glyph chain's, and no other module of the run names a module of read-back's.

use std::collections::HashMap;

use crate::pyjson::{Json, indented};
use crate::readback::{self, PlanSource};
use crate::readback_intent::{self, IntentSources};

/// The line [`divergence_message`] adds when a divergence holds the font to the build's intent, so an author who changed a compile's rule on purpose learns where the other statement of the rule lives.
pub const INTENT_NOTE: &str = "the summary's advance, glyphs, cmap, GDEF, ink, Latin kern, ccmp, mark and tables lines compare the font with the build's intent, which engine/build-rs/src/readback_intent/senior.rs, and ink.rs, latin.rs and face.rs beside it, compute by their own statement of the compile's rules";
/// The settlement lookup's size figures a report gives, in the order the `[t] readback` line carries them, under the names the timings journal reads them by (`cycle_timings.READBACK_TOKENS`): each token's name and the path of its figure under the report's `checked`. They are the format-2 and format-3 subtable counts of the lookup's outer and nested lookups together, the subtable-offset headroom of the GSUB's tightest lookup, the GSUB lookup count, the merged rule count, and the largest packed group's rule bytes. A figure the report lacks, as when the font has no settlement lookup, is left out.
const FIGURES: [(&str, &[&str]); 6] = [
    ("settle_format2", &["settle_subtable_formats", "format2"]),
    ("settle_format3", &["settle_subtable_formats", "format3"]),
    (
        "subtable_offset_headroom",
        &["gsub_budget", "subtable_offset_headroom"],
    ),
    ("gsub_lookups", &["gsub_budget", "lookups"]),
    ("settle_rules", &["settle_rules"]),
    (
        "largest_group_rule_bytes",
        &["gsub_budget", "largest_group_rule_bytes"],
    ),
];

/// One glyph record the glyph chain minted, as a compile request carries it (`compile_exec.glyph_entries`): its name, its bitmap's rows, top first, its `y_offset` and its `advance_width`.
pub struct Glyph<'a> {
    pub name: &'a str,
    pub bitmap: &'a [String],
    pub y_offset: i64,
    pub advance_width: Option<i64>,
}

/// What the build's intent is computed from (a read-back request's `intent_sources`).
pub struct Sources(IntentSources);

impl Sources {
    /// The sources of the intent for the Senior compiled from `glyphs`, the minted records in the order a compile request lists them: each modeled rune's code point, `None` for a rune of none, the glyph files' paths in the order they merge, or `None` for a font of runes alone, the glyph-name map's path, and the checkout the glyph files lie under, which a refusal names them relative to.
    pub fn new<'a>(
        glyphs: impl IntoIterator<Item = Glyph<'a>>,
        rune_codepoints: impl IntoIterator<Item = (String, Option<i64>)>,
        glyph_files: Option<Vec<String>>,
        glyph_names: String,
        root: String,
    ) -> Self {
        let codepoints: HashMap<String, Option<i64>> = rune_codepoints.into_iter().collect();
        Sources(IntentSources::of_records(
            glyphs.into_iter().map(|glyph| {
                (
                    glyph.name,
                    glyph.bitmap,
                    glyph.y_offset,
                    glyph.advance_width,
                )
            }),
            codepoints,
            glyph_files,
            glyph_names,
            root,
        ))
    }

    /// The intent these sources give, in the form a read-back request's `intent` carries one. An error is the message `readback.FontSourceError` carries.
    pub fn computed(&self) -> Result<Computed, String> {
        self.0.computed().map(Computed)
    }
}

/// A computed intent, not yet read as read-back reads a given one, and its details.
pub struct Computed(readback_intent::Computed);

/// What one read-back reads beside the intent: the compiled Regular's path and Bold's, the plan's text as the emission wrote it, the chain's variation sequences in its order, the glyph-facts sidecar's text and the spec's runes.
pub struct Subject<'a> {
    pub font: &'a str,
    pub bold: Option<&'a str>,
    pub plan: &'a str,
    pub variation_sequences: &'a [(i64, Vec<(i64, String)>)],
    pub facts: &'a str,
    pub runes: &'a [String],
}

/// What a read-back answered: the text of `readback_summary.json`, whether the report passes, how many divergences it counts, whether any holds the font to the build's intent, the settlement lookup's figures the report gives, in [`FIGURES`]' order, and the coverage check's message, `None` when the sidecar covers the font.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Outcome {
    pub summary: String,
    pub pass: bool,
    pub divergence_count: i64,
    pub intent_divergences: bool,
    pub figures: Vec<(&'static str, i64)>,
    pub coverage: Option<String>,
}

/// The member `key` of the object `value`.
fn member<'j>(value: &'j Json, key: &str) -> Option<&'j Json> {
    match value {
        Json::Object(members) => members
            .iter()
            .find(|(held, _)| held == key)
            .map(|(_, value)| value),
        _ => None,
    }
}

/// Reads `subject` back against the intent `computed`: the sidecar's glyphs and the intent are read as a read-back request's are, then the fonts from their files ([`readback::verify`]). An error is read-back's refusal of the sidecar, the intent, a font or the plan, with its message.
pub fn read_back(subject: &Subject<'_>, computed: &Computed) -> Result<Outcome, String> {
    let named = readback::sidecar_glyphs(subject.facts)?;
    let intent = computed.0.intent()?;
    let verdict = readback::verify(&readback::Subject {
        font: subject.font,
        bold: subject.bold,
        plan: PlanSource::Text {
            text: subject.plan,
            name: "the emission's plan",
        },
        variation_sequences: subject.variation_sequences,
        coverage: Some((&named, subject.runes)),
        intent: Some(&intent),
        details: Some(&computed.0.details),
    })?;
    let report = &verdict.report;
    let checked = member(report, "checked");
    let figure = |path: &[&str]| -> Option<i64> {
        let mut held = checked?;
        for key in path {
            held = member(held, key)?;
        }
        match held {
            Json::Int(value) => Some(*value),
            Json::Bool(flag) => Some(i64::from(*flag)),
            _ => None,
        }
    };
    Ok(Outcome {
        summary: format!("{}\n", indented(report, 2)),
        pass: matches!(member(report, "pass"), Some(Json::Bool(true))),
        divergence_count: match member(report, "divergence_count") {
            Some(Json::Int(count)) => *count,
            _ => 0,
        },
        intent_divergences: figure(&["intent_divergences"]).is_some_and(|count| count != 0),
        figures: FIGURES
            .iter()
            .filter_map(|(name, path)| figure(path).map(|value| (*name, value)))
            .collect(),
        coverage: verdict.coverage,
    })
}

/// The text a build writes to `readback_summary.json` when read-back refuses and gives no report (`readback_exec.failure_summary` for a `ReadbackRunError`): a report that does not pass, naming the font, with the refusal under `refused`, no check and no divergence.
pub fn failure_summary(font: &str, refusal: &str) -> String {
    let report = Json::Object(vec![
        ("pass".to_owned(), Json::Bool(false)),
        ("font".to_owned(), Json::str(font)),
        ("refused".to_owned(), Json::str(refusal)),
        ("checked".to_owned(), Json::Object(Vec::new())),
        ("divergences".to_owned(), Json::List(Vec::new())),
        ("divergence_count".to_owned(), Json::Int(0)),
    ]);
    format!("{}\n", indented(&report, 2))
}

/// The message of the `readback.ReadbackError` a build raises for a report that does not pass over the compiled font, its summary at `summary`.
pub fn divergence_message(outcome: &Outcome, summary: &str) -> String {
    let mut message = format!(
        "{} read-back divergence(s) between the compiled font and the plan; see {summary}",
        outcome.divergence_count
    );
    if outcome.intent_divergences {
        message.push('\n');
        message.push_str(INTENT_NOTE);
    }
    message
}

/// The `key=value` tail of the `[t] readback` line: `commit`, when there is one, then the figures the report gives.
pub fn tokens(outcome: &Outcome, commit: Option<&str>) -> String {
    let mut tokens: Vec<String> = commit
        .map(|commit| format!("commit={commit}"))
        .into_iter()
        .collect();
    tokens.extend(
        outcome
            .figures
            .iter()
            .map(|(name, value)| format!("{name}={value}")),
    );
    tokens.join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn outcome(count: i64, intent: bool) -> Outcome {
        Outcome {
            summary: String::new(),
            pass: false,
            divergence_count: count,
            intent_divergences: intent,
            figures: vec![("settle_format2", 3), ("settle_rules", 40)],
            coverage: None,
        }
    }

    /// The red line counts every divergence and names the summary, and adds the note that names the intent's other statement only when a divergence is the intent's. The files the note names are there.
    #[test]
    fn the_divergence_message_is_the_build_s() {
        assert_eq!(
            divergence_message(&outcome(3, false), "/out/readback_summary.json"),
            "3 read-back divergence(s) between the compiled font and the plan; see /out/readback_summary.json"
        );
        assert_eq!(
            divergence_message(&outcome(1, true), "s.json"),
            format!(
                "1 read-back divergence(s) between the compiled font and the plan; see s.json\n{INTENT_NOTE}"
            )
        );
        let sources = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/readback_intent");
        assert!(INTENT_NOTE.contains("engine/build-rs/src/readback_intent/senior.rs"));
        for name in ["senior.rs", "ink.rs", "latin.rs", "face.rs"] {
            assert!(
                INTENT_NOTE.contains(name) && sources.join(name).is_file(),
                "{name}"
            );
        }
    }

    /// The tokens are the commit, when there is one, and then the figures the report gave, in the line's order.
    #[test]
    fn the_tokens_are_the_commit_and_the_figures() {
        assert_eq!(
            tokens(&outcome(0, false), Some("95521363")),
            "commit=95521363 settle_format2=3 settle_rules=40"
        );
        assert_eq!(
            tokens(&outcome(0, false), None),
            "settle_format2=3 settle_rules=40"
        );
        let bare = Outcome {
            figures: Vec::new(),
            ..outcome(0, false)
        };
        assert_eq!(tokens(&bare, None), "");
    }

    /// The summary written in a report's place is `readback_exec.failure_summary`'s for a refusal, as `json.dumps(…, indent=2)` writes it.
    #[test]
    fn a_refusal_s_summary_does_not_pass_and_names_it() {
        assert_eq!(
            failure_summary("/out/Senior-Regular.otf", "it is \"cut\" short"),
            "{\n  \"pass\": false,\n  \"font\": \"/out/Senior-Regular.otf\",\n  \"refused\": \"it is \\\"cut\\\" short\",\n  \"checked\": {},\n  \"divergences\": [],\n  \"divergence_count\": 0\n}\n"
        );
    }
}
