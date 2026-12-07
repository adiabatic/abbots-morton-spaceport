//! The pin checker's subcommands over the pin pages and the glyph names, which `engine/tools/pins_exec.py` runs and decodes: `check-pins`, which collects the pins of the pin pages ([`crate::pins`]) and checks each against the fonts it is given ([`crate::pin_check`]), its expect strings read with the grammar ([`crate::expect`]); and `parse-glyph-names`, which parses glyph names as the checker reads them ([`GlyphName::parse`]). The checker's shaping of texts outside the pages is [`crate::check_texts`]'s. Each answers one JSON document on one line.
//!
//! `ams-sweep check-pins <root> [--pages=a,b] [--senior=<font>] [--glyph-facts=<facts>] [--glyphs-only] [--junior=<font>] [--skip-reason=<font>:<reason>]…` reads each page (by default [`crate::pins::PIN_PAGES`]) under `<root>`, a page's name in the answer and in each pin's `page:line` being the name it was given by. A Senior run shapes with `--senior=`, its joins read from the font's `curs` lookups unless `--glyphs-only` holds it to glyph identity, and its traits, bitmaps and isolated glyphs from the sidecar `--glyph-facts=` names; a Junior run shapes with `--junior=`, checked for glyph identity only. A run of a font not given is skipped, with the reason `--skip-reason=` gives that font (`senior` or `junior`), or `no <font> font`. The answer is [`PIN_ANSWER_FORMAT`]'s document, `{"format": …, "pins": [pin, …]}`, one entry a pin in page order and document order:
//!
//! - `page`, `line`, `text`, `expect`: where the pin is, its whole text and its expect string.
//! - `features`: the features its own `data-stylistic-set` turns on, in order.
//! - `runs`: its runs, each `{"font": "senior"|"junior", "text": …, "features": […]}`, the features those its descendants turn on, before the pin's own are added.
//! - `pending`: its pending reason, or null.
//! - `status`: [`crate::pin_check::Status`]'s name: `pass`, `fail`, `pending` (a pending pin that fails), `pending-passes`, `invalid` (a modifier outside the vocabulary, or an expect string that does not fit its text, pending or not), or `error` (a shaping the checker refuses).
//! - `errors`, `vocabulary`: the failures and the vocabulary or structural faults, each a message [`crate::pin_check`] gives; an `error` pin's one message is in `errors`, with no vocabulary, no checked runs and no skipped runs.
//! - `checked_runs`, `skipped_runs`: how many runs it checked, and a line for each run it skipped.
//!
//! `ams-sweep parse-glyph-names <names>` reads a file, or standard input for `-`, each line one glyph name as a JSON string, and answers [`GLYPH_NAME_ANSWER_FORMAT`]'s document, `{"format": …, "names": [name, …]}`, one entry a line: the parse's object ([`GlyphName::json`]), or `{"error": …}` with the parser's message for a rune glyph's name that fits neither of its forms.
//!
//! A line of `parse-glyph-names`' input that is not one JSON string exits 1, naming the line. Every string of an answer is written with every character past ASCII escaped as `\uXXXX`, one past the Basic Multilingual Plane as its surrogate pair. Nothing fans out: one thread does the work, so no subcommand here has a width to set.

use std::path::Path;

use ams_kernel::emit::json_string;
use serde_json::Value;

use crate::expect::Grammar;
use crate::pin_check::{CheckFont, Fonts, GlyphName, check_pin, json_list};
use crate::pins::{PIN_PAGES, RunFont, read_pins};

/// The `format` of a `check-pins` answer.
pub const PIN_ANSWER_FORMAT: &str = "ams-pin-answer/1";

/// The `format` of a `parse-glyph-names` answer.
pub const GLYPH_NAME_ANSWER_FORMAT: &str = "ams-glyph-name-answer/1";

/// What `check-pins` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub root: &'a str,
    pub pages: Vec<&'a str>,
    pub senior: Option<&'a str>,
    pub glyph_facts: Option<&'a str>,
    pub glyphs_only: bool,
    pub junior: Option<&'a str>,
    pub skip_reasons: Vec<(RunFont, &'a str)>,
}

fn run_font(name: &str) -> Option<RunFont> {
    match name {
        "senior" => Some(RunFont::Senior),
        "junior" => Some(RunFont::Junior),
        _ => None,
    }
}

/// Reads `check-pins`' arguments, returning `None` on a usage error: one positional, each flag at most once (`--skip-reason=` at most once a font), no empty value or page name, and `--glyph-facts=` and `--glyphs-only` only beside `--senior=`.
pub fn plan(rest: &[String]) -> Option<Plan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut pages: Option<Vec<&str>> = None;
    let mut senior: Option<&str> = None;
    let mut glyph_facts: Option<&str> = None;
    let mut glyphs_only = false;
    let mut junior: Option<&str> = None;
    let mut skip_reasons: Vec<(RunFont, &str)> = Vec::new();
    for argument in rest {
        if let Some(value) = argument.strip_prefix("--pages=") {
            if value.is_empty() || value.split(',').any(str::is_empty) || pages.is_some() {
                return None;
            }
            pages = Some(value.split(',').collect());
        } else if let Some(value) = argument.strip_prefix("--senior=") {
            if value.is_empty() || senior.replace(value).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--glyph-facts=") {
            if value.is_empty() || glyph_facts.replace(value).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--junior=") {
            if value.is_empty() || junior.replace(value).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--skip-reason=") {
            let (font, reason) = value.split_once(':')?;
            let font = run_font(font)?;
            if reason.is_empty() || skip_reasons.iter().any(|(given, _)| *given == font) {
                return None;
            }
            skip_reasons.push((font, reason));
        } else if argument == "--glyphs-only" && !glyphs_only {
            glyphs_only = true;
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [root] = positionals[..] else {
        return None;
    };
    if senior.is_none() && (glyph_facts.is_some() || glyphs_only) {
        return None;
    }
    Some(Plan {
        root,
        pages: pages.unwrap_or_else(|| PIN_PAGES.to_vec()),
        senior,
        glyph_facts,
        glyphs_only,
        junior,
        skip_reasons,
    })
}

/// Collects and checks every pin as `plan` asks, and returns the answer document and its newline.
pub fn check_pins(plan: &Plan<'_>) -> Result<String, String> {
    let grammar = Grammar::embedded()?;
    let mut fonts = Fonts {
        senior: plan
            .senior
            .map(|path| {
                CheckFont::open(
                    Path::new(path),
                    plan.glyph_facts.map(Path::new),
                    !plan.glyphs_only,
                )
            })
            .transpose()?,
        junior: plan
            .junior
            .map(|path| CheckFont::open(Path::new(path), None, false))
            .transpose()?,
        skip_reasons: plan
            .skip_reasons
            .iter()
            .map(|(font, reason)| (*font, (*reason).to_owned()))
            .collect(),
    };
    let pages: Vec<String> = plan.pages.iter().map(|page| (*page).to_owned()).collect();
    let pins = read_pins(Path::new(plan.root), &pages)?;
    let mut entries = Vec::with_capacity(pins.len());
    for pin in &pins {
        let outcome = check_pin(&grammar, &mut fonts, pin);
        let runs: Vec<String> = pin
            .runs
            .iter()
            .map(|run| {
                format!(
                    "{{\"font\":{},\"text\":{},\"features\":{}}}",
                    json_string(run.font.name()),
                    json_string(&run.text),
                    json_list(&run.features)
                )
            })
            .collect();
        entries.push(format!(
            "{{\"page\":{},\"line\":{},\"text\":{},\"expect\":{},\"features\":{},\"runs\":[{}],\"pending\":{},\"status\":{},\"errors\":{},\"vocabulary\":{},\"checked_runs\":{},\"skipped_runs\":{}}}",
            json_string(&pin.page),
            pin.line,
            json_string(&pin.text),
            json_string(&pin.expect),
            json_list(&pin.features),
            runs.join(","),
            pin.pending.as_deref().map_or_else(|| "null".to_owned(), json_string),
            json_string(outcome.status(pin).name()),
            json_list(&outcome.errors),
            json_list(&outcome.vocabulary),
            outcome.checked_runs,
            json_list(&outcome.skipped_runs),
        ));
    }
    Ok(format!(
        "{{\"format\":{},\"pins\":[{}]}}\n",
        json_string(PIN_ANSWER_FORMAT),
        entries.join(",")
    ))
}

/// Each line of `input` as the JSON string it holds; a line that is not one is an error naming it.
fn json_lines(input: &str) -> Result<Vec<String>, String> {
    let mut strings = Vec::new();
    for (number, line) in (1usize..).zip(input.lines()) {
        let Ok(Value::String(string)) = serde_json::from_str::<Value>(line) else {
            return Err(format!("line {number} is not one JSON string"));
        };
        strings.push(string);
    }
    Ok(strings)
}

/// Parses each line of `input`, a glyph name as a JSON string, and returns the answer document and its newline. A line that is not a JSON string is an error naming it.
pub fn parse_glyph_names(input: &str) -> Result<String, String> {
    let entries: Vec<String> = json_lines(input)?
        .iter()
        .map(|name| match GlyphName::parse(name) {
            Ok(parsed) => parsed.json(),
            Err(error) => format!("{{\"error\":{}}}", json_string(&error)),
        })
        .collect();
    Ok(format!(
        "{{\"format\":{},\"names\":[{}]}}\n",
        json_string(GLYPH_NAME_ANSWER_FORMAT),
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
    fn a_check_names_its_root_and_its_fonts() {
        let line = words(&[
            "--senior=Senior.otf",
            "--glyph-facts=facts.json",
            "/repo",
            "--junior=Junior.otf",
            "--skip-reason=junior:not built here",
            "--pages=a.html,b.html",
        ]);
        let plan = plan(&line).expect("a whole command line");
        assert_eq!(plan.root, "/repo");
        assert_eq!(plan.pages, ["a.html", "b.html"]);
        assert_eq!(
            (plan.senior, plan.glyph_facts, plan.junior),
            (Some("Senior.otf"), Some("facts.json"), Some("Junior.otf"))
        );
        assert_eq!(plan.skip_reasons, [(RunFont::Junior, "not built here")]);
        let bare = words(&["/repo"]);
        let bare = super::plan(&bare).expect("a root alone");
        assert_eq!(bare.pages, PIN_PAGES);
        assert!(bare.senior.is_none() && !bare.glyphs_only);
    }

    #[test]
    fn a_malformed_check_is_refused() {
        let base = ["/repo", "--senior=S.otf"];
        assert!(plan(&words(&base)).is_some());
        assert!(plan(&words(&base[1..])).is_none());
        for stray in [
            "/other",
            "--senior=T.otf",
            "--pages=",
            "--pages=a.html,,b.html",
            "--junior=",
            "--skip-reason=mono:why",
            "--skip-reason=junior:",
            "--skip-reason=junior",
            "--no-kern",
        ] {
            let mut line = words(&base);
            line.push(stray.to_owned());
            assert!(plan(&line).is_none(), "{stray}");
        }
        let mut twice = words(&base);
        twice.extend(words(&["--glyphs-only", "--glyphs-only"]));
        assert!(plan(&twice).is_none());
        assert!(plan(&words(&["/repo", "--glyph-facts=f.json"])).is_none());
        assert!(plan(&words(&["/repo", "--glyphs-only"])).is_none());
        let mut reasons = words(&base);
        reasons.extend(words(&["--skip-reason=junior:a", "--skip-reason=junior:b"]));
        assert!(plan(&reasons).is_none());
    }

    #[test]
    fn glyph_names_parse_one_a_line() {
        let answer = parse_glyph_names(
            "\"qsTea.full.en-y0.ex-y5.ex-con-2.ss06\"\n\"qsTea.ss03_ss05.noentry\"\n\"qsTea.ss03.half\"\n\"uni200C\"\n",
        )
        .expect("four JSON strings");
        let document: Value = serde_json::from_str(&answer).expect("the answer is JSON");
        assert_eq!(document["format"], GLYPH_NAME_ANSWER_FORMAT);
        assert_eq!(
            document["names"][0],
            serde_json::json!({"base": "qsTea", "stance": "full", "entry": 0, "exit": 5, "adjustments": ["ex-con-2"], "features": ["ss06"], "locked": false})
        );
        assert_eq!(
            document["names"][1],
            serde_json::json!({"base": "qsTea", "stance": null, "entry": null, "exit": null, "adjustments": [], "features": ["ss03", "ss05"], "locked": true})
        );
        assert_eq!(
            document["names"][2]["error"],
            "'qsTea.ss03.half' is a raw glyph's copy with parts after its sets and lock"
        );
        assert_eq!(document["names"][3]["base"], "uni200C");
        assert_eq!(
            parse_glyph_names("qsTea\n"),
            Err("line 1 is not one JSON string".to_owned())
        );
    }
}
