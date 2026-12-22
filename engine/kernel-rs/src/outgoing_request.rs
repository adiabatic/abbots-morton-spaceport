//! The ligature outgoing request: the document `ligature-outgoing` reads beside the spec dump, which the build crate (engine/build-rs/src/outgoing.rs) writes. It carries what the dump does not: each mapped ligature stance's `outgoing:` declaration as the rune file states it, and the configurations to check.
//!
//! The request is one JSON object with three keys, in this order:
//!
//! - `format`: [`OUTGOING_REQUEST_FORMAT`].
//! - `configs`: the configurations to check, each a token in `--configs=` form, in the order the check visits them (`conform.ACCEPTANCE_CONFIGS` less the ones the spec does not support, the cosmetic ones and the ones under the isolated overlay, as `checked_configurations` in engine/build-rs/src/outgoing.rs picks them).
//! - `mappings`: one `{"ligature":…,"stance":…,"source":…,"exceptions":[…],"replacements":{…}}` for each ligature stance whose `outgoing:` declares no blanket `exception`, in the spec's rune order and then the ligature's stance order: the ligature and the stance, as the spec's rune and stance keys name them; `source`, the trailing component's stance the declaration names, or `null` where it names none, which [`crate::ligature_outgoing`] reads as the trailing component's first stance; the declaration's `exceptions` keys in its order (their reasons are the spec loader's and stay out); and its `replacements`, each excepted source policy path with the local record that stands for it.
//!
//! The parser is as strict as [`crate::parse`]: every object carries exactly its fields, and it refuses a configuration listed twice, a ligature stance mapped twice and an exception named twice, none of which `kernel_io` writes. Whether the names fit the spec is [`crate::ligature_outgoing::Check::new`]'s to check.
//!
//! [`parse_answers`] reads the canned-answer document `ligature-outgoing --settle-answers=` takes in place of settling windows ([`CannedAnswers`]), and [`case_outcome`] reads one of its case results.

use serde_json::Value;

use crate::error::IngestError;
use crate::hash::HashSet;
use crate::parse::{Record, mapping, sequence, shape_of, text};

/// The value of every ligature outgoing request's `format` key.
pub const OUTGOING_REQUEST_FORMAT: &str = "ams-outgoing-request/1";

/// The value of every canned-answer document's `format` key ([`parse_answers`]).
pub const OUTGOING_ANSWERS_FORMAT: &str = "ams-outgoing-answers/1";

/// The authority for the fields of the request's objects, which no dataclass declares.
const KERNEL_IO: &str = "kernel_io writes";

const REQUEST_FIELDS: &[&str] = &["format", "configs", "mappings"];
const DECLARATION_FIELDS: &[&str] = &["ligature", "stance", "source", "exceptions", "replacements"];
const ANSWERS_FIELDS: &[&str] = &["format", "answers"];

/// One parsed request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OutgoingRequest {
    pub configs: Vec<String>,
    pub mappings: Vec<Declaration>,
}

/// One mapped ligature stance's `outgoing:` declaration, as the request carries it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Declaration {
    pub ligature: String,
    pub stance: String,
    pub source: Option<String>,
    pub exceptions: Vec<String>,
    pub replacements: Vec<(String, String)>,
}

/// A canned-answer document: for each mapping, each configuration and each of the two projections (the ligature as authored, then the ligature carrying its source's outgoing stroke), the case results of the windows in the check's order, or `None` for a projection it does not answer. A case result, in this document's own format, is a settled record as seven tab-separated fields or a refusal object ([`case_outcome`] reads both). The canned answers stand in for the engine, which is how a test hands the check a stand-in settler.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CannedAnswers {
    pub answers: Vec<Vec<[Option<Vec<String>>; 2]>>,
}

/// What one case result says: the junction of the settled record, its height's name or `None`, or the refusal's bucket and message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CaseOutcome<'t> {
    Settled { junction: Option<&'t str> },
    Refused { bucket: String, message: String },
}

/// Opens one document and checks its format marker, as [`crate::kern_input`] does its own.
fn open_document(input: &str, format: &str, what: &str) -> Result<Value, IngestError> {
    let value: Value = serde_json::from_str(input)
        .map_err(|error| IngestError::new(format!("not an {format} {what}: {error}")))?;
    let Value::Object(top) = &value else {
        return Err(IngestError::new(format!(
            "not an {format} {what}: the text is not a JSON object"
        )));
    };
    match top.get("format") {
        Some(Value::String(marker)) if marker == format => Ok(value),
        None => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is absent"
        ))),
        Some(Value::String(marker)) => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is {marker:?}"
        ))),
        Some(other) => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is {}",
            shape_of(other)
        ))),
    }
}

fn list<T>(
    value: &Value,
    read: impl Fn(&Value) -> Result<T, IngestError>,
) -> Result<Vec<T>, IngestError> {
    let items = sequence(value)?;
    let mut parsed = Vec::with_capacity(items.len());
    for (position, item) in items.iter().enumerate() {
        parsed.push(read(item).map_err(|error| error.at(position.to_string()))?);
    }
    Ok(parsed)
}

fn string(value: &Value) -> Result<String, IngestError> {
    text(value).map(str::to_owned)
}

fn optional_string(value: &Value) -> Result<Option<String>, IngestError> {
    if value.is_null() {
        Ok(None)
    } else {
        string(value).map(Some)
    }
}

/// Parses one request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<OutgoingRequest, IngestError> {
    let value = open_document(input, OUTGOING_REQUEST_FORMAT, "request")?;
    let record = Record::open_as(
        &value,
        "ligature outgoing request",
        REQUEST_FIELDS,
        KERNEL_IO,
    )?;
    let configs = record.take("configs", |item| list(item, string))?;
    let mut seen: HashSet<&str> = HashSet::default();
    for (position, config) in configs.iter().enumerate() {
        if !seen.insert(config) {
            return Err(
                IngestError::new(format!("the configuration {config} is listed twice"))
                    .at(position.to_string())
                    .at("configs"),
            );
        }
    }
    let mappings = record.take("mappings", |item| list(item, declaration))?;
    let mut mapped: HashSet<(&str, &str)> = HashSet::default();
    for (position, mapping) in mappings.iter().enumerate() {
        if !mapped.insert((&mapping.ligature, &mapping.stance)) {
            return Err(IngestError::new(format!(
                "{}.{} is mapped twice",
                mapping.ligature, mapping.stance
            ))
            .at(position.to_string())
            .at("mappings"));
        }
    }
    Ok(OutgoingRequest { configs, mappings })
}

fn declaration(value: &Value) -> Result<Declaration, IngestError> {
    let record = Record::open_as(value, "mapping", DECLARATION_FIELDS, KERNEL_IO)?;
    let exceptions = record.take("exceptions", |item| list(item, string))?;
    let mut seen: HashSet<&str> = HashSet::default();
    for (position, exception) in exceptions.iter().enumerate() {
        if !seen.insert(exception) {
            return Err(
                IngestError::new(format!("the exception {exception} is named twice"))
                    .at(position.to_string())
                    .at("exceptions"),
            );
        }
    }
    Ok(Declaration {
        ligature: record.take("ligature", string)?,
        stance: record.take("stance", string)?,
        source: record.take("source", optional_string)?,
        exceptions,
        replacements: record.take("replacements", |item| {
            mapping(item)?
                .iter()
                .map(|(path, local)| {
                    string(local)
                        .map(|local| (path.clone(), local))
                        .map_err(|error| error.at(path.clone()))
                })
                .collect()
        })?,
    })
}

/// Parses a canned-answer document, `{"format":"ams-outgoing-answers/1","answers":[[[actual|null, expected|null], …], …]}`: a list per mapping of a pair per configuration, each half a list of case results or `null`. `kernel_io.outgoing_answers_json` writes it.
pub fn parse_answers(input: &str) -> Result<CannedAnswers, IngestError> {
    let value = open_document(input, OUTGOING_ANSWERS_FORMAT, "answer document")?;
    let record = Record::open_as(&value, "answer document", ANSWERS_FIELDS, KERNEL_IO)?;
    let answers = record.take("answers", |item| {
        list(item, |configs| {
            list(configs, |pair| {
                let halves = sequence(pair)?;
                let [actual, expected] = halves else {
                    return Err(IngestError::new(format!(
                        "a configuration's answers are a pair of projections, not {} entries",
                        halves.len()
                    )));
                };
                let half = |value: &Value| -> Result<Option<Vec<String>>, IngestError> {
                    if value.is_null() {
                        Ok(None)
                    } else {
                        list(value, string).map(Some)
                    }
                };
                Ok([
                    half(actual).map_err(|error| error.at("0"))?,
                    half(expected).map_err(|error| error.at("1"))?,
                ])
            })
        })
    })?;
    Ok(CannedAnswers { answers })
}

/// Reads one case result in the canned-answer document's own format ([`CannedAnswers`]): a settled record as exactly seven tab-separated fields (rune, stance, entry, exit, comma-joined adjustments, junction, extension, with an empty field for a missing height), of which the junction is read and the extension must be an integer, or a refusal object `{"raise": bucket, "message": text}` with those two fields and no others, which starts with `{`.
pub fn case_outcome(result: &str) -> Result<CaseOutcome<'_>, String> {
    if result.starts_with('{') {
        let value: Value = serde_json::from_str(result)
            .map_err(|error| format!("the case result {result:?} is not JSON: {error}"))?;
        let refused = Record::open_as(
            &value,
            "refusal",
            &["raise", "message"],
            "a canned refusal holds",
        )
        .map_err(|error| error.to_string())?;
        return Ok(CaseOutcome::Refused {
            bucket: refused
                .take("raise", string)
                .map_err(|error| error.to_string())?,
            message: refused
                .take("message", string)
                .map_err(|error| error.to_string())?,
        });
    }
    let fields: Vec<&str> = result.split('\t').collect();
    let [_, _, _, _, _, junction, extension] = fields[..] else {
        return Err(format!(
            "the case result {result:?} is not seven tab-separated fields"
        ));
    };
    extension
        .parse::<i64>()
        .map_err(|_| format!("the case result {result:?} has no integer extension"))?;
    Ok(CaseOutcome::Settled {
        junction: (!junction.is_empty()).then_some(junction),
    })
}

#[cfg(test)]
pub(crate) mod fixtures {
    /// One mapping as a test writes it: the ligature, the stance, the source stance or `None`, the exceptions and the replacements.
    pub type Mapped<'a> = (
        &'a str,
        &'a str,
        Option<&'a str>,
        &'a [&'a str],
        &'a [(&'a str, &'a str)],
    );

    /// One request's text over `configs` and `mappings`.
    pub fn request(configs: &[&str], mappings: &[Mapped<'_>]) -> String {
        let quoted = |items: &[&str]| -> String {
            let parts: Vec<String> = items.iter().map(|item| format!("\"{item}\"")).collect();
            format!("[{}]", parts.join(","))
        };
        let mappings: Vec<String> = mappings
            .iter()
            .map(|(ligature, stance, source, exceptions, replacements)| {
                let source = source.map_or("null".to_owned(), |name| format!("\"{name}\""));
                let replacements: Vec<String> = replacements
                    .iter()
                    .map(|(path, local)| format!("\"{path}\":\"{local}\""))
                    .collect();
                format!(
                    r#"{{"ligature":"{ligature}","stance":"{stance}","source":{source},"exceptions":{},"replacements":{{{}}}}}"#,
                    quoted(exceptions),
                    replacements.join(",")
                )
            })
            .collect();
        format!(
            r#"{{"format":"ams-outgoing-request/1","configs":{},"mappings":[{}]}}"#,
            quoted(configs),
            mappings.join(",")
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_request_reads_its_configurations_and_each_declaration() {
        let text = fixtures::request(
            &["default", "ss03"],
            &[
                ("qsPea_qsTea", "joined", Some("half"), &[], &[]),
                (
                    "qsPea_qsTea",
                    "wide",
                    None,
                    &["surface.exits.baseline", "policy.prefer.one"],
                    &[("policy.prefer.one", "policy.prefer.two")],
                ),
            ],
        );
        let request = parse_request(&text).expect("the request parses");
        assert_eq!(request.configs, ["default", "ss03"]);
        assert_eq!(
            request.mappings[0],
            Declaration {
                ligature: "qsPea_qsTea".to_owned(),
                stance: "joined".to_owned(),
                source: Some("half".to_owned()),
                exceptions: Vec::new(),
                replacements: Vec::new(),
            }
        );
        assert_eq!(request.mappings[1].source, None);
        assert_eq!(
            request.mappings[1].exceptions,
            ["surface.exits.baseline", "policy.prefer.one"]
        );
        assert_eq!(
            request.mappings[1].replacements,
            [(
                "policy.prefer.one".to_owned(),
                "policy.prefer.two".to_owned()
            )]
        );
    }

    /// The parser refuses what `kernel_io` never writes: another format, a missing or unknown field, a configuration listed twice, a stance mapped twice, an exception named twice, and a replacement that is no string.
    #[test]
    fn a_request_kernel_io_would_not_write_is_refused() {
        let good = fixtures::request(&["default"], &[("qsPea_qsTea", "joined", None, &[], &[])]);
        let refusal = |text: &str| parse_request(text).expect_err("refused").to_string();
        assert!(
            refusal(&good.replace("ams-outgoing-request/1", "ams-outgoing-request/2"))
                .contains("format marker is \"ams-outgoing-request/2\"")
        );
        assert!(refusal(&good.replace(r#","source":null"#, "")).contains("missing [\"source\"]"));
        assert!(
            refusal(&good.replace(r#""configs":"#, r#""threads":1,"configs":"#))
                .contains("unknown [\"threads\"]")
        );
        let twice = fixtures::request(&["default", "default"], &[]);
        assert_eq!(
            refusal(&twice),
            "at configs.1: the configuration default is listed twice"
        );
        let mapped = fixtures::request(
            &["default"],
            &[
                ("qsPea_qsTea", "joined", None, &[], &[]),
                ("qsPea_qsTea", "joined", Some("half"), &[], &[]),
            ],
        );
        assert_eq!(
            refusal(&mapped),
            "at mappings.1: qsPea_qsTea.joined is mapped twice"
        );
        let excepted = fixtures::request(
            &["default"],
            &[(
                "qsPea_qsTea",
                "joined",
                None,
                &["policy.refuse.one", "policy.refuse.one"],
                &[],
            )],
        );
        assert_eq!(
            refusal(&excepted),
            "at mappings.0.exceptions.1: the exception policy.refuse.one is named twice"
        );
        let numbered = good.replace(
            r#""replacements":{}"#,
            r#""replacements":{"policy.refuse.one":0}"#,
        );
        assert!(refusal(&numbered).contains("replacements.policy.refuse.one"));
    }

    #[test]
    fn a_canned_answer_document_holds_a_pair_of_projections_per_configuration() {
        let text = r#"{"format":"ams-outgoing-answers/1","answers":[[[["a\tb"],null],[null,[]]]]}"#;
        let answers = parse_answers(text).expect("the document parses");
        assert_eq!(
            answers.answers,
            [vec![
                [Some(vec!["a\tb".to_owned()]), None],
                [None, Some(Vec::new())]
            ]]
        );
        let single = r#"{"format":"ams-outgoing-answers/1","answers":[[[null]]]}"#;
        assert_eq!(
            parse_answers(single).expect_err("a pair").to_string(),
            "at answers.0.0: a configuration's answers are a pair of projections, not 1 entries"
        );
    }

    /// A settled record is exactly seven fields, of which the sixth is the junction, empty for none, and the seventh an integer extension; a refusal is its bucket and message and nothing else; anything else is an error.
    #[test]
    fn a_case_result_is_a_settled_records_junction_or_a_refusal() {
        assert_eq!(
            case_outcome("qsPea\thalf\tx-height\ttop\tlocked,en-ext-1\tbaseline\t1"),
            Ok(CaseOutcome::Settled {
                junction: Some("baseline")
            })
        );
        assert_eq!(
            case_outcome("qsPea\thalf\t\t\t\t\t0"),
            Ok(CaseOutcome::Settled { junction: None })
        );
        assert_eq!(
            case_outcome(r#"{"raise":"E-AMBIGUOUS","message":"two left"}"#),
            Ok(CaseOutcome::Refused {
                bucket: "E-AMBIGUOUS".to_owned(),
                message: "two left".to_owned()
            })
        );
        assert!(case_outcome("qsPea\thalf").is_err());
        assert!(case_outcome("qsPea\thalf\t\t\t\t0").is_err());
        assert!(case_outcome("qsPea\thalf\t\t\t\t\t0\t0").is_err());
        assert!(case_outcome("qsPea\thalf\t\t\t\t\tone").is_err());
        assert!(case_outcome(r#"{"raise":"E-AMBIGUOUS"}"#).is_err());
        assert_eq!(
            case_outcome(r#"{"raise":"E-AMBIGUOUS","message":"two left","settled":null}"#),
            Err("a refusal carries exactly the fields a canned refusal holds: missing [], unknown [\"settled\"]".to_owned())
        );
    }
}
