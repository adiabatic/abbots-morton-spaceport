//! The snapshot of an accepted build, as `engine/review/snapshot.py` lays it out: `ams-sweep snapshot-take <request> [--lifeline=<path>]` takes one ([`take`]) into a home that holds the accepted snapshots, `ams-sweep snapshot-load <directory>` checks one and writes its record ([`load`]), and `ams-sweep snapshot-install <directory> <home>` installs one taken elsewhere, as the remake does (`snapshot.install`, [`install`]). The accept's sweep reads the current one through [`current`] and [`load`] ([`crate::accept_sweep`]). `snapshot.py`'s docstring says what a snapshot holds and why, and this module is its specification in the crate. `engine/tools/snapshot_exec.py` runs the three subcommands beside the Python.
//!
//! **What a take holds that Python's does not.** A snapshot this crate takes of a build and one `snapshot.take` takes of it hold the same files, the same record but for `taken_at`, and the same digest, and so get the same directory name; the bytes of their gzipped files differ, since this crate packs with `miniz_oxide` ([`crate::gzip::pack_best`]) and Python with the zlib it links, while their unpacked bytes are the same. That is the snapshot format's own rule: the record and the digest cover each file's unpacked content and record no packed byte, so each implementation reads the other's snapshots as its own.
//!
//! **The take request.** One JSON object, [`TAKE_REQUEST_FORMAT`], with exactly these fields: `tables`, the build directory, and `home`, the snapshots' home, each as Python's `str(Path)` writes it; `spec`, the `ams-spec/1` dump `kernel_io.write_spec` writes of the spec the build was loaded from, which spells the certificates; `configs`, the configurations to take, distinct and none empty (`tablediff.SETTLED_CONFIGS` for every snapshot the accept takes); `source`, the record's `source`, the build directory relative to the checkout as `snapshot._relative` writes it; and `python`, the record's `python` (`platform.python_version()` of the caller). The crate resolves no path of its own.
//!
//! **The take** is `snapshot.take`'s, step for step. Every configuration's settlement and join tables, the font and `kern.tsv` must be in the build directory, and the spec must read, before anything is written. The home is made, and a staging directory `.taking-<suffix>` (mode 0700) under it. For each configuration in order: its windows head and head file are read as the table diff reads a build's ([`crate::table_diff`]), and the head line's rules must be the settlement table's rules, input for input (`snapshot._rule_inputs`: the first field of every line that is no comment, no column line and not blank); its certificates are spelled over the spec and written gzipped, one `{"rule", "text", "under"}` line a rule (`snapshot._write_certificates`, `certificate_text`), a guard certificate's marker and configuration dropped and the configuration kept as `under`; its two tables are gzipped ([`crate::gzip::pack_best`]); and its windows output is placed under `windows/`, the head file and every part as a hard link to the build's file, or a copy where no link can be made, and the head's own bytes as they were read, then checked as [`load`] checks it. Every head must carry one tables' stamp. Then the font is copied, `kern.tsv` gzipped, the record written, `json.dumps(record, indent=1)` and a newline, with each file's content's SHA-256 and length read back from the staging directory, and the staging directory installed ([`install`]): checked as [`load`] checks a snapshot, renamed to the first [`DIGEST_NAME_LENGTH`] hex digits of its digest (mode 0755), or deleted where a directory there already reads as that snapshot, one there that does not read being deleted first; `current` pointed at it through `.current.partial`; and every other snapshot directory but the one `current` named before deleted. A refusal anywhere before the install deletes the staging directory and leaves the home as it was. With `--lifeline`, the caller's end deletes the staging directory and ends the process at once, except inside the install's rename, `current` and deletions, which finish first ([`crate::lifeline`]).
//!
//! **The answer** to a take is one JSON line, [`TAKE_ANSWER_FORMAT`]: `{"format", "directory", "record"}`, the installed directory, as the home joined with its name, and its record as [`load`] read it. A load's is [`LOAD_ANSWER_FORMAT`]: `{"format", "record"}`, and an install's is a take's with [`INSTALL_ANSWER_FORMAT`].
//!
//! **The digest** is `snapshot._digest`'s: the SHA-256 of the record's format, tables' stamp, configurations, each file's content SHA-256 and each configuration's windows `table_digest`, written as `json.dumps(..., sort_keys=True, separators=(",", ":"))`. A file's content is its unpacked bytes for a name ending in `.gz` and its own bytes otherwise, so the packed bytes, which are `miniz_oxide`'s here and zlib's in Python, are recorded nowhere ([`crate::gzip`]).
//!
//! **What this refuses that `snapshot.py` reads.** A `current` file that names no snapshot directory under its home, which `snapshot.current` takes as none, so a take or install would keep no previous snapshot and prune the rest, or that is not UTF-8, on which it raises ([`current`]); a record whose `taken_at` is neither a string nor null; a record whose file `bytes` is not written as an integer (Python's `==` takes `1234.0` and `true` for a length); a record holding a float elsewhere in what its digest hashes; a file entry that is not an object; a configuration that is not a name; a settlement table holding a carriage return or bytes that are not UTF-8; a head line naming another configuration, carrying certificates that do not count its rules, or holding a key twice; a head file stamp naming another file than the configuration's own; and what [`crate::windows`] and [`crate::gzip`] refuse. The writers write none of these.

use std::fs;
use std::io::Write as _;
use std::os::unix::fs::{DirBuilderExt as _, PermissionsExt as _};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use ams_kernel::certificate::GUARD_MARKER;
use serde_json::{Map, Value};

use crate::gzip;
use crate::pyform::{Json, sha256_hex};
use crate::pystr;
use crate::table_diff::{Spelling, record, string_of};
use crate::windows;

/// `snapshot.SNAPSHOT_FORMAT`.
pub const SNAPSHOT_FORMAT: &str = "ams-review-snapshot/6";

/// The value of a take request's `format` key.
pub const TAKE_REQUEST_FORMAT: &str = "ams-snapshot-take-request/1";

/// The value of a take answer's `format` key.
pub const TAKE_ANSWER_FORMAT: &str = "ams-snapshot-take/1";

/// The value of a load answer's `format` key.
pub const LOAD_ANSWER_FORMAT: &str = "ams-snapshot-load/1";

/// The value of an install answer's `format` key.
pub const INSTALL_ANSWER_FORMAT: &str = "ams-snapshot-install/1";

/// `snapshot.RECORD_NAME`, `CURRENT_NAME`, `FONT_NAME`, `KERN_SOURCE`, `KERN_NAME` and `WINDOWS_DIR`.
pub const RECORD_NAME: &str = "snapshot.json";
const CURRENT_NAME: &str = "current";
pub const FONT_NAME: &str = "Senior-Regular.otf";
const KERN_SOURCE: &str = "kern.tsv";
const KERN_NAME: &str = "kern.tsv.gz";
pub const WINDOWS_DIR: &str = "windows";

/// `snapshot.DIGEST_NAME_LENGTH`.
pub const DIGEST_NAME_LENGTH: usize = 12;

/// What mends a snapshot in another format, and a build that does not read.
const TAKE_REMEDY: &str = "take a new one with `uv run python -m engine.review.snapshot take`";
const REBUILD: &str = "run `uv run python -m engine.pipeline.run_build`";

const TAKE_FIELDS: &[&str] = &[
    "format", "tables", "home", "spec", "configs", "source", "python",
];

pub fn settlement_name(config: &str) -> String {
    format!("settlement-{config}.tsv.gz")
}

pub fn joins_name(config: &str) -> String {
    format!("joins-{config}.tsv.gz")
}

pub fn certificates_name(config: &str) -> String {
    format!("certificates-{config}.ndjson.gz")
}

/// A snapshot directory [`load`] has checked, with its record as it reads.
#[derive(Clone, Debug)]
pub struct Snapshot {
    pub directory: PathBuf,
    pub record: Map<String, Value>,
}

impl Snapshot {
    pub fn digest(&self) -> &str {
        self.record
            .get("digest")
            .and_then(Value::as_str)
            .expect("read_record checks the digest")
    }

    pub fn taken_at(&self) -> Option<&str> {
        self.record.get("taken_at").and_then(Value::as_str)
    }

    pub fn configs(&self) -> Vec<String> {
        configs_of(&self.record).expect("a read record lists its configurations")
    }

    pub fn font(&self) -> PathBuf {
        self.directory.join(FONT_NAME)
    }

    pub fn windows(&self) -> PathBuf {
        self.directory.join(WINDOWS_DIR)
    }
}

fn display(path: &Path) -> String {
    path.display().to_string()
}

/// A record's configurations: none for a record with none, and a refusal for a value that is not a list of names.
fn configs_of(record: &Map<String, Value>) -> Result<Vec<String>, String> {
    match record.get("configs") {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(configs)) => configs
            .iter()
            .map(|config| config.as_str().map(str::to_owned))
            .collect::<Option<Vec<String>>>()
            .ok_or_else(|| "lists a configuration that is not a name".to_owned()),
        Some(_) => Err("lists no configurations".to_owned()),
    }
}

/// The SHA-256 and length of a snapshot file's content (`snapshot._content`): its unpacked bytes for a name ending in `.gz`, its own bytes otherwise.
fn content(path: &Path) -> Result<(String, u64), String> {
    let shown = display(path);
    let bytes = fs::read(path).map_err(|error| format!("{shown}: {error}"))?;
    let bytes = if path.to_string_lossy().ends_with(".gz") {
        gzip::gunzip(&bytes).map_err(|error| format!("{shown}: {error}"))?
    } else {
        bytes
    };
    Ok((
        sha256_hex(&bytes),
        u64::try_from(bytes.len()).expect("a length fits"),
    ))
}

/// The record's digest (`snapshot._digest`), as the module docstring says.
fn digest(record: &Map<String, Value>) -> Result<String, String> {
    let null = Value::Null;
    let files: Map<String, Value> = match record.get("files") {
        Some(Value::Object(files)) => {
            let mut sorted: Vec<(&String, &Value)> = files.iter().collect();
            sorted.sort_by(|left, right| left.0.cmp(right.0));
            sorted
                .into_iter()
                .map(|(name, entry)| (name.clone(), entry.get("sha256").unwrap_or(&null).clone()))
                .collect()
        }
        _ => Map::new(),
    };
    let windows: Map<String, Value> = match record.get("windows") {
        Some(Value::Object(windows)) => {
            let mut sorted: Vec<(&String, &Value)> = windows.iter().collect();
            sorted.sort_by(|left, right| left.0.cmp(right.0));
            sorted
                .into_iter()
                .map(|(config, entry)| {
                    let digest = match entry {
                        Value::Object(entry) => entry.get("table_digest").unwrap_or(&null).clone(),
                        _ => Value::Null,
                    };
                    (config.clone(), digest)
                })
                .collect()
        }
        _ => Map::new(),
    };
    let mut canonical = Map::new();
    canonical.insert(
        "format".into(),
        record.get("format").unwrap_or(&null).clone(),
    );
    canonical.insert(
        "tables_stamp".into(),
        record.get("tables_stamp").unwrap_or(&null).clone(),
    );
    canonical.insert(
        "configs".into(),
        record.get("configs").unwrap_or(&null).clone(),
    );
    canonical.insert("files".into(), Value::Object(files));
    canonical.insert("windows".into(), Value::Object(windows));
    let mut text = String::new();
    crate::review_corpus::sorted_json(&Value::Object(canonical), &mut text)
        .map_err(|_| "holds a number its writer never writes".to_owned())?;
    Ok(sha256_hex(text.as_bytes()))
}

/// The current UTC time to the second, as `snapshot.utc_now` writes it.
pub fn utc_now() -> String {
    let seconds = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |since| since.as_secs());
    let seconds = i64::try_from(seconds).expect("a time before 2^63 seconds");
    let (year, month, day) = crate::review_corpus::civil(seconds.div_euclid(86_400));
    let within = seconds.rem_euclid(86_400);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        within / 3600,
        within / 60 % 60,
        within % 60
    )
}

/// `config`'s windows output in `windows`, a snapshot's [`WINDOWS_DIR`], checked by its head (`snapshot._check_windows`): the head reads, its head file is the one its stamps name and reads, every part it lists is there at the size it records, and its tables' stamp is `stamp`. Returns its `table_digest` stamp.
fn check_windows(windows: &Path, config: &str, stamp: Option<&str>) -> Result<String, String> {
    let shown = display(windows);
    let output = windows::Output::open(windows, config)
        .and_then(|output| output.head_line().map(|_| output))
        .map_err(|error| {
            format!("{shown}'s {config} windows rows are not the ones their head records: {error}")
        })?;
    let inputs = output.head.inputs.as_str();
    if Some(inputs) != stamp {
        return Err(format!(
            "{shown}'s {config} windows head is stamped {}, not {}",
            pystr::repr(inputs),
            pystr::repr_option(stamp)
        ));
    }
    match output.head.stamp(windows::TABLE_DIGEST_STAMP) {
        Some(digest) if !digest.is_empty() => Ok(digest.to_owned()),
        _ => Err(format!(
            "{shown}'s {config} windows head records no {}",
            windows::TABLE_DIGEST_STAMP
        )),
    }
}

/// The record in `directory`'s `snapshot.json`, read but not checked against the directory's files: the crate's one reader of a snapshot's record, which [`load`] goes on to check and the corpus build reads a snapshot `snapshot.load` has checked through ([`crate::review_corpus`]). The record must be an object in [`SNAPSHOT_FORMAT`] whose `digest` is a string, `taken_at` a string or null, and `configs` a list of names or null; anything else is refused.
pub fn read_record(directory: &Path) -> Result<Snapshot, String> {
    let record_path = directory.join(RECORD_NAME);
    let shown = display(&record_path);
    let text = fs::read_to_string(&record_path)
        .map_err(|error| format!("{shown} does not read: {error}"))?;
    let value: Value =
        serde_json::from_str(&text).map_err(|error| format!("{shown} does not read: {error}"))?;
    let found = match &value {
        Value::Object(record) => record.get("format"),
        _ => None,
    };
    if found.and_then(Value::as_str) != Some(SNAPSHOT_FORMAT) {
        return Err(wrong_format(directory, found));
    }
    let Value::Object(record) = value else {
        unreachable!("a record with a format is an object")
    };
    configs_of(&record).map_err(|error| format!("{shown} {error}"))?;
    if !record.get("digest").is_some_and(Value::is_string) {
        return Err(format!("{shown} records no digest"));
    }
    if !matches!(
        record.get("taken_at"),
        None | Some(Value::Null | Value::String(_))
    ) {
        return Err(format!("{shown} records a taken_at that is not a time"));
    }
    Ok(Snapshot {
        directory: directory.to_owned(),
        record,
    })
}

/// Reads the snapshot in `directory` and checks it, as `snapshot.load` does: the record is in [`SNAPSHOT_FORMAT`], every file it names is there with the content it records, every configuration it lists has its three files and windows rows whose head records the `table_digest` and tables' stamp the record does, the font and the kern table are there, and the digest is the record's own.
pub fn load(directory: &Path) -> Result<Snapshot, String> {
    let read = read_record(directory)?;
    let record = read.record;
    let record_path = directory.join(RECORD_NAME);
    let shown = display(&record_path);
    let Some(Value::Object(files)) = record.get("files") else {
        return Err(format!("{shown} names no files"));
    };
    let configs = configs_of(&record).expect("read_record checks the configurations");
    let mut required: Vec<String> = vec![FONT_NAME.to_owned(), KERN_NAME.to_owned()];
    for config in &configs {
        required.extend([
            settlement_name(config),
            joins_name(config),
            certificates_name(config),
        ]);
    }
    let mut missing: Vec<String> = required
        .into_iter()
        .filter(|name| !files.contains_key(name))
        .collect();
    missing.sort();
    missing.dedup();
    if !missing.is_empty() {
        return Err(format!("{shown} names none of {}", missing.join(", ")));
    }
    let mut names: Vec<&String> = files.keys().collect();
    names.sort();
    for name in names {
        let path = directory.join(name);
        if !path.is_file() {
            return Err(format!("{} is missing", display(&path)));
        }
        let entry = &files[name];
        let recorded = (
            entry.get("sha256").and_then(Value::as_str),
            entry.get("bytes").and_then(Value::as_u64),
        );
        let held = content(&path).ok();
        let same = match (&held, recorded) {
            (Some((sha, length)), (Some(recorded_sha), Some(recorded_length))) => {
                sha == recorded_sha && *length == recorded_length
            }
            _ => false,
        };
        if !same {
            return Err(format!(
                "{} is not the file {RECORD_NAME} records",
                display(&path)
            ));
        }
    }
    let windows_record = match record.get("windows") {
        Some(Value::Object(windows)) => Some(windows),
        _ => None,
    };
    let every = windows_record.is_some_and(|windows| {
        let mut held: Vec<&String> = windows.keys().collect();
        held.sort();
        let mut wanted: Vec<&String> = configs.iter().collect();
        wanted.sort();
        held == wanted
    });
    let Some(windows_record) = windows_record.filter(|_| every) else {
        return Err(format!(
            "{shown} does not record every configuration's windows rows"
        ));
    };
    let computed = digest(&record).map_err(|error| format!("{shown} {error}"))?;
    if record.get("digest").and_then(Value::as_str) != Some(computed.as_str()) {
        return Err(format!(
            "{shown}'s digest is not the digest of what it records"
        ));
    }
    let stamp = record.get("tables_stamp").and_then(Value::as_str);
    let windows_dir = directory.join(WINDOWS_DIR);
    for config in &configs {
        let recorded = match &windows_record[config] {
            Value::Object(entry) => entry.get("table_digest").and_then(Value::as_str),
            _ => None,
        };
        if Some(check_windows(&windows_dir, config, stamp)?.as_str()) != recorded {
            return Err(format!(
                "{}'s {config} windows rows are not the ones {RECORD_NAME} records",
                display(&windows_dir)
            ));
        }
    }
    Ok(Snapshot {
        directory: directory.to_owned(),
        record,
    })
}

/// The refusal of a record in another format than [`SNAPSHOT_FORMAT`], which names the format it is in as Python's `repr` writes it.
fn wrong_format(directory: &Path, found: Option<&Value>) -> String {
    let found = match found {
        None | Some(Value::Null) => "None".to_owned(),
        Some(Value::String(text)) => pystr::repr(text),
        Some(other) => other.to_string(),
    };
    format!(
        "{} is a {found} snapshot, and this reader reads only {SNAPSHOT_FORMAT}; {TAKE_REMEDY}",
        display(directory)
    )
}

/// Whether `name` is a snapshot directory's name: [`DIGEST_NAME_LENGTH`] lowercase hex digits.
fn is_snapshot_name(name: &str) -> bool {
    name.len() == DIGEST_NAME_LENGTH
        && name
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

/// The directory the `current` file under `home` names (`snapshot.current`), or none when there is no such file. A `current` that does not read, is not UTF-8, or names no snapshot directory there, one with a record, is refused, naming the file and what mends it: `snapshot.current` takes a name that names nothing as none and raises on bytes that are not UTF-8, and a take or install that took such a `current` as none would keep no previous snapshot and prune every other directory, the accepted one among them.
pub fn current(home: &Path) -> Result<Option<PathBuf>, String> {
    let path = home.join(CURRENT_NAME);
    let shown = display(&path);
    let remedy = format!(
        "point it at a snapshot directory under {} or delete it",
        display(home)
    );
    let bytes = match fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(format!("{shown} does not read ({error}); {remedy}")),
    };
    let text = String::from_utf8(bytes)
        .map_err(|error| format!("{shown} is not UTF-8 ({error}); {remedy}"))?;
    let name = text.trim();
    let directory = home.join(name);
    if !is_snapshot_name(name) || !directory.join(RECORD_NAME).is_file() {
        return Err(format!(
            "{shown} names {name:?}, which is no snapshot directory under {}; {remedy}",
            display(home)
        ));
    }
    Ok(Some(directory))
}

/// The name of the snapshot directory `current` under `home` names, or none ([`current`]).
fn current_name(home: &Path) -> Result<Option<String>, String> {
    Ok(current(home)?.and_then(|path| {
        path.file_name()
            .and_then(|name| name.to_str())
            .map(str::to_owned)
    }))
}

/// Points `current` under `home` at `name` through a staging file renamed into place (`snapshot._point`).
fn point(home: &Path, name: &str) -> Result<(), String> {
    let staging = home.join(format!(".{CURRENT_NAME}.partial"));
    fs::write(&staging, format!("{name}\n"))
        .map_err(|error| format!("{}: {error}", display(&staging)))?;
    fs::rename(&staging, home.join(CURRENT_NAME))
        .map_err(|error| format!("{}: {error}", display(&staging)))
}

/// Deletes every snapshot directory under `home` but those `keep` names (`snapshot._prune`), in name order, and returns their names.
fn prune(home: &Path, keep: &[&str]) -> Result<Vec<String>, String> {
    let mut names: Vec<String> = Vec::new();
    for entry in fs::read_dir(home).map_err(|error| format!("{}: {error}", display(home)))? {
        let entry = entry.map_err(|error| format!("{}: {error}", display(home)))?;
        if let Ok(name) = entry.file_name().into_string() {
            names.push(name);
        }
    }
    names.sort();
    let mut removed = Vec::new();
    for name in names {
        let path = home.join(&name);
        if path.is_dir() && is_snapshot_name(&name) && !keep.contains(&name.as_str()) {
            fs::remove_dir_all(&path).map_err(|error| format!("{}: {error}", display(&path)))?;
            removed.push(name);
        }
    }
    Ok(removed)
}

/// Moves the snapshot in `directory`, which must read ([`load`]), into `home` under the first [`DIGEST_NAME_LENGTH`] hex digits of its digest and makes it current (`snapshot.install`), as the module docstring says. `directory` must be on the file system that holds `home`. The rename, `current` and the deletions run under the lifeline's commit lock ([`crate::lifeline::hold`]).
pub fn install(directory: &Path, home: &Path) -> Result<Snapshot, String> {
    let staged = load(directory)?;
    fs::create_dir_all(home).map_err(|error| format!("{}: {error}", display(home)))?;
    let previous = current_name(home)?;
    let name = staged.digest()[..DIGEST_NAME_LENGTH].to_owned();
    let installed = home.join(&name);
    if installed.exists() && load(&installed).is_err() {
        fs::remove_dir_all(&installed)
            .map_err(|error| format!("{}: {error}", display(&installed)))?;
    }
    let mut held = crate::lifeline::hold();
    if installed.exists() {
        fs::remove_dir_all(&staged.directory)
            .map_err(|error| format!("{}: {error}", display(&staged.directory)))?;
    } else {
        fs::set_permissions(&staged.directory, fs::Permissions::from_mode(0o755))
            .and_then(|()| fs::rename(&staged.directory, &installed))
            .map_err(|error| format!("{}: {error}", display(&staged.directory)))?;
    }
    *held = None;
    point(home, &name)?;
    let mut keep = vec![name.as_str()];
    if let Some(previous) = previous.as_deref() {
        keep.push(previous);
    }
    prune(home, &keep)?;
    drop(held);
    load(&installed)
}

// ---------------------------------------------------------------- the take

/// One parsed take request, as the module docstring says.
#[derive(Debug, PartialEq, Eq)]
pub struct TakeRequest {
    pub tables: PathBuf,
    pub home: PathBuf,
    pub spec: String,
    pub configs: Vec<String>,
    pub source: String,
    pub python: String,
}

fn nonempty_string(value: &Value, what: &str) -> Result<String, String> {
    let text = string_of(value, what)?;
    if text.is_empty() {
        return Err(format!("{what} is empty"));
    }
    Ok(text.to_owned())
}

/// Parses a take request.
pub fn parse_take_request(text: &str) -> Result<TakeRequest, String> {
    let value: Value = serde_json::from_str(text)
        .map_err(|error| format!("not an {TAKE_REQUEST_FORMAT} request: {error}"))?;
    let fields = record(&value, "the request", TAKE_FIELDS)?;
    if fields["format"].as_str() != Some(TAKE_REQUEST_FORMAT) {
        return Err(format!(
            "not an {TAKE_REQUEST_FORMAT} request: its format is {}",
            fields["format"]
        ));
    }
    let mut configs: Vec<String> = Vec::new();
    for config in crate::table_diff::list_of(&fields["configs"], "configs")? {
        let config = nonempty_string(config, "a configuration")?;
        if config.contains(['/', '\t', '\n', '\r']) {
            return Err(format!("{config:?} is not a configuration's name"));
        }
        if configs.contains(&config) {
            return Err(format!("configs lists {config} a second time"));
        }
        configs.push(config);
    }
    Ok(TakeRequest {
        tables: PathBuf::from(nonempty_string(&fields["tables"], "tables")?),
        home: PathBuf::from(nonempty_string(&fields["home"], "home")?),
        spec: nonempty_string(&fields["spec"], "spec")?,
        configs,
        source: string_of(&fields["source"], "source")?.to_owned(),
        python: string_of(&fields["python"], "python")?.to_owned(),
    })
}

/// The input of each rule of a settlement table in rule order (`snapshot._rule_inputs`): the first field of every line that is no comment, no column line and not blank, the line's newline included where it holds no tab, as Python's `split` leaves it.
fn rule_inputs(path: &Path) -> Result<Vec<String>, String> {
    let shown = display(path);
    let bytes = fs::read(path).map_err(|error| format!("{shown}: {error}"))?;
    let text = String::from_utf8(bytes).map_err(|error| format!("{shown}: not UTF-8 ({error})"))?;
    if text.contains('\r') {
        return Err(format!("{shown}: a line holds a carriage return"));
    }
    let mut inputs = Vec::new();
    for line in text.split_inclusive('\n') {
        if line.starts_with('#') || line.starts_with("input\t") || line.trim().is_empty() {
            continue;
        }
        inputs.push(line.split('\t').next().unwrap_or(line).to_owned());
    }
    Ok(inputs)
}

/// One configuration's certificates file's text (`snapshot._write_certificates` over `certificates_of`): a line a rule, the certificate's tokens spelled over the spec, a guard certificate's marker and configuration dropped and the configuration kept as `under`.
fn certificates_text(
    spelling: &Spelling,
    config: &str,
    certificates: &[Vec<String>],
) -> Result<String, String> {
    let mut text = String::new();
    for (index, tokens) in certificates.iter().enumerate() {
        let (under, tokens): (Option<&String>, &[String]) =
            if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
                (tokens.get(1), tokens.get(2..).unwrap_or(&[]))
            } else {
                (None, tokens.as_slice())
            };
        let spelled = if tokens.is_empty() {
            None
        } else {
            Some(spelling.spell(tokens).map_err(|error| {
                format!(
                    "{config}: rule {index}'s certificate {} does not spell out ({error})",
                    pystr::repr_list(tokens)
                )
            })?)
        };
        let line = Json::Map(vec![
            ("rule".into(), Json::int(index)),
            (
                "text".into(),
                spelled.map_or(Json::Null, |points| {
                    Json::List(
                        points
                            .into_iter()
                            .map(|point| Json::Int(i64::from(point)))
                            .collect(),
                    )
                }),
            ),
            ("under".into(), Json::opt_str(under.cloned())),
        ]);
        text.push_str(&line.compact());
        text.push('\n');
    }
    Ok(text)
}

fn write_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    fs::write(path, bytes).map_err(|error| format!("{}: {error}", display(path)))
}

/// Gzips the file at `source` into `target` ([`gzip::pack_best`], `snapshot._gzip_copy`).
fn gzip_copy(source: &Path, target: &Path) -> Result<(), String> {
    let bytes = fs::read(source).map_err(|error| format!("{}: {error}", display(source)))?;
    write_file(target, &gzip::pack_best(&bytes))
}

/// Puts `source` at `target` as a hard link, or as a copy of its bytes where no link can be made (`snapshot._place`, whose `shutil.copyfile` copies the bytes alone), streamed through a buffer of [`COPY_BYTES`], since a windows part is a hundred megabytes and more.
fn place(source: &Path, target: &Path) -> Result<(), String> {
    if fs::hard_link(source, target).is_ok() {
        return Ok(());
    }
    let mut reader =
        fs::File::open(source).map_err(|error| format!("{}: {error}", display(source)))?;
    let mut writer =
        fs::File::create(target).map_err(|error| format!("{}: {error}", display(target)))?;
    let mut buffer = vec![0u8; COPY_BYTES];
    loop {
        let read = std::io::Read::read(&mut reader, &mut buffer)
            .map_err(|error| format!("{}: {error}", display(source)))?;
        if read == 0 {
            return Ok(());
        }
        writer
            .write_all(&buffer[..read])
            .map_err(|error| format!("{}: {error}", display(target)))?;
    }
}

/// The buffer a copy of a windows part streams through (`snapshot._COPY_CHUNK`).
const COPY_BYTES: usize = 1 << 20;

/// Places `config`'s windows output from `tables` into `target` (`snapshot._take_windows`): every part its head lists and its head file as [`place`] puts them, then the head's own bytes as they were read; and checks what was placed as [`load`] does. Returns its `table_digest` stamp.
fn take_windows(tables: &Path, target: &Path, config: &str, stamp: &str) -> Result<String, String> {
    let placed = || -> Result<(), String> {
        let head_path = tables.join(windows::head_name(config));
        let raw =
            fs::read(&head_path).map_err(|error| format!("{}: {error}", display(&head_path)))?;
        let text = String::from_utf8(raw.clone())
            .map_err(|error| format!("{}: not UTF-8 ({error})", display(&head_path)))?;
        let head = windows::parse_head(&head_path.to_string_lossy(), &text)?;
        let named = head
            .stamps
            .get(windows::HEAD_FILE_STAMP)
            .and_then(|stamp| stamp.get("name"))
            .and_then(Value::as_str);
        if named != Some(windows::head_file_name(config).as_str()) {
            return Err(format!(
                "its head names no head file {} in its `{}` stamp",
                windows::head_file_name(config),
                windows::HEAD_FILE_STAMP
            ));
        }
        for name in std::iter::once(windows::head_file_name(config))
            .chain(head.parts().map(|part| part.name.clone()))
        {
            place(&tables.join(&name), &target.join(&name))?;
        }
        write_file(&target.join(windows::head_name(config)), &raw)
    };
    placed().map_err(|error| {
        format!(
            "{}'s {config} windows rows do not read ({error}); {REBUILD}",
            display(tables)
        )
    })?;
    check_windows(target, config, Some(stamp))
}

/// A new staging directory under `home`, `.taking-` and a suffix no other directory there has, made with mode 0700 as `tempfile.mkdtemp` makes one.
fn staging_directory(home: &Path) -> Result<PathBuf, String> {
    let seed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |since| since.subsec_nanos())
        ^ std::process::id();
    for attempt in 0u32..1000 {
        let path = home.join(format!(".taking-{:08x}", seed.wrapping_add(attempt)));
        match fs::DirBuilder::new().mode(0o700).create(&path) {
            Ok(()) => return Ok(path),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(error) => return Err(format!("{}: {error}", display(&path))),
        }
    }
    Err(format!(
        "{}: no staging directory name is free",
        display(home)
    ))
}

/// Takes a snapshot of the build the request names into its home and makes it current, as the module docstring says.
pub fn take(request: &TakeRequest) -> Result<Snapshot, String> {
    let tables = request.tables.as_path();
    let mut sources: Vec<(String, PathBuf)> = vec![
        (FONT_NAME.to_owned(), tables.join(FONT_NAME)),
        (KERN_SOURCE.to_owned(), tables.join(KERN_SOURCE)),
    ];
    for config in &request.configs {
        for name in [
            format!("settlement-{config}.tsv"),
            format!("joins-{config}.tsv"),
        ] {
            sources.push((name.clone(), tables.join(name)));
        }
    }
    let mut missing: Vec<&str> = sources
        .iter()
        .filter(|(_, path)| !path.is_file())
        .map(|(name, _)| name.as_str())
        .collect();
    missing.sort_unstable();
    if !missing.is_empty() {
        return Err(format!(
            "{} has no {}; {REBUILD} first",
            display(tables),
            missing.join(", ")
        ));
    }
    let spec_text = crate::read_input(&request.spec)?;
    let spec = ams_kernel::parse::parse_spec(&spec_text)
        .map_err(|error| format!("{}: {error}", request.spec))?;
    drop(spec_text);
    let spelling = Spelling::of(&spec);
    drop(spec);
    let home = request.home.as_path();
    fs::create_dir_all(home).map_err(|error| format!("{}: {error}", display(home)))?;
    current_name(home)?;
    let staging = staging_directory(home)?;
    crate::lifeline::stage(Some(staging.clone()));
    let taken = stage_and_install(request, &spelling, &staging);
    {
        let mut held = crate::lifeline::hold();
        if staging.exists() {
            let _ = fs::remove_dir_all(&staging);
        }
        *held = None;
    }
    taken
}

/// Writes the snapshot into `staging` and installs it (`snapshot.take` inside its `try`).
fn stage_and_install(
    request: &TakeRequest,
    spelling: &Spelling,
    staging: &Path,
) -> Result<Snapshot, String> {
    let tables = request.tables.as_path();
    let mut stamps: Vec<String> = Vec::new();
    let mut windows_digests: Vec<(String, String)> = Vec::new();
    let windows_dir = staging.join(WINDOWS_DIR);
    fs::DirBuilder::new()
        .create(&windows_dir)
        .map_err(|error| format!("{}: {error}", display(&windows_dir)))?;
    for config in &request.configs {
        let (stamp, inputs, certificates) = crate::table_diff::build_head_rules(
            config,
            &tables.join(windows::head_name(config)).to_string_lossy(),
            &tables
                .join(windows::head_file_name(config))
                .to_string_lossy(),
        )
        .map_err(|error| {
            format!(
                "{}'s {config} windows head does not read ({error}); {REBUILD}",
                display(tables)
            )
        })?;
        if !stamps.contains(&stamp) {
            stamps.push(stamp.clone());
        }
        let settlement = tables.join(format!("settlement-{config}.tsv"));
        let held = rule_inputs(&settlement)?;
        if held != inputs {
            return Err(format!(
                "{}'s {config} settlement table holds {} rules and its windows head {}, not the same rules; {REBUILD}",
                display(tables),
                held.len(),
                inputs.len()
            ));
        }
        let text = certificates_text(spelling, config, &certificates)?;
        drop(certificates);
        write_file(
            &staging.join(certificates_name(config)),
            &gzip::pack_best(text.as_bytes()),
        )?;
        gzip_copy(&settlement, &staging.join(settlement_name(config)))?;
        gzip_copy(
            &tables.join(format!("joins-{config}.tsv")),
            &staging.join(joins_name(config)),
        )?;
        let digest = take_windows(tables, &windows_dir, config, &stamp)?;
        windows_digests.push((config.clone(), digest));
    }
    if stamps.len() != 1 {
        return Err(format!(
            "{}'s windows heads carry {} tables' stamps, so they are not one build's",
            display(tables),
            stamps.len()
        ));
    }
    let font = fs::read(tables.join(FONT_NAME))
        .map_err(|error| format!("{}: {error}", display(&tables.join(FONT_NAME))))?;
    write_file(&staging.join(FONT_NAME), &font)?;
    drop(font);
    gzip_copy(&tables.join(KERN_SOURCE), &staging.join(KERN_NAME))?;
    let mut names: Vec<String> = Vec::new();
    for entry in fs::read_dir(staging).map_err(|error| format!("{}: {error}", display(staging)))? {
        let entry = entry.map_err(|error| format!("{}: {error}", display(staging)))?;
        let kind = entry
            .file_type()
            .map_err(|error| format!("{}: {error}", display(&entry.path())))?;
        if kind.is_file() {
            names.push(entry.file_name().to_string_lossy().into_owned());
        }
    }
    names.sort();
    let mut files = Vec::new();
    for name in names {
        let (sha, length) = content(&staging.join(&name))?;
        files.push((
            name,
            Json::Map(vec![
                ("sha256".into(), Json::Str(sha)),
                (
                    "bytes".into(),
                    Json::Int(i64::try_from(length).expect("a length fits")),
                ),
            ]),
        ));
    }
    let mut document = Json::Map(vec![
        ("format".into(), Json::str(SNAPSHOT_FORMAT)),
        ("digest".into(), Json::Null),
        ("taken_at".into(), Json::Str(utc_now())),
        ("python".into(), Json::str(&request.python)),
        ("tables_stamp".into(), Json::str(&stamps[0])),
        ("configs".into(), Json::strs(&request.configs)),
        ("source".into(), Json::str(&request.source)),
        ("files".into(), Json::Map(files)),
        (
            "windows".into(),
            Json::Map(
                windows_digests
                    .into_iter()
                    .map(|(config, digest)| {
                        (
                            config,
                            Json::Map(vec![("table_digest".into(), Json::Str(digest))]),
                        )
                    })
                    .collect(),
            ),
        ),
    ]);
    let parsed: Value =
        serde_json::from_str(&document.compact()).expect("a written record reads back");
    let Value::Object(parsed) = parsed else {
        unreachable!("a record is an object")
    };
    let digest = digest(&parsed)?;
    if let Json::Map(items) = &mut document {
        items[1].1 = Json::Str(digest);
    }
    let mut text = String::new();
    document.indented(&mut text, 0);
    text.push('\n');
    write_file(&staging.join(RECORD_NAME), text.as_bytes())?;
    install(staging, &request.home)
}

// ---------------------------------------------------------------- the command lines

/// What `snapshot-take` was asked for: the request (`-` for standard input) and the lifeline to watch, if any.
#[derive(Debug, PartialEq, Eq)]
pub struct TakePlan<'a> {
    pub request: &'a str,
    pub lifeline: Option<&'a str>,
}

/// Reads `snapshot-take`'s arguments, returning `None` on a usage error: one positional and at most one `--lifeline=` naming a path.
pub fn plan_take(rest: &[String]) -> Option<TakePlan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut lifeline: Option<&str> = None;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--lifeline=") {
            if path.is_empty() || lifeline.replace(path).is_some() {
                return None;
            }
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [request] = positionals[..] else {
        return None;
    };
    Some(TakePlan { request, lifeline })
}

/// Takes the snapshot the request asks for and writes the answer, watching the lifeline first when the plan names one.
pub fn run_take(plan: &TakePlan<'_>) -> Result<(), String> {
    if let Some(path) = plan.lifeline {
        crate::lifeline::watch(
            path,
            "ams-sweep: snapshot-take: the lifeline closed, so the caller is gone; stopping with the home as it was\n",
        )?;
    }
    let text = crate::read_input(plan.request)?;
    let request =
        parse_take_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    let taken = take(&request)?;
    let answer = format!(
        "{{\"format\":{},\"directory\":{},\"record\":{}}}\n",
        ams_kernel::emit::json_string(TAKE_ANSWER_FORMAT),
        ams_kernel::emit::json_string(&display(&taken.directory)),
        serde_json::to_string(&Value::Object(taken.record)).expect("a record writes")
    );
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(answer.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))
}

/// Installs the snapshot in `directory` into `home` ([`install`]) and writes its directory and record as a take's answer is written, with [`INSTALL_ANSWER_FORMAT`].
pub fn run_install(directory: &str, home: &str) -> Result<(), String> {
    let installed = install(Path::new(directory), Path::new(home))?;
    crate::write_out(&format!(
        "{{\"format\":{},\"directory\":{},\"record\":{}}}\n",
        ams_kernel::emit::json_string(INSTALL_ANSWER_FORMAT),
        ams_kernel::emit::json_string(&display(&installed.directory)),
        serde_json::to_string(&Value::Object(installed.record)).expect("a record writes")
    ))
}

/// Checks the snapshot in `directory` and writes its record.
pub fn run_load(directory: &str) -> Result<(), String> {
    let loaded = load(Path::new(directory))?;
    crate::write_out(&format!(
        "{{\"format\":{},\"record\":{}}}\n",
        ams_kernel::emit::json_string(LOAD_ANSWER_FORMAT),
        serde_json::to_string(&Value::Object(loaded.record)).expect("a record writes")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/snapshot-unit")
            .join(name);
        let _ = fs::remove_dir_all(&directory);
        fs::create_dir_all(&directory).expect("a scratch directory");
        directory
    }

    fn record(text: &str) -> Map<String, Value> {
        let Value::Object(record) = serde_json::from_str(text).expect("JSON") else {
            panic!("an object")
        };
        record
    }

    /// The digest is `snapshot._digest`'s over the record's format, stamp, configurations, files' content digests and windows digests, whatever else it holds and in whatever order its maps list them: Python's digest of this record.
    #[test]
    fn the_digest_is_pythons() {
        let held = record(
            r#"{"format":"ams-review-snapshot/6","digest":null,"taken_at":"2026-12-13T05:00:00Z","python":"3.15.2","tables_stamp":"fp-é","configs":["ss03","default"],"source":"build","files":{"z.gz":{"sha256":"b","bytes":2},"Senior-Regular.otf":{"sha256":"a","bytes":1}},"windows":{"ss03":{"table_digest":"t3"},"default":{"table_digest":"td"}}}"#,
        );
        let expected = "0a7345d7e0474ce9f55bdb63ec6eac45b8260c4bb714331b31a7ef26104395ff";
        assert_eq!(digest(&held).expect("a digest"), expected);
        let mut moved = held.clone();
        moved.insert("taken_at".into(), Value::from("2027-01-01T00:00:00Z"));
        moved.insert("python".into(), Value::from("3.16.0"));
        moved.insert("source".into(), Value::from("elsewhere"));
        assert_eq!(digest(&moved).expect("a digest"), expected);
        let mut other = held;
        other.insert("configs".into(), serde_json::json!(["default", "ss03"]));
        assert_ne!(digest(&other).expect("a digest"), expected);
    }

    /// `current` names a snapshot directory when its file holds a twelve-hex-digit name, whitespace around it allowed, of a directory with a record, and none when there is no file; a file that names anything else or is not UTF-8 is refused, naming the file and its mend. `point` writes it through its staging file; `prune` deletes only snapshot directories not kept.
    #[test]
    fn current_point_and_prune_keep_the_homes_shape() {
        let home = scratch("current");
        assert_eq!(current(&home), Ok(None));
        for name in ["0123456789ab", "aaaaaaaaaaaa", "bbbbbbbbbbbb"] {
            fs::create_dir(home.join(name)).expect("a directory");
            fs::write(home.join(name).join(RECORD_NAME), "{}").expect("a record");
        }
        fs::create_dir(home.join("not-a-snapshot")).expect("a directory");
        fs::create_dir(home.join(".taking-1")).expect("a directory");
        point(&home, "aaaaaaaaaaaa").expect("a pointer");
        assert_eq!(
            fs::read_to_string(home.join(CURRENT_NAME)).expect("the pointer"),
            "aaaaaaaaaaaa\n"
        );
        assert!(!home.join(".current.partial").exists());
        assert_eq!(current(&home), Ok(Some(home.join("aaaaaaaaaaaa"))));
        fs::write(home.join(CURRENT_NAME), "  bbbbbbbbbbbb \n\n").expect("a pointer");
        assert_eq!(current(&home), Ok(Some(home.join("bbbbbbbbbbbb"))));
        for wrong in [
            &b"BBBBBBBBBBBB"[..],
            b"bbbbbbbbbbb",
            b"cccccccccccc",
            b"",
            b"00b7ac02c56c\xff\n",
        ] {
            fs::write(home.join(CURRENT_NAME), wrong).expect("a pointer");
            let error = current(&home).expect_err("a current that names no snapshot");
            assert!(
                error.contains("current") && error.ends_with("or delete it"),
                "{error}"
            );
        }
        fs::remove_file(home.join(CURRENT_NAME)).expect("the pointer");
        let removed = prune(&home, &["aaaaaaaaaaaa"]).expect("a prune");
        assert_eq!(removed, ["0123456789ab", "bbbbbbbbbbbb"]);
        let mut left: Vec<String> = fs::read_dir(&home)
            .expect("the home")
            .map(|entry| {
                entry
                    .expect("an entry")
                    .file_name()
                    .into_string()
                    .expect("a name")
            })
            .collect();
        left.sort();
        assert_eq!(left, [".taking-1", "aaaaaaaaaaaa", "not-a-snapshot"]);
    }

    /// A settlement table's rules are its lines but comments, the column line and blank lines, each its first field, or the whole line with its newline where it holds no tab, as Python's `split` leaves it; a carriage return is refused.
    #[test]
    fn the_rule_inputs_are_the_first_fields() {
        let directory = scratch("rules");
        let path = directory.join("settlement-default.tsv");
        fs::write(
            &path,
            "# settlement table, config default\ninput\tbacktrack\n\nqsTea\t-\n# a comment\n   \nqsPea.noentry\tx\nlone\n",
        )
        .expect("a table");
        assert_eq!(
            rule_inputs(&path).expect("a table"),
            ["qsTea", "qsPea.noentry", "lone\n"]
        );
        fs::write(&path, "qsTea\t-\r\n").expect("a table");
        assert!(rule_inputs(&path).is_err());
    }

    /// A certificate spells its tokens over the spec (the mini spec's code points, which `snapshot.certificate_text` gives for these tokens), a guard certificate's marker and configuration dropped and the configuration kept, an empty one as none; one that does not spell out is refused naming its rule and tokens as Python's `repr` writes them.
    #[test]
    fn the_certificates_are_written_as_python_writes_them() {
        let text = std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/review-units/spec.json"),
        )
        .expect("the mini spec's dump");
        let spec = ams_kernel::parse::parse_spec(&text).expect("a spec");
        let spelling = Spelling::of(&spec);
        let tokens = |tokens: &[&str]| {
            tokens
                .iter()
                .map(|token| (*token).to_owned())
                .collect::<Vec<String>>()
        };
        let written = certificates_text(
            &spelling,
            "default",
            &[
                tokens(&["qsTea", "space", "qsDay_qsUtter"]),
                tokens(&[GUARD_MARKER, "ss03", "qsMay"]),
                tokens(&[GUARD_MARKER]),
                Vec::new(),
            ],
        )
        .expect("certificates that spell out");
        assert_eq!(
            written,
            "{\"rule\":0,\"text\":[58962,32,58963,59002],\"under\":null}\n{\"rule\":1,\"text\":[58981],\"under\":\"ss03\"}\n{\"rule\":2,\"text\":null,\"under\":null}\n{\"rule\":3,\"text\":null,\"under\":null}\n"
        );
        let error = certificates_text(
            &spelling,
            "ss04",
            &[Vec::new(), tokens(&["qsNowhere", "qsTea"])],
        )
        .expect_err("a token naming no rune");
        assert!(
            error.starts_with(
                "ss04: rule 1's certificate ['qsNowhere', 'qsTea'] does not spell out ("
            ),
            "{error}"
        );
    }

    /// A part goes in as a hard link where it can, and where no link can be made, here because a file holds its name, as a streamed copy of its bytes longer than the copy's buffer.
    #[test]
    fn a_part_is_linked_or_copied_whole() {
        use std::os::unix::fs::MetadataExt as _;
        let directory = scratch("place");
        let source = directory.join("part");
        let bytes: Vec<u8> = (0..(COPY_BYTES * 2 + 17))
            .map(|n| (n % 251) as u8)
            .collect();
        fs::write(&source, &bytes).expect("a part");
        let linked = directory.join("linked");
        place(&source, &linked).expect("a link");
        let inode = |path: &Path| fs::metadata(path).expect("a file").ino();
        assert_eq!(inode(&linked), inode(&source));
        let copied = directory.join("copied");
        fs::write(&copied, b"in the way").expect("a file");
        place(&source, &copied).expect("a copy");
        assert_ne!(inode(&copied), inode(&source));
        assert_eq!(fs::read(&copied).expect("the copy"), bytes);
    }

    /// The time is UTC to the second, as `snapshot.utc_now` writes it.
    #[test]
    fn the_time_is_written_to_the_second() {
        let now = utc_now();
        assert_eq!(now.len(), 20);
        assert!(now.ends_with('Z') && now.as_bytes()[10] == b'T');
    }

    /// A record in another format is refused naming the format as Python's `repr` writes it.
    #[test]
    fn another_format_is_named_as_python_names_it() {
        let directory = Path::new("home/abc");
        assert_eq!(
            wrong_format(directory, Some(&Value::from("ams-review-snapshot/5"))),
            "home/abc is a 'ams-review-snapshot/5' snapshot, and this reader reads only ams-review-snapshot/6; take a new one with `uv run python -m engine.review.snapshot take`"
        );
        assert!(wrong_format(directory, None).starts_with("home/abc is a None snapshot"));
    }

    /// A take request holds exactly its fields, its configurations distinct names.
    #[test]
    fn a_take_request_is_read_strictly() {
        let good = r#"{"format":"ams-snapshot-take-request/1","tables":"t","home":"h","spec":"s.json","configs":["default","ss03"],"source":"engine/out/build","python":"3.15.2"}"#;
        let request = parse_take_request(good).expect("a whole request");
        assert_eq!(request.configs, ["default", "ss03"]);
        assert_eq!(request.home, PathBuf::from("h"));
        for wrong in [
            good.replace("\"ss03\"]", "\"default\"]"),
            good.replace("\"ss03\"]", "\"\"]"),
            good.replace("\"ss03\"]", "\"a/b\"]"),
            good.replace("\"home\":\"h\"", "\"home\":\"\""),
            good.replace("\"spec\":\"s.json\"", "\"spec\":null"),
            good.replace("/1\"", "/2\""),
            good.replace(",\"python\":\"3.15.2\"", ""),
        ] {
            assert!(parse_take_request(&wrong).is_err(), "{wrong}");
        }
    }
}
