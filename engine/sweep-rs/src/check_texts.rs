//! `check-texts`: the pin checker's shaping of texts that no pin page holds, and its check of each against candidate expect strings, which `engine/tools/pins_exec.py` runs and decodes. The font suite's regression checks (`test/test_any_of_expectations.py`, `test/test_contextual_shaping.py`) and `tools/manual_letters_prefill.py` read it.
//!
//! `ams-sweep check-texts <font> <requests> [--glyph-facts=<facts>] [--glyphs-only]` opens the font as the checker does ([`CheckFont::open`]): its joins read from its `curs` lookups unless `--glyphs-only` holds it to glyph identity, and its traits, bitmaps and isolated glyphs from the sidecar `--glyph-facts=` names. `<requests>` is a file, or standard input for `-`, each line one request: a JSON object of exactly the keys `text` (a string that is not empty), `features` (the feature tags to turn on, a list of strings, none twice), `kern` (a boolean; `false` turns `kern` off, and then `features` may not name it) and `expects` (the candidate expect strings, a list of strings), each key once.
//!
//! Each request's text is shaped once, with its features on and `kern` as it says, and its junctions are read as the checker reads a run's ([`CheckFont::junctions`]). When the request has candidates, the text is also checked against them in order as one Senior run that turns its features on, as the checker checks a pin's run ([`check_run`]): the first candidate that matches ends the check, and each candidate tried before it gives the failure the checker gives for the run. A request with candidates turns `kern` on, since the run's check shapes with it on and turns it off only where the break-isolation check does.
//!
//! The answer is [`TEXT_ANSWER_FORMAT`]'s document on one line, `{"format": …, "texts": [text, …], "glyphs": {name: glyph, …}}`, one text a request in order:
//!
//! - A text is `{"names": […], "clusters": […], "positions": […], "junctions": […], "match": …, "failures": […]}`: each slot's glyph name, cluster and `[x_offset, y_offset, x_advance]` in shaping order; the junction between each pair of adjacent characters, `lig` inside one glyph, the joined heights (`y0+y5`) or `break`; the index of the first candidate that matched, or null when none did or the request gave none; and the failure of each candidate tried that did not match, every candidate's when none did.
//! - `glyphs` has one entry for each glyph name the texts hold, in the order the texts first name them: `{"name": …, "facts": …, "outline": n}`. `name` is the parse `parse-glyph-names` gives ([`GlyphName::json`]), or `{"error": …}` with the parser's message. `facts` is `{"traits": […], "bitmap": …, "isolated": …}`, the sidecar's facts of the glyph, its traits sorted, its bitmap a string or null, and none of them when the sidecar has no entry for it, or null when no sidecar is given. `outline` numbers the distinct outlines of the table's glyphs from 0 in table order, so two glyphs of one answer draw the same outline exactly when their numbers are equal.
//!
//! Every string of the answer is written with every character past ASCII escaped, as `check-pins` writes its own ([`crate::check_pins`]). A usage mistake exits 2. A font or sidecar that does not read and a font whose `curs` lookups the checker refuses exit 1, and so do a request line that is not such an object, a candidate the grammar refuses, a candidate whose check stops short of an answer (a modifier outside the vocabulary, a trait, bitmap or `.∅` read from a font with no sidecar, more maybe-ligatures than a run may hold) and a shaping the checker refuses, each with a message that names the request's line, and the candidate where there is one. Nothing fans out: one thread shapes every text.

use std::collections::HashMap;
use std::path::Path;

use ams_kernel::emit::json_string;
use serde_json::Value;

use crate::expect::Grammar;
use crate::pin_check::{CheckFont, GlyphFacts, GlyphName, Segment, Stop, check_run, json_list};
use crate::pins::{PartitionedRun, Run, RunFont};
use crate::pystr::repr;

/// The `format` of a `check-texts` answer.
pub const TEXT_ANSWER_FORMAT: &str = "ams-text-answer/1";

/// What `check-texts` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub font: &'a str,
    pub requests: &'a str,
    pub glyph_facts: Option<&'a str>,
    pub glyphs_only: bool,
}

/// Reads `check-texts`' arguments, returning `None` on a usage error: two positionals, and `--glyph-facts=` with a non-empty value and `--glyphs-only`, each at most once.
pub fn plan(rest: &[String]) -> Option<Plan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut glyph_facts: Option<&str> = None;
    let mut glyphs_only = false;
    for argument in rest {
        if let Some(value) = argument.strip_prefix("--glyph-facts=") {
            if value.is_empty() || glyph_facts.replace(value).is_some() {
                return None;
            }
        } else if argument == "--glyphs-only" && !glyphs_only {
            glyphs_only = true;
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [font, requests] = positionals[..] else {
        return None;
    };
    Some(Plan {
        font,
        requests,
        glyph_facts,
        glyphs_only,
    })
}

/// One request, as the module docstring says.
#[derive(Debug, PartialEq, Eq)]
struct Request {
    text: String,
    features: Vec<String>,
    kern: bool,
    expects: Vec<String>,
}

const REQUEST_KEYS: [&str; 4] = ["text", "features", "kern", "expects"];

fn strings(value: &Value) -> Option<Vec<String>> {
    value
        .as_array()?
        .iter()
        .map(|item| item.as_str().map(str::to_owned))
        .collect()
}

/// Reads one request line, or says what it is not.
/// A request line's keys and values in the order the line gives them, a key given twice kept twice, which a `serde_json::Map` would fold into one.
struct Fields(Vec<(String, Value)>);

impl<'de> serde::Deserialize<'de> for Fields {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct FieldsVisitor;

        impl<'de> serde::de::Visitor<'de> for FieldsVisitor {
            type Value = Fields;

            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                formatter.write_str("a JSON object")
            }

            fn visit_map<A: serde::de::MapAccess<'de>>(
                self,
                mut map: A,
            ) -> Result<Fields, A::Error> {
                let mut fields = Vec::new();
                while let Some(field) = map.next_entry::<String, Value>()? {
                    fields.push(field);
                }
                Ok(Fields(fields))
            }
        }

        deserializer.deserialize_map(FieldsVisitor)
    }
}

fn read_request(line: &str) -> Result<Request, String> {
    let refuse =
        || "is not an object of exactly text, features, kern and expects, each once".to_owned();
    let Ok(Fields(fields)) = serde_json::from_str::<Fields>(line) else {
        return Err(refuse());
    };
    let mut object = serde_json::Map::new();
    for (key, value) in fields {
        if object.insert(key, value).is_some() {
            return Err(refuse());
        }
    }
    if object.len() != REQUEST_KEYS.len()
        || REQUEST_KEYS.iter().any(|key| !object.contains_key(*key))
    {
        return Err(refuse());
    }
    let (Some(text), Some(features), Some(kern), Some(expects)) = (
        object["text"].as_str(),
        strings(&object["features"]),
        object["kern"].as_bool(),
        strings(&object["expects"]),
    ) else {
        return Err(refuse());
    };
    if text.is_empty() {
        return Err("has an empty text".to_owned());
    }
    if let Some((index, feature)) = features
        .iter()
        .enumerate()
        .find(|(index, feature)| features[..*index].contains(feature))
    {
        return Err(format!(
            "names the feature {feature} twice, at {} and {index}",
            features
                .iter()
                .position(|other| other == feature)
                .unwrap_or(index)
        ));
    }
    if !kern && features.iter().any(|feature| feature == "kern") {
        return Err("turns kern on among its features and off with its kern key".to_owned());
    }
    if !kern && !expects.is_empty() {
        return Err(
            "turns kern off and gives candidates, whose check shapes with kern on".to_owned(),
        );
    }
    Ok(Request {
        text: text.to_owned(),
        features,
        kern,
        expects,
    })
}

fn stop_message(stop: Stop) -> String {
    match stop {
        Stop::Unknown(message) | Stop::Structural(message) | Stop::Refused(message) => message,
    }
}

fn facts_json(facts: Option<&GlyphFacts>) -> String {
    let empty = GlyphFacts::default();
    let facts = facts.unwrap_or(&empty);
    let traits: Vec<&String> = facts.traits.iter().collect();
    format!(
        "{{\"traits\":{},\"bitmap\":{},\"isolated\":{}}}",
        json_list(&traits),
        facts
            .bitmap
            .as_deref()
            .map_or_else(|| "null".to_owned(), json_string),
        facts.isolated
    )
}

/// Shapes and checks every request of `input` as the module docstring says, and returns the answer document and its newline.
pub fn check_texts(plan: &Plan<'_>, input: &str) -> Result<String, String> {
    let grammar = Grammar::embedded()?;
    let mut font = CheckFont::open(
        Path::new(plan.font),
        plan.glyph_facts.map(Path::new),
        !plan.glyphs_only,
    )?;
    let mut texts = Vec::new();
    let mut glyphs: Vec<u32> = Vec::new();
    let mut named: HashMap<String, usize> = HashMap::new();
    for (number, line) in (1usize..).zip(input.lines()) {
        let request = read_request(line).map_err(|error| format!("request {number} {error}"))?;
        let characters: Vec<char> = request.text.chars().collect();
        let shaped = font
            .shape(&characters, &request.features, !request.kern)
            .map_err(|stop| format!("request {number}: {}", stop_message(stop)))?;
        let junctions = font
            .junctions(&shaped, characters.len())
            .map_err(|error| format!("request {number}: {error}"))?;
        let mut matched = None;
        let mut failures = Vec::new();
        for (index, expect) in request.expects.iter().enumerate() {
            let candidate =
                |error: String| format!("request {number}, candidate {}: {error}", repr(expect));
            let parse = grammar.parse(expect).map_err(candidate)?;
            let run = PartitionedRun {
                run: Run {
                    font: RunFont::Senior,
                    text: request.text.clone(),
                    features: request.features.clone(),
                },
                tokens: parse.tokens,
                connections: parse.connections,
            };
            match check_run(&mut font, &run, expect) {
                Ok(None) => {
                    matched = Some(index);
                    break;
                }
                Ok(Some(failure)) => failures.push(failure),
                Err(stop) => return Err(candidate(stop_message(stop))),
            }
        }
        let mut names = Vec::with_capacity(shaped.ids.len());
        for id in &shaped.ids {
            let name = font.name(*id).to_owned();
            if !named.contains_key(&name) {
                named.insert(name.clone(), glyphs.len());
                glyphs.push(*id);
            }
            names.push(name);
        }
        let positions: Vec<String> = shaped
            .positions
            .iter()
            .map(|(x_offset, y_offset, x_advance)| format!("[{x_offset},{y_offset},{x_advance}]"))
            .collect();
        let clusters: Vec<String> = shaped.clusters.iter().map(u32::to_string).collect();
        texts.push(format!(
            "{{\"names\":{},\"clusters\":[{}],\"positions\":[{}],\"junctions\":{},\"match\":{},\"failures\":{}}}",
            json_list(&names),
            clusters.join(","),
            positions.join(","),
            json_list(&junctions),
            matched.map_or_else(|| "null".to_owned(), |index| index.to_string()),
            json_list(&failures)
        ));
    }
    let mut outlines: Vec<Vec<Segment>> = Vec::new();
    let mut entries = Vec::with_capacity(glyphs.len());
    for id in glyphs {
        let name = font.name(id).to_owned();
        let outline = font
            .outline(id)
            .map_err(|stop| format!("glyph {name}: {}", stop_message(stop)))?
            .to_vec();
        let number = outlines
            .iter()
            .position(|known| *known == outline)
            .unwrap_or_else(|| {
                outlines.push(outline);
                outlines.len() - 1
            });
        let parse = match GlyphName::parse(&name) {
            Ok(parsed) => parsed.json(),
            Err(error) => format!("{{\"error\":{}}}", json_string(&error)),
        };
        let facts = if font.has_sidecar() {
            facts_json(font.glyph_facts(&name))
        } else {
            "null".to_owned()
        };
        entries.push(format!(
            "{}:{{\"name\":{parse},\"facts\":{facts},\"outline\":{number}}}",
            json_string(&name)
        ));
    }
    Ok(format!(
        "{{\"format\":{},\"texts\":[{}],\"glyphs\":{{{}}}}}\n",
        json_string(TEXT_ANSWER_FORMAT),
        texts.join(","),
        entries.join(",")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    #[test]
    fn a_check_names_its_font_and_its_requests() {
        let line = words(&[
            "Senior.otf",
            "-",
            "--glyph-facts=facts.json",
            "--glyphs-only",
        ]);
        assert_eq!(
            plan(&line),
            Some(Plan {
                font: "Senior.otf",
                requests: "-",
                glyph_facts: Some("facts.json"),
                glyphs_only: true,
            })
        );
        for wrong in [
            &["Senior.otf"][..],
            &["Senior.otf", "-", "extra"],
            &["Senior.otf", "-", "--glyph-facts="],
            &["Senior.otf", "-", "--glyph-facts=a", "--glyph-facts=b"],
            &["Senior.otf", "-", "--glyphs-only", "--glyphs-only"],
            &["Senior.otf", "-", "--junior=J.otf"],
        ] {
            assert!(plan(&words(wrong)).is_none(), "{wrong:?}");
        }
    }

    #[test]
    fn a_request_holds_exactly_its_four_keys() {
        assert_eq!(
            read_request(
                r#"{"text": "ab", "features": ["ss03"], "kern": true, "expects": ["·Pea"]}"#
            ),
            Ok(Request {
                text: "ab".to_owned(),
                features: vec!["ss03".to_owned()],
                kern: true,
                expects: vec!["·Pea".to_owned()],
            })
        );
        let refused = "is not an object of exactly text, features, kern and expects, each once";
        for line in [
            r#"{"text": "ab", "features": [], "kern": true}"#,
            r#"{"text": "ab", "features": [], "kern": true, "expects": [], "more": 1}"#,
            r#"{"text": "ab", "features": "ss03", "kern": true, "expects": []}"#,
            r#"{"text": "ab", "features": [], "kern": 0, "expects": []}"#,
            r#"{"text": 1, "features": [], "kern": true, "expects": []}"#,
            r#"{"text": "ab", "features": [], "kern": true, "expects": [], "text": "cd"}"#,
            r#"["ab"]"#,
            "ab",
        ] {
            assert_eq!(read_request(line), Err(refused.to_owned()), "{line}");
        }
        assert_eq!(
            read_request(r#"{"text": "", "features": [], "kern": true, "expects": []}"#),
            Err("has an empty text".to_owned())
        );
        assert_eq!(
            read_request(
                r#"{"text": "a", "features": ["ss03", "ss05", "ss03"], "kern": true, "expects": []}"#
            ),
            Err("names the feature ss03 twice, at 0 and 2".to_owned())
        );
        assert!(
            read_request(r#"{"text": "a", "features": [], "kern": false, "expects": []}"#).is_ok()
        );
        assert_eq!(
            read_request(r#"{"text": "a", "features": ["kern"], "kern": false, "expects": []}"#),
            Err("turns kern on among its features and off with its kern key".to_owned())
        );
        assert_eq!(
            read_request(r#"{"text": "a", "features": [], "kern": false, "expects": ["·Pea"]}"#),
            Err("turns kern off and gives candidates, whose check shapes with kern on".to_owned())
        );
    }
}
