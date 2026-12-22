//! `ams-build ligature-outgoing`: the check that each ligature stance keeps the outgoing joins of the trailing component's stance it maps to, as `run_build.run_ligature_outgoing` runs it before a build's tables. The settling is the kernel's (`ams-kernel ligature-outgoing`, `engine/kernel-rs/src/ligature_outgoing.rs`); this module reads the mappings from the rune files, picks the configurations, and turns the kernel's answer into a count or a refusal, as `engine/pipeline/ligature_outgoing_check.py` does. `engine/tools/table_gates_parity.py` holds it to that module.
//!
//! # The request
//!
//! `ams-build ligature-outgoing <request> [--settle-answers=<path>] [--timings]` reads one JSON object, [`FORMAT`], at a path that may be a pipe the caller hands the binary, holding exactly these fields:
//!
//! - `kernel`, `relink_lock` and `spec`: as in a table build's request ([`crate::table_build`]).
//! - `runes`: the directory of the rune files. Only the ligatures' own are read, `<rune>.yaml`, through the spec loader's YAML reader ([`ams_spec::lines::read`]), since the dump carries the outcome of the inheritance and not the declaration.
//! - `configs`: the configurations to choose from (`conform.ACCEPTANCE_CONFIGS`), in the order the check visits them.
//! - `threads`: how many units, a mapping under a configuration, the kernel checks at once; `modes`, the settlement flags.
//! - `seconds`: `{"kernel", "relink", "grace"}` ([`Limits`]).
//!
//! `--settle-answers=` names a document of canned answers the kernel reads instead of settling (`kernel_io.outgoing_answers_json`), which is how a test hands it a stand-in settler.
//!
//! # The check
//!
//! Each stance of each ligature is a mapping, in the spec's rune and stance order ([`mappings`]), but one whose `outgoing:` declares a blanket `exception`, which must give its reason and stand alone, as the rune schema has it. A configuration is visited unless the spec does not register one of its features or one is cosmetic, which settles as the configuration without it does; one under the isolated overlay forms no ligature, and is answered apart ([`checked_configurations`]).
//!
//! An answer passes when it counts the mappings that were sent, and for each of them under each configuration every window the check is of ([`windows_each`]). A spec with no mapping passes with both counts 0; a run left with no configuration to visit is refused.
//!
//! # The answer
//!
//! With `--timings`, `[phase] ligature_outgoing` and, after a check that passes, `[t] ligature_outgoing <secs>s mappings=<n> windows=<n> rss_gb=<peak>` go to stderr. Stdout is one line of compact JSON, `{"format": "ams-ligature-outgoing/1", …}` ([`ANSWER_FORMAT`]):
//!
//! - `refused`: null, or `{"class", "bucket", "message"}`: `LigatureOutgoingError` for the first window whose junctions differ, with a null bucket ([`mismatch_message`]), or `SettleError` for the first the engine refuses with anything but `E-UNREACHABLE`, with the engine's bucket ([`refusal_message`]);
//! - `mappings` and `windows`, null for a refusal; `configurations` and `overlay_configurations`, the ones visited and the ones answered apart;
//! - `lines`: the `[t]` line; `kernel` and `driver`: the two processes' peaks.
//!
//! A refusal exits 0. A usage mistake exits 2 with the usage, and everything else 1 with `ams-build: ` and a message on stderr and nothing on stdout. A stop signal kills and reaps the kernel and exits with 128 and the signal's number, whatever failed after it ([`Watch::verdict`]). The one thing an exit other than 0 may leave on stdout is the beginning of an answer whose reader stopped taking it, with no newline at its end, since what a pipe has taken cannot be taken back: the exit status says whether there is an answer.

use std::path::Path;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Instant;

use ams_kernel::index::SpecIndex;
use ams_kernel::ligature_outgoing;
use ams_kernel::model::{Spec, Sym};
use ams_spec::pyvalue::{Dict, Value as Yaml};
use serde_json::{Map, Value};

use crate::pyjson::{Json, compact};
use crate::table_build::ask::{self, Input, Question};
use crate::table_build::request::{
    Limits, MOST_THREADS, configs, count, document, kernel_path, object, path, seconds,
    settlement_flags, unique_json,
};
use crate::table_build::watch::{self, Failure, Watch};
use crate::table_build::{self, Lines, Peaks, REQUEST_LIMIT};

pub const FORMAT: &str = "ams-ligature-outgoing-request/1";
pub const ANSWER_FORMAT: &str = "ams-ligature-outgoing/1";
/// The format of the kernel's own request (`kernel_io.OUTGOING_REQUEST_FORMAT`).
const KERNEL_FORMAT: &str = "ams-outgoing-request/1";
const VERB: &str = "ligature-outgoing";
const FIELDS: &[&str] = &[
    "format",
    "kernel",
    "relink_lock",
    "spec",
    "runes",
    "configs",
    "threads",
    "modes",
    "seconds",
];
/// The fields that say where a mismatch or a refusal fell (`kernel_exec.OUTGOING_LOCATION_KEYS`), then each one's own.
const MISMATCH_FIELDS: &[&str] = &[
    "ligature",
    "stance",
    "source",
    "source_stance",
    "config",
    "left",
    "right",
    "expected",
    "actual",
];
const REFUSAL_FIELDS: &[&str] = &[
    "ligature",
    "stance",
    "source",
    "source_stance",
    "config",
    "left",
    "right",
    "projection",
    "bucket",
    "message",
];

/// One parsed request.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub kernel: String,
    pub relink_lock: String,
    pub spec: String,
    pub runes: String,
    pub configs: Vec<String>,
    pub threads: u64,
    pub modes: Vec<String>,
    pub limits: Limits,
}

/// Parses one request.
pub fn parse(input: &[u8]) -> Result<Request, String> {
    let top = document(input, FORMAT, FIELDS)?;
    let limits = object(&top["seconds"], "seconds", &["kernel", "relink", "grace"])?;
    Ok(Request {
        kernel: kernel_path(&top["kernel"])?,
        relink_lock: path(&top["relink_lock"], "relink_lock")?,
        spec: path(&top["spec"], "spec")?,
        runes: path(&top["runes"], "runes")?,
        configs: configs(&top["configs"], "configs")?,
        threads: count(&top["threads"], "threads", 1, MOST_THREADS)?,
        modes: settlement_flags(&top["modes"])?,
        limits: Limits {
            kernel: seconds(&limits["kernel"], "seconds.kernel")?,
            relink: seconds(&limits["relink"], "seconds.relink")?,
            grace: seconds(&limits["grace"], "seconds.grace")?,
        },
    })
}

/// What the command line asks for.
#[derive(Debug, PartialEq, Eq)]
struct Asked<'a> {
    request: &'a str,
    answers: Option<&'a str>,
    timings: bool,
}

/// Reads the arguments, or returns the line that names the mistake, if one does.
fn asked(rest: &[String]) -> Result<Asked<'_>, Option<String>> {
    let (mut timings, mut answers) = (false, None);
    let mut positionals = Vec::new();
    for argument in rest {
        if argument == "--timings" {
            timings = true;
        } else if let Some(path) = argument.strip_prefix("--settle-answers=") {
            if path.is_empty() || answers.replace(path).is_some() {
                return Err(Some("--settle-answers= names one path, once".to_owned()));
            }
        } else if argument.starts_with('-') {
            return Err(Some(format!("unknown flag {argument}")));
        } else {
            positionals.push(argument.as_str());
        }
    }
    match positionals.as_slice() {
        [request] => Ok(Asked {
            request,
            answers,
            timings,
        }),
        _ => Err(None),
    }
}

/// Runs the command line and returns the exit status, or, for a usage mistake, the line that names it, if one does, before anything runs.
pub fn main(rest: &[String]) -> Result<ExitCode, Option<String>> {
    let asked = asked(rest)?;
    Ok(table_build::watched(|watch| run_command(&asked, watch)))
}

fn run_command(asked: &Asked<'_>, watch: &Arc<Watch>) -> Result<(), Failure> {
    let (text, _) = watch::read_input("the request", asked.request, REQUEST_LIMIT)?;
    let request = parse(&text).map_err(|error| format!("{}: {error}", asked.request))?;
    let grace = request.limits.grace;
    watch.set_grace(grace);
    let (spec, _) = watch::read_input("the spec dump", &request.spec, grace)?;
    let answers = asked
        .answers
        .map(|path| watch::read_input("the canned answers", path, grace))
        .transpose()?
        .map(|(bytes, _)| bytes);
    let lines = Lines {
        timings: asked.timings,
        limit: grace,
    };
    watch.begin()?;
    let checked = check(&request, &spec, answers.as_deref(), &lines, watch)?;
    watch.proceed(true)?;
    table_build::write_answer(&checked.json(), grace)
}

/// One ligature stance's `outgoing:` declaration, as its rune file states it (`kernel_io.OutgoingMapping`).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Mapping {
    pub ligature: String,
    pub stance: String,
    /// The trailing component's stance it names, or `None` where it names none.
    pub source: Option<String>,
    pub exceptions: Vec<String>,
    pub replacements: Vec<(String, String)>,
}

/// `value`'s keys with their values, in order; every key must be a string.
fn members<'y>(value: &'y Yaml, what: &str) -> Result<Vec<(&'y str, &'y Yaml)>, String> {
    let mapping: &Dict = value
        .as_dict()
        .ok_or_else(|| format!("{what} is of the type {}, not a mapping", value.type_name()))?;
    mapping
        .iter()
        .map(|(key, value)| {
            let key = key
                .as_str()
                .ok_or_else(|| format!("{what} has the key {}, not a string", key.repr()))?;
            Ok((key, value))
        })
        .collect()
}

fn member<'y>(value: &'y Yaml, key: &str, what: &str) -> Result<Option<&'y Yaml>, String> {
    Ok(members(value, what)?
        .into_iter()
        .find_map(|(held, value)| (held == key).then_some(value)))
}

/// What the rune file `document` declares of `ligature`'s stance `stance`, or `None` for a blanket exception.
fn declared(document: &Yaml, ligature: &str, stance: &str) -> Result<Option<Mapping>, String> {
    let what = format!("stances.{stance}");
    let stances = member(document, "stances", "the document")?.ok_or("it has no stances")?;
    let held = member(stances, stance, "stances")?.ok_or_else(|| format!("it has no {what}"))?;
    let mut mapping = Mapping {
        ligature: ligature.to_owned(),
        stance: stance.to_owned(),
        ..Mapping::default()
    };
    let Some(declaration) = member(held, "outgoing", &what)? else {
        return Ok(Some(mapping));
    };
    let what = format!("{what}.outgoing");
    let fields = members(declaration, &what)?;
    if let Some((_, reason)) = fields.iter().find(|(key, _)| *key == "exception") {
        // The spec loader's rule for the reason (`ams_spec::resolve`).
        if reason
            .as_str()
            .is_none_or(|reason| ams_spec::pyvalue::strip(reason).is_empty())
        {
            return Err(format!(
                "{what}.exception gives no reason, and only a reason leaves the stance unchecked"
            ));
        }
        if let Some((other, _)) = fields.iter().find(|(key, _)| *key != "exception") {
            return Err(format!(
                "{what} declares {other} beside an exception, which stands alone"
            ));
        }
        return Ok(None);
    }
    for (key, value) in fields {
        let what = format!("{what}.{key}");
        match key {
            "stance" => {
                mapping.source = match value {
                    Yaml::None => None,
                    value => Some(
                        value
                            .as_str()
                            .ok_or_else(|| {
                                format!("{what} is of the type {}, not a string", value.type_name())
                            })?
                            .to_owned(),
                    ),
                };
            }
            "exceptions" => {
                let listed = members(value, &what)?;
                mapping.exceptions = listed.into_iter().map(|(key, _)| key.to_owned()).collect();
            }
            "replacements" => {
                for (key, value) in members(value, &what)? {
                    let local = value.as_str().ok_or_else(|| {
                        format!(
                            "{what}.{key} is of the type {}, not a string",
                            value.type_name()
                        )
                    })?;
                    mapping
                        .replacements
                        .push((key.to_owned(), local.to_owned()));
                }
            }
            _ => return Err(format!("{what} is no field of an outgoing declaration")),
        }
    }
    Ok(Some(mapping))
}

/// `ligature_outgoing_check.outgoing_mappings`: every ligature stance of `spec` but the ones a blanket exception leaves out, in its rune and stance order, each declaration read from the rune file `file` returns the text of, by the rune's name; an error of a file names it as `named` does.
pub fn mappings(
    spec: &Spec,
    named: impl Fn(&str) -> String,
    file: impl Fn(&str) -> Result<String, String>,
) -> Result<Vec<Mapping>, String> {
    let text = |symbol| spec.symbols.resolve(symbol);
    let mut mapped = Vec::new();
    for (name, rune) in &spec.root.runes {
        if rune.sequence.as_ref().is_none_or(Vec::is_empty) {
            continue;
        }
        let name = text(*name);
        let at = |error: String| format!("{}: {error}", named(name));
        let read = ams_spec::lines::read(&file(name).map_err(at)?).map_err(|error| {
            let line = error
                .line
                .map_or_else(String::new, |line| format!("line {line}: "));
            at(format!("{line}{error}"))
        })?;
        if let Some((key, error)) = read.key_errors.first() {
            return Err(at(format!("{key}: {error}")));
        }
        for (stance, _) in &rune.stances {
            mapped.extend(declared(&read.data, name, text(*stance)).map_err(at)?);
        }
    }
    Ok(mapped)
}

/// `ligature_outgoing_check.checked_configurations`: of `configs`, in order, the ones the check visits and the ones the isolated overlay keeps from it.
pub fn checked_configurations(spec: &Spec, configs: &[String]) -> (Vec<String>, Vec<String>) {
    let text = |symbol| spec.symbols.resolve(symbol);
    let overlay = |feature: &str| {
        spec.root
            .registry
            .features
            .iter()
            .find(|(name, _)| text(*name) == feature)
            .map(|(_, info)| info.overlay.map(text))
    };
    let (mut visited, mut overlaid) = (Vec::new(), Vec::new());
    for config in configs {
        let features = config.split('+').filter(|_| config != "default");
        let Some(overlays) = features.map(overlay).collect::<Option<Vec<_>>>() else {
            continue;
        };
        if overlays.contains(&Some("cosmetic")) {
            continue;
        }
        if overlays.contains(&Some("isolated")) {
            overlaid.push(config.clone());
        } else {
            visited.push(config.clone());
        }
    }
    (visited, overlaid)
}

/// The kernel's request (`kernel_io.outgoing_request_json`), a line.
fn kernel_request(mapped: &[Mapping], configs: &[String]) -> String {
    let strs = |texts: &[String]| Json::strs(texts.iter().map(String::as_str));
    let mappings = mapped
        .iter()
        .map(|mapping| {
            let replacements = mapping.replacements.iter();
            Json::Object(vec![
                ("ligature".to_owned(), Json::str(&mapping.ligature)),
                ("stance".to_owned(), Json::str(&mapping.stance)),
                (
                    "source".to_owned(),
                    Json::optional_str(mapping.source.as_deref()),
                ),
                ("exceptions".to_owned(), strs(&mapping.exceptions)),
                (
                    "replacements".to_owned(),
                    Json::Object(
                        replacements
                            .map(|(source, local)| (source.clone(), Json::str(local)))
                            .collect(),
                    ),
                ),
            ])
        })
        .collect();
    let document = Json::Object(vec![
        ("format".to_owned(), Json::str(KERNEL_FORMAT)),
        ("configs".to_owned(), strs(configs)),
        ("mappings".to_owned(), Json::List(mappings)),
    ]);
    compact(&document) + "\n"
}

/// What the check found of one window: the exception `ligature_outgoing_check` raises for it, its engine's bucket and its message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Refused {
    pub class: &'static str,
    pub bucket: Option<String>,
    pub message: String,
}

/// Where a mismatch or a refusal fell.
struct Located<'v> {
    ligature: &'v str,
    stance: &'v str,
    source: &'v str,
    source_stance: &'v str,
    config: &'v str,
    window: String,
}

/// The location `row` holds, which must name a mapping that was sent and a configuration that was asked for; `None` for any other.
fn located<'v>(
    row: &'v Map<String, Value>,
    mapped: &[Mapping],
    configs: &[String],
) -> Option<Located<'v>> {
    let name = |key: &str| row[key].as_str();
    let right: Vec<&str> = row["right"]
        .as_array()?
        .iter()
        .map(Value::as_str)
        .collect::<Option<_>>()?;
    let found = Located {
        ligature: name("ligature")?,
        stance: name("stance")?,
        source: name("source")?,
        source_stance: name("source_stance")?,
        config: name("config")?,
        window: format!("left={}, right=[{}]", name("left")?, right.join(" ")),
    };
    let sent = mapped.iter().any(|mapping| {
        mapping.ligature == found.ligature
            && mapping.stance == found.stance
            && mapping
                .source
                .as_deref()
                .is_none_or(|source| source == found.source_stance)
    });
    let asked = configs.iter().any(|config| config == found.config);
    (right.len() == 4 && sent && asked).then_some(found)
}

/// `ligature_outgoing_check.mismatch_message`: a lost yield where the source does not join, a lost junction where the ligature does not, a moved junction where both join at different heights.
fn mismatch_message(at: &Located<'_>, expected: Option<&str>, actual: Option<&str>) -> String {
    let kind = match (expected, actual) {
        (None, _) => "lost outgoing yield".to_owned(),
        (Some(expected), None) => format!("lost {expected} junction"),
        (Some(expected), Some(actual)) => format!("moved {expected} junction to {actual}"),
    };
    format!(
        "{}.stances.{}.outgoing: {kind} from {}.{} under {}; {}",
        at.ligature, at.stance, at.source, at.source_stance, at.config, at.window
    )
}

/// `ligature_outgoing_check.refusal_message`: which settlement refused, the ligature as authored or with its source's stroke, then the engine's message unchanged.
fn refusal_message(at: &Located<'_>, authored: bool, message: &str) -> String {
    let settlement = if authored {
        "as authored".to_owned()
    } else {
        format!("with {}.{}'s outgoing stroke", at.source, at.source_stance)
    };
    format!(
        "{}.stances.{}.outgoing: refused {settlement} under {}; {}: {message}",
        at.ligature, at.stance, at.config, at.window
    )
}

/// The members of the one-member object `answer` at `key`, exactly `fields`.
fn wrapped<'v>(answer: &'v Value, key: &str, fields: &[&str]) -> Option<&'v Map<String, Value>> {
    let outer = answer.as_object().filter(|outer| outer.len() == 1)?;
    let row = outer.get(key)?.as_object()?;
    (row.len() == fields.len() && fields.iter().all(|field| row.contains_key(*field)))
        .then_some(row)
}

/// How many windows the check is of for one mapping under one configuration: each of `ams_kernel::ligature_outgoing`'s right-hand windows after each of its boundaries.
fn windows_each(index: &SpecIndex) -> Result<usize, String> {
    let letters: Vec<Sym> = index.runes().iter().map(|(name, _)| *name).collect();
    let rights = ligature_outgoing::right_windows(index, &letters)?;
    Ok(rights.len() * ligature_outgoing::BOUNDARIES.len())
}

/// The kernel's answer: its counts of mappings and windows, or what it found. `each` is [`windows_each`].
fn decoded(
    stdout: &str,
    mapped: &[Mapping],
    configs: &[String],
    each: usize,
) -> Result<Result<(usize, usize), Refused>, String> {
    let line = stdout
        .strip_suffix('\n')
        .filter(|line| !line.contains('\n'))
        .ok_or_else(|| format!("{VERB} answered other than one line"))?;
    let answer = unique_json(line.as_bytes())
        .map_err(|error| format!("the kernel's {VERB} answer is not JSON: {error}"))?;
    let stray = || {
        let opening: String = line.chars().take(200).collect();
        format!(
            "{VERB} answered {opening:?} where one {{mappings, windows}}, {{mismatch}} or {{refusal}} line over the mappings and the configurations sent was asked for"
        )
    };
    if let Some(row) = wrapped(&answer, "mismatch", MISMATCH_FIELDS) {
        let height = |key: &str| match &row[key] {
            Value::Null => Some(None),
            Value::String(height) => Some(Some(height.as_str())),
            _ => None,
        };
        let (Some(at), Some(expected), Some(actual)) = (
            located(row, mapped, configs),
            height("expected"),
            height("actual"),
        ) else {
            return Err(stray());
        };
        if expected == actual {
            return Err(stray());
        }
        return Ok(Err(Refused {
            class: "LigatureOutgoingError",
            bucket: None,
            message: mismatch_message(&at, expected, actual),
        }));
    }
    if let Some(row) = wrapped(&answer, "refusal", REFUSAL_FIELDS) {
        let (Some(at), Some(projection @ ("actual" | "expected")), Some(bucket), Some(message)) = (
            located(row, mapped, configs),
            row["projection"].as_str(),
            row["bucket"].as_str(),
            row["message"].as_str(),
        ) else {
            return Err(stray());
        };
        return Ok(Err(Refused {
            class: "SettleError",
            bucket: Some(bucket.to_owned()),
            message: refusal_message(&at, projection == "actual", message),
        }));
    }
    let counts = answer.as_object().filter(|counts| counts.len() == 2);
    let count = |key: &str| counts?.get(key)?.as_u64();
    let (Some(counted), Some(windows)) = (count("mappings"), count("windows")) else {
        return Err(stray());
    };
    let sent = mapped.len() as u64;
    if counted != sent {
        return Err(format!(
            "{VERB} counted {counted} mappings where {sent} were sent"
        ));
    }
    let wanted = mapped
        .len()
        .checked_mul(configs.len())
        .and_then(|units| units.checked_mul(each))
        .filter(|wanted| i64::try_from(*wanted).is_ok())
        .ok_or_else(|| format!("{VERB}'s windows are past every count an answer holds"))?;
    if windows != wanted as u64 {
        return Err(format!(
            "{VERB} counted {windows} windows over {sent} mappings under {} configurations, which have {wanted}",
            configs.len()
        ));
    }
    Ok(Ok((mapped.len(), wanted)))
}

/// What a check came to, as the module docstring's **The answer** gives it.
#[derive(Debug, PartialEq, Eq)]
pub struct Checked {
    /// The counts of mappings and windows, or what was found.
    pub outcome: Result<(usize, usize), Refused>,
    pub configurations: Vec<String>,
    pub overlay_configurations: Vec<String>,
    pub lines: Vec<String>,
    pub kernel: Peaks,
}

impl Checked {
    fn json(&self) -> Json {
        let strs = |texts: &[String]| Json::strs(texts.iter().map(String::as_str));
        let (refused, mappings, windows) = match &self.outcome {
            Ok((mappings, windows)) => (Json::Null, Json::count(*mappings), Json::count(*windows)),
            Err(refused) => (
                Json::Object(vec![
                    ("class".to_owned(), Json::str(refused.class)),
                    (
                        "bucket".to_owned(),
                        Json::optional_str(refused.bucket.as_deref()),
                    ),
                    ("message".to_owned(), Json::str(&refused.message)),
                ]),
                Json::Null,
                Json::Null,
            ),
        };
        Json::Object(vec![
            ("format".to_owned(), Json::str(ANSWER_FORMAT)),
            ("refused".to_owned(), refused),
            ("mappings".to_owned(), mappings),
            ("windows".to_owned(), windows),
            ("configurations".to_owned(), strs(&self.configurations)),
            (
                "overlay_configurations".to_owned(),
                strs(&self.overlay_configurations),
            ),
            ("lines".to_owned(), strs(&self.lines)),
            ("kernel".to_owned(), self.kernel.json()),
            ("driver".to_owned(), Peaks::own().json()),
        ])
    }
}

/// `run_build.run_ligature_outgoing`: runs the check `request` asks for over the dump `spec`, reading each window's result from the canned `answers` where there are any.
pub fn check(
    request: &Request,
    spec: &[u8],
    answers: Option<&[u8]>,
    lines: &Lines,
    watch: &Watch,
) -> Result<Checked, Failure> {
    if lines.timings {
        lines.write("[phase] ligature_outgoing")?;
    }
    let began = Instant::now();
    let at = |error: String| format!("{}: {error}", request.spec);
    let text = std::str::from_utf8(spec).map_err(|error| at(error.to_string()))?;
    let parsed = ams_kernel::parse::parse_spec(text).map_err(|error| at(error.to_string()))?;
    let path = |rune: &str| Path::new(&request.runes).join(format!("{rune}.yaml"));
    let mapped = mappings(
        &parsed,
        |rune| path(rune).display().to_string(),
        |rune| {
            let path = path(rune).to_string_lossy().into_owned();
            let read = watch::read_input("the rune file", &path, request.limits.grace);
            let (bytes, _) = read.map_err(|error| {
                error
                    .strip_prefix(&format!("{path}: "))
                    .map_or(error.clone(), str::to_owned)
            })?;
            String::from_utf8(bytes).map_err(|error| error.to_string())
        },
    )?;
    let (configurations, overlay_configurations) =
        checked_configurations(&parsed, &request.configs);
    let each = windows_each(&SpecIndex::new(parsed)).map_err(at)?;
    if configurations.is_empty() {
        return Err(Failure::Error(format!(
            "the spec leaves the ligature outgoing check no configuration of {}",
            request.configs.join(", ")
        )));
    }
    let document = kernel_request(&mapped, &configurations);
    let mut inputs = vec![("the spec".to_owned(), Input::Bytes(spec))];
    inputs.extend(answers.map(|answers| ("the canned answers".to_owned(), Input::Bytes(answers))));
    let stdin = ("the request".to_owned(), Input::Bytes(document.as_bytes()));
    let arguments = |paths: &[String]| {
        let mut words = vec![
            paths[0].clone(),
            "-".to_owned(),
            format!("--threads={}", request.threads),
        ];
        words.extend(request.modes.iter().cloned());
        words.extend(
            paths[1..]
                .iter()
                .map(|path| format!("--settle-answers={path}")),
        );
        words
    };
    let question = Question {
        verb: VERB,
        kernel: Path::new(&request.kernel),
        relink_lock: Path::new(&request.relink_lock),
        limits: request.limits,
        allocator: false,
        timings: false,
        findings: &[],
    };
    let answer = ask::ask(question, inputs, Some(stdin), arguments, watch)?.clean();
    let outcome = decoded(&answer.stdout, &mapped, &configurations, each)?;
    let mut written = Vec::new();
    if let Ok((mappings, windows)) = &outcome {
        written.push(lines.timing(
            "ligature_outgoing",
            began.elapsed(),
            &tokens(*mappings, *windows, answer.peaks.resident),
        )?);
    }
    Ok(Checked {
        outcome,
        configurations,
        overlay_configurations,
        lines: written,
        kernel: answer.peaks,
    })
}

/// `ligature_outgoing_check.OutgoingSummary.tokens`.
fn tokens(mappings: usize, windows: usize, resident: Option<u64>) -> String {
    let peaks = Peaks {
        resident,
        footprint: None,
    };
    let counts = [format!("mappings={mappings}"), format!("windows={windows}")];
    let tokens: Vec<String> = counts.into_iter().chain(peaks.tokens()).collect();
    tokens.join(" ")
}

#[cfg(test)]
mod tests {
    use ams_kernel::engine::EngineModes;
    use ams_kernel::ligature_outgoing::Settle;
    use ams_kernel::outgoing_request;

    use super::*;

    const CASES: &str = include_str!("../tests/fixtures/outgoing/cases.json");
    const MINI: &str = include_str!("../tests/fixtures/mini-spec.json");
    /// `conform.ACCEPTANCE_CONFIGS`.
    const ACCEPTANCE: [&str; 9] = [
        "default",
        "ss03",
        "ss04",
        "ss05",
        "ss03+ss05",
        "ss07",
        "ss10",
        "ss06",
        "ss06+ss07",
    ];

    fn texts(texts: &[&str]) -> Vec<String> {
        texts.iter().map(|text| (*text).to_owned()).collect()
    }

    fn spec(dump: &str) -> Spec {
        ams_kernel::parse::parse_spec(dump).expect("a dump")
    }

    /// What the kernel answers `request` over the dump `dump`, as its `ligature-outgoing` does, at `threads`.
    fn kernel(dump: &str, request: &str, answers: Option<&str>, threads: usize) -> String {
        let index = SpecIndex::new(spec(dump));
        let request = outgoing_request::parse_request(request).expect("a request");
        let configs = request
            .configs
            .iter()
            .map(|token| ligature_outgoing::Config {
                token: token.clone(),
                features: token
                    .split('+')
                    .filter(|_| token != "default")
                    .map(str::to_owned)
                    .collect(),
            })
            .collect();
        let check = ligature_outgoing::Check::new(&index, &request, configs).expect("resolves");
        let answers = answers.map(|text| outgoing_request::parse_answers(text).expect("answers"));
        let settle = answers
            .as_ref()
            .map_or(Settle::Engine(EngineModes::default()), Settle::Canned);
        let verdict = check.run(settle, threads).expect("runs");
        ligature_outgoing::answer_line(&verdict) + "\n"
    }

    /// Every synthetic call the Python's own tests make of the check comes out here as it does there, at one worker, at a few and at more than it has units: the mappings read from the rune files, the configurations picked, the request the kernel takes, and its answer turned into the counts or the refusal.
    #[test]
    fn every_case_of_the_pythons_tests_answers_as_the_python_does() {
        let cases: Value = serde_json::from_str(CASES).expect("JSON");
        let cases = cases["cases"].as_array().expect("cases");
        assert!(!cases.is_empty());
        for case in cases {
            let label = case["label"].as_str().expect("a label");
            let dump = case["spec"].as_str().expect("a dump");
            let parsed = spec(dump);
            let mapped = mappings(&parsed, str::to_owned, |rune| {
                Ok(case["runes"][rune].as_str().expect("a file").to_owned())
            })
            .expect(label);
            let (configs, overlays) = checked_configurations(&parsed, &texts(&ACCEPTANCE));
            let request = kernel_request(&mapped, &configs);
            for threads in [1, 4, 16] {
                let answer = kernel(dump, &request, case["answers"].as_str(), threads);
                let each = windows_each(&SpecIndex::new(spec(dump))).expect("windows");
                let outcome = decoded(&answer, &mapped, &configs, each).expect(label);
                let refused = case["refused"].as_array();
                match (&outcome, refused) {
                    (Ok((mappings, windows)), None) => {
                        assert_eq!(case["counts"], serde_json::json!([mappings, windows]));
                        assert_eq!(case["configurations"], serde_json::json!(configs));
                        assert_eq!(case["overlays"], serde_json::json!(overlays));
                    }
                    (Err(found), Some(refused)) => assert_eq!(
                        *refused,
                        [
                            Value::from(found.class),
                            Value::from(found.bucket.clone()),
                            Value::from(found.message.clone())
                        ],
                        "{label}"
                    ),
                    _ => panic!("{label}: {outcome:?}, and {refused:?} there"),
                }
            }
        }
    }

    /// The mappings of the mini fixture's ligatures over the rune files given, by name.
    fn mapped(files: &[(&str, &str)]) -> Result<Vec<Mapping>, String> {
        mappings(
            &spec(MINI),
            |rune| format!("{rune}.yaml"),
            |rune| {
                let held = files.iter().find(|(name, _)| *name == rune);
                held.map(|(_, text)| (*text).to_owned())
                    .ok_or_else(|| "No such file or directory (os error 2)".to_owned())
            },
        )
    }

    const TEA_OY: &str = "stances:\n  sole: {}\n";

    /// Every stance of every ligature maps, in the spec's rune and stance order, but one whose declaration is a blanket exception; one that names no stance maps with no source; and the exceptions' keys and the replacements come over as the file states them.
    #[test]
    fn the_mappings_are_each_ligature_stance_without_a_blanket_exception() {
        let day_utter = "stances:\n  half:\n    outgoing:\n      stance: null\n  full:\n    outgoing:\n      stance: mono\n      exceptions:\n        surface.exits.baseline: why\n        policy.prefer[0]: why\n      replacements:\n        policy.prefer[0]: policy.prefer[1]\n";
        let plain = |ligature: &str, stance: &str| Mapping {
            ligature: ligature.to_owned(),
            stance: stance.to_owned(),
            ..Mapping::default()
        };
        let read = mapped(&[("qsTea_qsOy", TEA_OY), ("qsDay_qsUtter", day_utter)]).expect("reads");
        assert_eq!(
            read,
            [
                plain("qsTea_qsOy", "sole"),
                Mapping {
                    source: Some("mono".to_owned()),
                    exceptions: texts(&["surface.exits.baseline", "policy.prefer[0]"]),
                    replacements: vec![(
                        "policy.prefer[0]".to_owned(),
                        "policy.prefer[1]".to_owned()
                    )],
                    ..plain("qsDay_qsUtter", "full")
                },
                plain("qsDay_qsUtter", "half"),
            ]
        );
        let excepted = "stances:\n  full:\n    outgoing:\n      exception: The stroke is redrawn.\n  half: {}\n";
        let read = mapped(&[("qsTea_qsOy", TEA_OY), ("qsDay_qsUtter", excepted)]).expect("reads");
        assert_eq!(
            read,
            [plain("qsTea_qsOy", "sole"), plain("qsDay_qsUtter", "half")]
        );
    }

    /// A rune file that is not there, does not read, or does not hold its stances' declarations in their form is refused by name: what is left out would go unchecked.
    #[test]
    fn a_declaration_that_does_not_read_is_refused() {
        let outgoing =
            |text: &str| format!("stances:\n  half: {{}}\n  full:\n    outgoing: {text}\n");
        for (file, said) in [
            ("stances: [".to_owned(), "line "),
            (
                "stances:\n  full: {}\n  full: {}\n  half: {}\n".to_owned(),
                "full",
            ),
            ("[]".to_owned(), "the document is of the type list"),
            ("rune: qsDay_qsUtter\n".to_owned(), "it has no stances"),
            (
                "stances:\n  half: {}\n".to_owned(),
                "it has no stances.full",
            ),
            (
                "stances:\n  full:\n  half: {}\n".to_owned(),
                "stances.full is of the type NoneType, not a mapping",
            ),
            (
                outgoing("mono"),
                "stances.full.outgoing is of the type str, not a mapping",
            ),
            (
                outgoing("{stance: [mono]}"),
                "stances.full.outgoing.stance is of the type list, not a string",
            ),
            (
                outgoing("{exceptions: [a]}"),
                "stances.full.outgoing.exceptions is of the type list, not a mapping",
            ),
            (
                outgoing("{replacements: {a: 1}}"),
                "stances.full.outgoing.replacements.a is of the type int, not a string",
            ),
            (
                outgoing("{replacements: {1: a}}"),
                "stances.full.outgoing.replacements has the key 1, not a string",
            ),
            (
                outgoing("{exception: null}"),
                "stances.full.outgoing.exception gives no reason",
            ),
            (
                outgoing("{exception: 1}"),
                "stances.full.outgoing.exception gives no reason",
            ),
            (
                outgoing("{exception: ' '}"),
                "stances.full.outgoing.exception gives no reason",
            ),
            (
                outgoing("{exception: redrawn, stance: mono}"),
                "stances.full.outgoing declares stance beside an exception",
            ),
            (
                outgoing("{replacement: {}}"),
                "stances.full.outgoing.replacement is no field of an outgoing declaration",
            ),
        ] {
            let refused = mapped(&[("qsTea_qsOy", TEA_OY), ("qsDay_qsUtter", &file)]);
            let refused = refused.expect_err(&file);
            assert!(refused.starts_with("qsDay_qsUtter.yaml: "), "{refused}");
            assert!(refused.contains(said), "{refused}");
        }
        assert_eq!(
            mapped(&[("qsDay_qsUtter", "")]).expect_err("refused"),
            "qsTea_qsOy.yaml: No such file or directory (os error 2)"
        );
    }

    /// The configurations whose features the spec registers are visited, in the order given, less any that holds a cosmetic set; those under the isolated overlay are answered apart.
    #[test]
    fn the_configurations_leave_out_unregistered_cosmetic_and_isolated_ones() {
        let mut dump: Value = serde_json::from_str(MINI).expect("JSON");
        let features = &mut dump["registry"]["features"];
        features.as_object_mut().expect("features").remove("ss04");
        features["ss06"] =
            serde_json::json!({"kind": "taste", "description": "", "overlay": "cosmetic"});
        let picked = checked_configurations(&spec(&dump.to_string()), &texts(&ACCEPTANCE));
        assert_eq!(
            picked,
            (
                texts(&["default", "ss03", "ss05", "ss03+ss05", "ss07"]),
                texts(&["ss10"])
            )
        );
    }

    fn sent() -> (Vec<Mapping>, Vec<String>) {
        let mapping = Mapping {
            ligature: "qsDay_qsEat".to_owned(),
            stance: "full".to_owned(),
            source: Some("sole".to_owned()),
            ..Mapping::default()
        };
        let other = Mapping {
            stance: "half".to_owned(),
            source: None,
            ..mapping.clone()
        };
        (vec![mapping, other], texts(&["default", "ss03"]))
    }

    /// What `answer` comes to over a check of one window a mapping under a configuration.
    fn answered(answer: &str) -> Result<Result<(usize, usize), Refused>, String> {
        let (mapped, configs) = sent();
        decoded(answer, &mapped, &configs, 1)
    }

    fn mismatch(edit: impl FnOnce(&mut Value)) -> String {
        let mut row = serde_json::json!({
            "ligature": "qsDay_qsEat", "stance": "full", "source": "qsEat", "source_stance": "sole", "config": "ss03", "left": "zwnj", "right": ["qsAwe", "qsAh", "edge", "edge"], "expected": "baseline", "actual": "x-height",
        });
        edit(&mut row);
        serde_json::json!({"mismatch": row}).to_string() + "\n"
    }

    fn refusal(edit: impl FnOnce(&mut Value)) -> String {
        let mut row = serde_json::json!({
            "ligature": "qsDay_qsEat", "stance": "full", "source": "qsEat", "source_stance": "sole", "config": "default", "left": "edge", "right": ["qsAh", "qsAh", "qsAh", "edge"], "projection": "actual", "bucket": "E-AMBIGUOUS", "message": "E-AMBIGUOUS: a vs b",
        });
        edit(&mut row);
        serde_json::json!({"refusal": row}).to_string() + "\n"
    }

    #[test]
    fn each_kind_of_finding_has_its_message() {
        let said = |answer: &str| answered(answer).expect("an answer").expect_err("a finding");
        let at = "under ss03; left=zwnj, right=[qsAwe qsAh edge edge]";
        let named = "qsDay_qsEat.stances.full.outgoing:";
        let from = "from qsEat.sole";
        assert_eq!(
            said(&mismatch(|_| {})),
            Refused {
                class: "LigatureOutgoingError",
                bucket: None,
                message: format!("{named} moved baseline junction to x-height {from} {at}"),
            }
        );
        assert_eq!(
            said(&mismatch(|row| row["actual"] = Value::Null)).message,
            format!("{named} lost baseline junction {from} {at}")
        );
        assert_eq!(
            said(&mismatch(|row| row["expected"] = Value::Null)).message,
            format!("{named} lost outgoing yield {from} {at}")
        );
        let at = "under default; left=edge, right=[qsAh qsAh qsAh edge]: E-AMBIGUOUS: a vs b";
        assert_eq!(
            said(&refusal(|_| {})),
            Refused {
                class: "SettleError",
                bucket: Some("E-AMBIGUOUS".to_owned()),
                message: format!("{named} refused as authored {at}"),
            }
        );
        assert_eq!(
            said(&refusal(|row| row["projection"] = "expected".into())).message,
            format!("{named} refused with qsEat.sole's outgoing stroke {at}")
        );
        // A mapping that names no source stance is answered with the one the kernel took.
        let half = mismatch(|row| {
            row["stance"] = "half".into();
            row["source_stance"] = "other".into();
        });
        assert!(said(&half).message.contains("from qsEat.other under"));
    }

    /// An answer that is not one line of the three forms, that names what was not sent, that holds a key twice, or whose counts leave out a mapping or a window is a failed run and no pass.
    #[test]
    fn an_answer_that_is_not_of_what_was_sent_is_refused() {
        assert_eq!(answered("{\"mappings\":2,\"windows\":4}\n"), Ok(Ok((2, 4))));
        let edited = |field: &str, value: Value| mismatch(|row| row[field] = value);
        let refused = |field: &str, value: Value| refusal(|row| row[field] = value);
        for answer in [
            String::new(),
            "\n".to_owned(),
            "{\"mappings\":2,\"windows\":4}".to_owned(),
            "{\"mappings\":2,\"windows\":4}\n{}\n".to_owned(),
            "{\"mappings\":2,\"windows\":4,\"windows\":4}\n".to_owned(),
            "{\"mappings\":2,\"windows\":4,\"more\":0}\n".to_owned(),
            "{\"mappings\":2}\n".to_owned(),
            "{\"mappings\":2,\"windows\":-4}\n".to_owned(),
            "{\"mappings\":2,\"windows\":4.0}\n".to_owned(),
            "{\"mappings\":1,\"windows\":4}\n".to_owned(),
            "{\"mappings\":3,\"windows\":6}\n".to_owned(),
            "{\"mappings\":2,\"windows\":3}\n".to_owned(),
            "{\"mappings\":2,\"windows\":5}\n".to_owned(),
            "{\"mappings\":2,\"windows\":18446744073709551615}\n".to_owned(),
            edited("ligature", "qsDay".into()),
            edited("stance", "sole".into()),
            edited("source_stance", "other".into()),
            edited("config", "ss04".into()),
            edited("left", Value::Null),
            edited("right", serde_json::json!(["qsAwe"])),
            edited("right", serde_json::json!(["qsAwe", 1, "edge", "edge"])),
            edited("actual", "baseline".into()),
            edited("actual", 1.into()),
            edited("more", 1.into()),
            refused("projection", "both".into()),
            refused("bucket", Value::Null),
            refused("message", Value::Null),
            refused("config", "ss04".into()),
        ] {
            assert!(answered(&answer).is_err(), "{answer}");
        }
        let nothing = |windows: u64| {
            let answer = format!("{{\"mappings\":0,\"windows\":{windows}}}\n");
            decoded(&answer, &[], &texts(&["default"]), 4)
        };
        assert_eq!(nothing(0), Ok(Ok((0, 0))));
        assert!(nothing(1).is_err());
        // More windows than a count of the answer holds are refused, whatever the kernel says of them.
        let (mapped, configs) = sent();
        for windows in [0, u64::MAX] {
            let answer = format!("{{\"mappings\":2,\"windows\":{windows}}}\n");
            for each in [usize::MAX / 4, usize::MAX] {
                let refused = decoded(&answer, &mapped, &configs, each).expect_err("refused");
                assert!(refused.contains("past every count"), "{refused}");
            }
        }
    }

    /// The mini fixture's eleven runes and the four boundaries make 225 pairs, and no right condition of its records has a `then:` of its own. One that has, ·Day and then ·Tea, adds the window of both behind the record's rune. Each window is settled after each of the four boundaries.
    #[test]
    fn the_windows_of_a_mapping_are_counted_from_the_spec() {
        let mut dump: Value = serde_json::from_str(MINI).expect("JSON");
        let each = |dump: &Value| windows_each(&SpecIndex::new(spec(&dump.to_string())));
        assert_eq!(each(&dump), Ok(4 * 225));
        let records = dump["runes"]["qsIt"]["policy"]["refuse"].as_array_mut();
        let right = records
            .expect("records")
            .iter_mut()
            .map(|record| &mut record["when"]["right"])
            .find(|right| right["family"] == serde_json::json!(["qsDay"]))
            .expect("·It refuses something before ·Day");
        let mut then = right.clone();
        then["family"] = serde_json::json!(["qsTea"]);
        right["then"] = then;
        assert_eq!(each(&dump), Ok(4 * 226));
    }

    fn request() -> Value {
        serde_json::json!({
            "format": FORMAT, "kernel": "/k", "relink_lock": "/l", "spec": "/s", "runes": "/r", "configs": ["default"], "threads": 2, "modes": [], "seconds": {"kernel": 9, "relink": 9, "grace": 9},
        })
    }

    #[test]
    fn a_request_of_another_form_is_refused() {
        assert!(parse(request().to_string().as_bytes()).is_ok());
        for (field, value) in [
            ("format", Value::from("ams-ligature-outgoing-request/0")),
            ("kernel", "".into()),
            ("kernel", "ams-kernel".into()),
            ("configs", serde_json::json!([])),
            ("configs", serde_json::json!(["default", "default"])),
            ("threads", 0.into()),
            ("threads", serde_json::json!(1.0)),
            ("modes", serde_json::json!(["--timings"])),
            (
                "modes",
                serde_json::json!(["--candidacy-prospect", "--candidacy-prospect"]),
            ),
            (
                "seconds",
                serde_json::json!({"kernel": -1, "relink": 9, "grace": 9}),
            ),
            ("seconds", serde_json::json!({"kernel": 9, "relink": 9})),
            ("more", 1.into()),
        ] {
            let mut other = request();
            other[field] = value;
            assert!(parse(other.to_string().as_bytes()).is_err(), "{other}");
        }
        for field in FIELDS {
            let mut other = request();
            other.as_object_mut().expect("an object").remove(*field);
            assert!(parse(other.to_string().as_bytes()).is_err(), "{field}");
        }
        let twice = request().to_string().replacen('{', "{\"threads\":2,", 1);
        assert!(parse(twice.as_bytes()).is_err());
    }

    #[test]
    fn the_arguments_are_one_request_and_each_flag_once() {
        let ask = |words: &[&str]| {
            let words = texts(words);
            asked(&words).map(|asked| (asked.request.to_owned(), asked.timings))
        };
        assert_eq!(ask(&["r"]), Ok(("r".to_owned(), false)));
        assert_eq!(
            ask(&["--timings", "r", "--settle-answers=a"]),
            Ok(("r".to_owned(), true))
        );
        assert_eq!(ask(&[]), Err(None));
        assert_eq!(ask(&["r", "s"]), Err(None));
        for words in [
            &["r", "--settle-answers="][..],
            &["r", "--settle-answers=a", "--settle-answers=b"],
            &["r", "--plan"],
        ] {
            assert!(matches!(ask(words), Err(Some(_))), "{words:?}");
        }
    }

    #[test]
    fn the_line_ends_with_the_counts_and_the_peak() {
        assert_eq!(
            tokens(13, 1_206_816, Some(130_000_000)),
            "mappings=13 windows=1206816 rss_gb=0.13"
        );
        assert_eq!(tokens(1, 2, None), "mappings=1 windows=2");
    }
}
