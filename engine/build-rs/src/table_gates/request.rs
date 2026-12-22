//! The request of `ams-build table-gates` ([`parse`]), held to its form ([`crate::table_gates`] gives each field), and the shipped order it names ([`parse_shipped`]). As in a table build's request, every object holds exactly its fields and none twice, but for `every_set`, which may be left out, and every count is an integer that is checked before it is used.

use std::time::Duration;

use serde_json::Value;

use crate::after_tables::{SHIPPED_FORMAT, Shipped};
use crate::table_build::request::{
    EVERY_SET_FIELD, Limits, Lines, MOST_THREADS, asks_every_set, configs, count, digests,
    document_with, kernel_path, object, path, seconds, settlement_flags, sha256, tables_of,
    unique_json, word,
};

pub const FORMAT: &str = "ams-table-gates-request/1";

const FIELDS: &[&str] = &[
    "format",
    "kernel",
    "relink_lock",
    "spec",
    "directory",
    "configs",
    "settlement_configs",
    "inputs",
    "structure",
    "runes",
    "max_length",
    "shipped",
    "threads",
    "modes",
    "seconds",
];
const THREADS_FIELDS: &[&str] = &["replay", "witnesses", "walks"];
const SECONDS_FIELDS: &[&str] = &["replay", "witnesses", "walk", "relink", "grace"];
/// The longest text a replay walks: far past any whose texts a replay could end over.
const MOST_LENGTH: u64 = 16;

/// How many walks or checks each stage runs at once.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Threads {
    pub replay: u64,
    pub witnesses: u64,
    pub walks: u64,
}

/// How long each stage's kernel may run, and the run's other waits.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Seconds {
    pub replay: Duration,
    pub witnesses: Duration,
    /// For each configuration's walk of the shipped order.
    pub walk: Duration,
    pub relink: Duration,
    pub grace: Duration,
}

impl Request {
    /// Whether the table `every-set` is checked beside the configurations'.
    pub fn every_set(&self) -> bool {
        self.tables.len() > self.configs.len()
    }
}

impl Seconds {
    /// The limits of a kernel that has `kernel` to exit.
    pub fn limits(&self, kernel: Duration) -> Limits {
        Limits {
            kernel,
            relink: self.relink,
            grace: self.grace,
        }
    }
}

/// One parsed request.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub kernel: String,
    pub relink_lock: String,
    pub spec: String,
    pub directory: String,
    pub configs: Vec<String>,
    /// The tables the gates check: `configs`', and then `every-set`'s when the request asks for it.
    pub tables: Vec<String>,
    pub inputs: String,
    pub structure: String,
    /// Each rune's digest, in the order the record lists them.
    pub runes: Lines,
    pub max_length: u32,
    pub shipped: Option<String>,
    pub threads: Threads,
    pub modes: Vec<String>,
    pub seconds: Seconds,
}

/// Parses one request. One that does not name every settlement configuration is refused, since its replay's record would stand for the rest.
pub fn parse(input: &[u8]) -> Result<Request, String> {
    let top = document_with(input, FORMAT, FIELDS, &[EVERY_SET_FIELD])?;
    let named = configs(&top["configs"], "configs")?;
    let settlement = configs(&top["settlement_configs"], "settlement_configs")?;
    if named.len() != settlement.len() || !settlement.iter().all(|config| named.contains(config)) {
        return Err(format!(
            "a narrowed replay ({}) cannot record: the record beside the tables is read back as a green full-replay base for every settlement configuration",
            named.join(", ")
        ));
    }
    let runes = digests(&top["runes"], "runes")?;
    if runes.is_empty() {
        return Err("runes holds no rune's digest".to_owned());
    }
    let threads = object(&top["threads"], "threads", THREADS_FIELDS)?;
    let width = |field: &str| {
        count(
            &threads[field],
            &format!("threads.{field}"),
            1,
            MOST_THREADS,
        )
    };
    let limits = object(&top["seconds"], "seconds", SECONDS_FIELDS)?;
    let limit = |field: &str| seconds(&limits[field], &format!("seconds.{field}"));
    let max_length = count(&top["max_length"], "max_length", 1, MOST_LENGTH)?;
    Ok(Request {
        kernel: kernel_path(&top["kernel"])?,
        relink_lock: path(&top["relink_lock"], "relink_lock")?,
        spec: path(&top["spec"], "spec")?,
        directory: path(&top["directory"], "directory")?,
        tables: tables_of(&named, asks_every_set(&top)?),
        configs: named,
        inputs: word(&top["inputs"], "inputs")?,
        structure: sha256(&top["structure"], "structure")?,
        runes,
        max_length: u32::try_from(max_length).map_err(|error| error.to_string())?,
        shipped: match &top["shipped"] {
            Value::Null => None,
            named => Some(path(named, "shipped")?),
        },
        threads: Threads {
            replay: width("replay")?,
            witnesses: width("witnesses")?,
            walks: width("walks")?,
        },
        modes: settlement_flags(&top["modes"])?,
        seconds: Seconds {
            replay: limit("replay")?,
            witnesses: limit("witnesses")?,
            walk: limit("walk")?,
            relink: limit("relink")?,
            grace: limit("grace")?,
        },
    })
}

/// The shipped order in the form [`Shipped::write`] writes, whose first line counts the bytes of each text after it; bytes the counts leave over or that fall short of them are refused.
pub fn parse_shipped(input: &[u8]) -> Result<Shipped, String> {
    let end = input
        .iter()
        .position(|byte| *byte == b'\n')
        .ok_or("the shipped order has no first line")?;
    let (line, mut rest) = (&input[..end], &input[end + 1..]);
    let header = unique_json(line)
        .map_err(|error| format!("the shipped order's first line is not JSON: {error}"))?;
    if header.get("format").and_then(Value::as_str) != Some(SHIPPED_FORMAT) {
        return Err(format!(
            "the shipped order opens with no {SHIPPED_FORMAT} line"
        ));
    }
    let header = object(
        &header,
        "the shipped order's first line",
        &["format", "order", "contexts"],
    )?;
    let mut take = |counted: &Value, what: &str| {
        let size = counted
            .as_u64()
            .and_then(|size| usize::try_from(size).ok())
            .ok_or_else(|| format!("the shipped order counts {what} as {counted}"))?;
        if size > rest.len() {
            return Err(format!(
                "the shipped order ends short: {what} is {size} bytes, and {} are left",
                rest.len()
            ));
        }
        let (text, after) = rest.split_at(size);
        rest = after;
        String::from_utf8(text.to_vec()).map_err(|error| format!("{what} is not UTF-8: {error}"))
    };
    let order = take(&header["order"], "the order")?;
    let Value::Array(listed) = &header["contexts"] else {
        return Err("the shipped order's contexts are not a list".to_owned());
    };
    let mut contexts: Vec<(String, String)> = Vec::new();
    for entry in listed {
        let Some([Value::String(config), size]) = entry.as_array().map(Vec::as_slice) else {
            return Err(format!("the shipped order lists a context as {entry}"));
        };
        if contexts.iter().any(|(held, _)| held == config) {
            return Err(format!("the shipped order holds {config}'s context twice"));
        }
        contexts.push((config.clone(), take(size, &format!("{config}'s context"))?));
    }
    if !rest.is_empty() {
        return Err(format!(
            "the shipped order holds {} bytes past the texts its first line counts",
            rest.len()
        ));
    }
    Ok(Shipped { order, contexts })
}
