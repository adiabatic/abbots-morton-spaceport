//! The two requests of `ams-build build-tables`, parsed and held to their form, by functions the requests of the table gates and the ligature outgoing check are held to theirs by too ([`crate::table_build`] gives each field): a build's ([`parse_build`]) and a settle's ([`parse_settle`]). Every object holds exactly its fields and none twice, but for `every_set`, which a request may leave out ([`asks_every_set`]), every count is an integer that is checked before it is used, and what a request says twice (the configurations, the modes, the structure stamp, the dump's digest) must agree, so that no record is ever written under a key that describes another build.

use std::collections::BTreeSet;
use std::fmt;
use std::time::Duration;

use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::{Map, Number, Value};

use crate::markers::EVERY_SET;

pub const BUILD_FORMAT: &str = "ams-table-build-request/1";
pub const SETTLE_FORMAT: &str = "ams-table-settle-request/1";
/// `run_build.TABLE_REUSE_FORMAT`.
pub const REUSE_FORMAT: &str = "ams-table-reuse/1";

const BUILD_FIELDS: &[&str] = &[
    "format",
    "kernel",
    "relink_lock",
    "spec",
    "directory",
    "claims",
    "configs",
    "settlement_configs",
    "inputs",
    "threads",
    "scratch_beside_default",
    "modes",
    "seconds",
    "record",
    "reuse",
];
/// The field a request may leave out: whether the table [`EVERY_SET`] is built, checked or walked beside the configurations'.
pub const EVERY_SET_FIELD: &str = "every_set";
const SECONDS_FIELDS: &[&str] = &["kernel", "relink", "grace"];
const RECORD_FIELDS: &[&str] = &["structure", "code", "width", "runes"];
const REUSE_FIELDS: &[&str] = &["force", "lines"];
const SETTLE_FIELDS: &[&str] = &["format", "directory", "lines", "pending"];
const PENDING_FIELDS: &[&str] = &["format", "lines", "digests", "files"];
/// The lines of the table-reuse key, in the order `run_build.table_reuse_lines` writes them.
const KEY_LINES: &[&str] = &[
    "format",
    "spec",
    "binary",
    "structure",
    "driver",
    "configs",
    "modes",
];
/// The kernel's mode flags, in `kernel_exec.MODE_FLAGS`' order.
const MODE_FLAGS: &[&str] = &[
    "--candidacy-prospect",
    "--follower-prefer-slots-off",
    "--deep-classes-off",
];
/// The mode flags that pick how the engine settles (`kernel_exec.SettlementModes.flags`).
const SETTLEMENT_FLAGS: &[&str] = &["--candidacy-prospect", "--follower-prefer-slots-off"];
/// The most seconds a limit names, about four months: any is a [`Duration`] the clock can add.
const MOST_SECONDS: f64 = 1e7;
/// The widest table build: far past the configurations any caller names, which cap the width.
pub const MOST_THREADS: u64 = 1024;

/// A key's lines, or a record's digests or files: names with their values, in the document's order.
pub type Lines = Vec<(String, String)>;

/// How long each wait of a run lasts at most.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Limits {
    /// For the kernel's exit (`kernel_exec.build_tables_timeout`).
    pub kernel: Duration,
    /// For a build of the kernel to let go of the relink lock.
    pub relink: Duration,
    /// For everything else: an input to end, the kernel to exit once it has closed its output or been killed, its pipes to end once it has exited, a line or the answer to be taken, and, after a stop, the run to end.
    pub grace: Duration,
}

/// The table build's record for the timings journal (`run_build.TableBuildRecord`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    pub structure: String,
    pub code: String,
    pub width: u64,
    pub runes: u64,
}

impl Record {
    /// `TableBuildRecord.tokens`.
    pub fn tokens(&self) -> String {
        format!(
            "structure={} code={} width={} runes={}",
            self.structure, self.code, self.width, self.runes
        )
    }
}

/// What a build may reuse: the key of this build, and whether to run the kernel whatever the record says.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Reuse {
    pub force: bool,
    pub lines: Lines,
}

impl Reuse {
    pub fn line(&self, name: &str) -> &str {
        line_of(&self.lines, name)
    }
}

/// The value of `name` among `lines`, which a parsed key holds.
pub fn line_of<'l>(lines: &'l Lines, name: &str) -> &'l str {
    lines
        .iter()
        .find(|(held, _)| held == name)
        .map_or("", |(_, value)| value)
}

/// One parsed build request.
#[derive(Clone, Debug, PartialEq)]
pub struct Build {
    pub kernel: String,
    pub relink_lock: String,
    pub spec: String,
    pub directory: String,
    pub claims: String,
    pub configs: Vec<String>,
    pub settlement_configs: Vec<String>,
    /// The tables the build makes, in the order their answers come: `configs`', and then [`EVERY_SET`]'s when the request asks for it.
    pub tables: Vec<String>,
    pub inputs: Option<String>,
    pub threads: u64,
    pub scratch_beside_default: u64,
    pub modes: Vec<String>,
    pub limits: Limits,
    pub record: Option<Record>,
    pub reuse: Option<Reuse>,
}

impl Build {
    /// Whether the build makes the table [`EVERY_SET`].
    pub fn every_set(&self) -> bool {
        self.tables.len() > self.configs.len()
    }

    /// Every table the directory may keep: a table file of any other is deleted.
    pub fn kept(&self) -> Vec<String> {
        tables_of(&self.settlement_configs, self.every_set())
    }
}

/// The tables of `configs`, and then [`EVERY_SET`]'s when it is asked for.
pub fn tables_of(configs: &[String], every_set: bool) -> Vec<String> {
    let mut tables = configs.to_vec();
    tables.extend(every_set.then(|| EVERY_SET.to_owned()));
    tables
}

/// The record a green run leaves, as a build hands it over to be settled.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pending {
    pub lines: Lines,
    pub digests: Lines,
    pub files: Lines,
}

/// One parsed settle request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Settle {
    pub directory: String,
    /// The key as it stands at the settle.
    pub lines: Lines,
    pub pending: Pending,
}

/// The key under which `serde_json` hands a visitor a number past a machine integer as a map of its text, with the `arbitrary_precision` feature the kernel crate turns on.
const NUMBER: &str = "$serde_json::private::Number";

/// A JSON value whose objects each hold every key once, where `serde_json::Value` takes the last of a key given twice.
struct Unique(Value);

impl<'de> Deserialize<'de> for Unique {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct UniqueVisitor;

        impl<'de> Visitor<'de> for UniqueVisitor {
            type Value = Unique;

            fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                formatter.write_str("a JSON value")
            }

            fn visit_bool<E: de::Error>(self, value: bool) -> Result<Unique, E> {
                Ok(Unique(Value::Bool(value)))
            }

            fn visit_i64<E: de::Error>(self, value: i64) -> Result<Unique, E> {
                Ok(Unique(Value::from(value)))
            }

            fn visit_u64<E: de::Error>(self, value: u64) -> Result<Unique, E> {
                Ok(Unique(Value::from(value)))
            }

            fn visit_f64<E: de::Error>(self, value: f64) -> Result<Unique, E> {
                Number::from_f64(value)
                    .map(|number| Unique(Value::Number(number)))
                    .ok_or_else(|| de::Error::custom("a number is not finite"))
            }

            fn visit_str<E: de::Error>(self, value: &str) -> Result<Unique, E> {
                Ok(Unique(Value::from(value)))
            }

            fn visit_unit<E: de::Error>(self) -> Result<Unique, E> {
                Ok(Unique(Value::Null))
            }

            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Unique, A::Error> {
                let mut items = Vec::new();
                while let Some(Unique(item)) = seq.next_element()? {
                    items.push(item);
                }
                Ok(Unique(Value::Array(items)))
            }

            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
                let mut members = Map::new();
                while let Some(key) = map.next_key::<String>()? {
                    if key == NUMBER && members.is_empty() {
                        let text = map.next_value::<String>()?;
                        return text
                            .parse()
                            .map(|number| Unique(Value::Number(number)))
                            .map_err(de::Error::custom);
                    }
                    let Unique(value) = map.next_value()?;
                    if members.contains_key(&key) {
                        return Err(de::Error::custom(format!("an object holds {key:?} twice")));
                    }
                    members.insert(key, value);
                }
                Ok(Unique(Value::Object(members)))
            }
        }

        deserializer.deserialize_any(UniqueVisitor)
    }
}

/// The JSON document `text` holds, no object in it holding a key twice.
pub fn unique_json(text: &[u8]) -> Result<Value, String> {
    serde_json::from_slice::<Unique>(text)
        .map(|Unique(value)| value)
        .map_err(|error| error.to_string())
}

pub fn document(text: &[u8], format: &str, fields: &[&str]) -> Result<Map<String, Value>, String> {
    document_with(text, format, fields, &[])
}

/// [`document`], where the object may hold any of `optional` beside its fields.
pub fn document_with(
    text: &[u8],
    format: &str,
    fields: &[&str],
    optional: &[&str],
) -> Result<Map<String, Value>, String> {
    let value = unique_json(text).map_err(|error| format!("not an {format} request: {error}"))?;
    if value.get("format").and_then(Value::as_str) != Some(format) {
        return Err(format!(
            "not an {format} request: its format is {}",
            value
                .get("format")
                .map_or("absent".to_owned(), ToString::to_string)
        ));
    }
    object_with(&value, "the request", fields, optional)
}

/// Whether a request `top` was read from asks for the table [`EVERY_SET`]: its [`EVERY_SET_FIELD`], false when it is left out.
pub fn asks_every_set(top: &Map<String, Value>) -> Result<bool, String> {
    match top.get(EVERY_SET_FIELD) {
        None => Ok(false),
        Some(Value::Bool(asked)) => Ok(*asked),
        Some(_) => Err(format!("{EVERY_SET_FIELD} is not true or false")),
    }
}

/// `value` as an object holding exactly `fields`.
pub fn object(value: &Value, what: &str, fields: &[&str]) -> Result<Map<String, Value>, String> {
    object_with(value, what, fields, &[])
}

fn object_with(
    value: &Value,
    what: &str,
    fields: &[&str],
    optional: &[&str],
) -> Result<Map<String, Value>, String> {
    let Value::Object(members) = value else {
        return Err(format!("{what} is not an object"));
    };
    if let Some(missing) = fields.iter().find(|field| !members.contains_key(**field)) {
        return Err(format!("{what} has no {missing}"));
    }
    let known = |key: &str| fields.contains(&key) || optional.contains(&key);
    if let Some(unknown) = members.keys().find(|key| !known(key)) {
        return Err(format!(
            "{what} holds {unknown:?}, which it has no field for"
        ));
    }
    Ok(members.clone())
}

pub fn text(value: &Value, what: &str) -> Result<String, String> {
    match value {
        Value::String(text) if !text.is_empty() => Ok(text.clone()),
        _ => Err(format!("{what} is not a string that holds something")),
    }
}

/// A path: a string with no NUL, which no file system takes.
pub fn path(value: &Value, what: &str) -> Result<String, String> {
    let path = text(value, what)?;
    if path.contains('\0') {
        return Err(format!("{what} holds a NUL"));
    }
    Ok(path)
}

/// The kernel's path, which has a slash in it, since a bare name is run from `PATH`.
pub fn kernel_path(value: &Value) -> Result<String, String> {
    let kernel = path(value, "kernel")?;
    if !kernel.contains('/') {
        return Err(format!(
            "kernel is {kernel:?}, a bare name, which is hashed in this directory and run from PATH; give its path"
        ));
    }
    Ok(kernel)
}

/// A word of a command line's flag, a head's stamp or a `[t]` line's token: printable ASCII with no space, quotation mark or backslash, which JSON writes as it is.
pub fn word(value: &Value, what: &str) -> Result<String, String> {
    let word = text(value, what)?;
    if word
        .bytes()
        .all(|byte| (b'!'..=b'~').contains(&byte) && byte != b'"' && byte != b'\\')
    {
        Ok(word)
    } else {
        Err(format!(
            "{what} is {word:?}, not printable ASCII without a space, a quotation mark or a backslash"
        ))
    }
}

pub fn sha256(value: &Value, what: &str) -> Result<String, String> {
    let digest = text(value, what)?;
    if is_sha256(&digest) {
        Ok(digest)
    } else {
        Err(format!("{what} is {digest:?}, not a SHA-256"))
    }
}

/// Whether `text` is a SHA-256 as every writer here spells one: 64 lowercase hexadecimal digits.
pub fn is_sha256(text: &str) -> bool {
    text.len() == 64
        && text
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

pub fn count(value: &Value, what: &str, least: u64, most: u64) -> Result<u64, String> {
    value
        .as_u64()
        .filter(|count| (least..=most).contains(count))
        .ok_or_else(|| format!("{what} is {value}, not an integer from {least} to {most}"))
}

pub fn seconds(value: &Value, what: &str) -> Result<Duration, String> {
    value
        .as_f64()
        .filter(|seconds| *seconds > 0.0 && *seconds <= MOST_SECONDS)
        .map(Duration::from_secs_f64)
        .ok_or_else(|| {
            format!("{what} is {value}, not a number of seconds past 0 and up to {MOST_SECONDS}")
        })
}

/// Whether `name` is a configuration's token as this driver takes one: ASCII letters, digits, `_`, `-` and `+`, opening with a letter or a digit, so it is one part of a file's name, of a flag's list and of a line's label. The kernel holds the token to its own form.
pub fn is_config(name: &str) -> bool {
    name.starts_with(|first: char| first.is_ascii_alphanumeric())
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'+'))
}

/// A list of configurations, none twice in any case, since a volume may take two names that differ only in case for one file.
pub fn configs(value: &Value, what: &str) -> Result<Vec<String>, String> {
    let Value::Array(items) = value else {
        return Err(format!("{what} is not a list"));
    };
    let mut seen = BTreeSet::new();
    let mut names = Vec::new();
    for item in items {
        let name = text(item, &format!("an item of {what}"))?;
        if name.eq_ignore_ascii_case(EVERY_SET) {
            return Err(format!(
                "{what} names {name}, the table for every combination of the stylistic sets, which is no configuration: ask for it with {EVERY_SET_FIELD}"
            ));
        }
        if !is_config(&name) {
            return Err(format!("{what} names {name:?}, which is no configuration"));
        }
        if !seen.insert(name.to_ascii_lowercase()) {
            return Err(format!("{what} names {name} twice"));
        }
        names.push(name);
    }
    if names.is_empty() {
        return Err(format!("{what} names no configuration"));
    }
    Ok(names)
}

/// The table-reuse key `value`: exactly [`KEY_LINES`], each a string.
fn key(value: &Value, what: &str) -> Result<Lines, String> {
    let members = object(value, what, KEY_LINES)?;
    let mut lines = Vec::new();
    for (name, value) in &members {
        let Value::String(line) = value else {
            return Err(format!("{what}.{name} is not a string"));
        };
        lines.push((name.clone(), line.clone()));
    }
    if line_of(&lines, "format") != REUSE_FORMAT {
        return Err(format!("{what} is not an {REUSE_FORMAT} key"));
    }
    for name in ["spec", "binary", "structure", "driver"] {
        sha256(&members[name], &format!("{what}.{name}"))?;
    }
    Ok(lines)
}

/// The flags `value`, a request's `modes`, lists: each one of `known`, and none twice.
fn flags(value: &Value, known: &[&str]) -> Result<Vec<String>, String> {
    let Value::Array(items) = value else {
        return Err("modes is not a list".to_owned());
    };
    let mut flags: Vec<String> = Vec::new();
    for item in items {
        let flag = text(item, "an item of modes")?;
        if !known.contains(&flag.as_str()) {
            return Err(format!("modes holds {flag:?}, which is no mode flag"));
        }
        if flags.contains(&flag) {
            return Err(format!("modes holds {flag} twice"));
        }
        flags.push(flag);
    }
    Ok(flags)
}

/// The settlement flags a request's `modes` lists, all a kernel that builds no table takes.
pub fn settlement_flags(value: &Value) -> Result<Vec<String>, String> {
    flags(value, SETTLEMENT_FLAGS)
}

/// Parses a build's request.
pub fn parse_build(input: &[u8]) -> Result<Build, String> {
    let top = document_with(input, BUILD_FORMAT, BUILD_FIELDS, &[EVERY_SET_FIELD])?;
    let configs_named = configs(&top["configs"], "configs")?;
    let settlement_configs = configs(&top["settlement_configs"], "settlement_configs")?;
    if let Some(stray) = configs_named
        .iter()
        .find(|config| !settlement_configs.contains(config))
    {
        return Err(format!(
            "configs names {stray}, which settlement_configs does not, so the next build would delete its tables"
        ));
    }
    let inputs = match &top["inputs"] {
        Value::Null => None,
        stamp => Some(word(stamp, "inputs")?),
    };
    if inputs.as_deref() == Some(super::UNSTAMPED) {
        return Err(format!(
            "inputs is {:?}, the kernel's word for no stamp; a build with none gives null",
            super::UNSTAMPED
        ));
    }
    let modes = flags(&top["modes"], MODE_FLAGS)?;
    let limits = object(&top["seconds"], "seconds", SECONDS_FIELDS)?;
    let limits = Limits {
        kernel: seconds(&limits["kernel"], "seconds.kernel")?,
        relink: seconds(&limits["relink"], "seconds.relink")?,
        grace: seconds(&limits["grace"], "seconds.grace")?,
    };
    let threads = count(&top["threads"], "threads", 1, MOST_THREADS)?;
    let record = match &top["record"] {
        Value::Null => None,
        record => {
            let record = object(record, "record", RECORD_FIELDS)?;
            Some(Record {
                structure: sha256(&record["structure"], "record.structure")?,
                code: word(&record["code"], "record.code")?,
                width: count(&record["width"], "record.width", 1, MOST_THREADS)?,
                runes: count(&record["runes"], "record.runes", 0, u64::from(u32::MAX))?,
            })
        }
    };
    if record
        .as_ref()
        .is_some_and(|record| record.width != threads)
    {
        return Err("record.width is not the build's threads".to_owned());
    }
    let reuse = match &top["reuse"] {
        Value::Null => None,
        reuse => {
            let reuse = object(reuse, "reuse", REUSE_FIELDS)?;
            let Value::Bool(force) = reuse["force"] else {
                return Err("reuse.force is not true or false".to_owned());
            };
            Some(Reuse {
                force,
                lines: key(&reuse["lines"], "reuse.lines")?,
            })
        }
    };
    if let Some(reuse) = &reuse {
        if inputs.is_none() {
            return Err(
                "reuse is asked for by a build with no inputs, which keeps no windows to reuse"
                    .to_owned(),
            );
        }
        let Some(record) = &record else {
            return Err("reuse is asked for by a build with no record".to_owned());
        };
        for (name, held) in [
            ("structure", record.structure.clone()),
            ("configs", configs_named.join(",")),
            ("modes", modes.join(",")),
        ] {
            if reuse.line(name) != held {
                return Err(format!(
                    "reuse.lines.{name} is {:?}, where the request's own is {held:?}",
                    reuse.line(name)
                ));
            }
        }
    }
    Ok(Build {
        kernel: kernel_path(&top["kernel"])?,
        relink_lock: path(&top["relink_lock"], "relink_lock")?,
        spec: path(&top["spec"], "spec")?,
        directory: path(&top["directory"], "directory")?,
        claims: path(&top["claims"], "claims")?,
        tables: tables_of(&configs_named, asks_every_set(&top)?),
        configs: configs_named,
        settlement_configs,
        inputs,
        threads,
        scratch_beside_default: count(
            &top["scratch_beside_default"],
            "scratch_beside_default",
            0,
            MOST_THREADS,
        )?,
        modes,
        limits,
        record,
        reuse,
    })
}

/// A record's mapping of names to SHA-256s.
pub fn digests(value: &Value, what: &str) -> Result<Lines, String> {
    let Value::Object(members) = value else {
        return Err(format!("{what} is not an object"));
    };
    members
        .iter()
        .map(|(name, digest)| Ok((name.clone(), sha256(digest, &format!("{what}.{name}"))?)))
        .collect()
}

/// Parses a settle's request.
pub fn parse_settle(input: &[u8]) -> Result<Settle, String> {
    let top = document(input, SETTLE_FORMAT, SETTLE_FIELDS)?;
    let pending = object(&top["pending"], "pending", PENDING_FIELDS)?;
    if pending["format"].as_str() != Some(REUSE_FORMAT) {
        return Err(format!("pending is not an {REUSE_FORMAT} record"));
    }
    let pending = Pending {
        lines: key(&pending["lines"], "pending.lines")?,
        digests: digests(&pending["digests"], "pending.digests")?,
        files: digests(&pending["files"], "pending.files")?,
    };
    let configs: Vec<&str> = line_of(&pending.lines, "configs").split(',').collect();
    let digested: Vec<&str> = pending
        .digests
        .iter()
        .map(|(config, _)| config.as_str())
        .collect();
    let own = digested.strip_suffix(&[EVERY_SET]).unwrap_or(&digested);
    if configs != own || !configs.iter().all(|config| is_config(config)) {
        return Err(format!(
            "pending.digests holds {digested:?}, where pending.lines.configs names {configs:?}"
        ));
    }
    Ok(Settle {
        directory: path(&top["directory"], "directory")?,
        lines: key(&top["lines"], "lines")?,
        pending,
    })
}
