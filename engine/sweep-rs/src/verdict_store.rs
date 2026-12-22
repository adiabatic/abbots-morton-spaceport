//! The review app's verdict store as its files hold it, which `engine/review/verdict_store.py`'s docstring describes: `verdicts-autosave.json` beside the checkout's root, an `ams-review-verdicts/1` document, and the orphan documents under `var/verdict-orphans/` beside it. The land ([`crate::land`]), the readiness check ([`crate::review_status`]) and the accept ([`crate::accept_apply`]) read and write them here, under the lock every writer of the store holds ([`crate::store_lock`]); the review server keeps its copy in memory in `verdict_store.VerdictStore` and writes the same file under the same lock, so this module is the specification of what a writer writes, and `engine/test_landing.py` holds the server's writer to it: the land carries stores the server wrote, of every kind of verdict the app saves, and the server reads the stores the land wrote.
//!
//! **The store file.** One JSON object: `format`, [`EXPORT_FORMAT`]; `manifest_generated_at`, the stamp of the corpus it is on; `exported_at`, when it was written; `verdicts`, one record a unit; and `cleared`, the tombstones, when there are any. A record is `{unit, verdict, note, at}`, and a tombstone `{unit, at}`. [`store_bytes`] writes it as `verdict_store.store_bytes` does: the head as `json.dumps` writes it with `ensure_ascii=False`, then each record on a line of its own in unit order, then the tombstones of units that hold no record, in unit order, on the closing line, and a newline. [`write_store`] writes it whole through `<name>.tmp`, flushed to disk with `fsync` and renamed over the store, so a reader, a failure or a kill meets the old file or the new one and never part of one; Python's writers rename without the `fsync`.
//!
//! **Reading it.** [`parse_store`] reads a store as `verdict_store.read_store_document` does and then `latest_by_unit` and `parse_cleared`: a record is kept when [`well_formed`] holds of it, which is `verdict_store.well_formed` and agrees with every sample of `engine/review/fixtures/verdict-record-samples.json`, a unit that holds several records keeps the one with the greatest `at`, the first among equals, and a unit cleared twice keeps its last tombstone. A record `well_formed` refuses refuses the store with `verdict_store.MalformedStore`'s message ([`Refusal::Malformed`]). What Python reads as no store at all, and so leaves to the next save to write over, the crate refuses with a message of its own ([`Refusal::Unread`]), and so it does some stores the review server reads and serves verdicts from: text that is not a JSON object, a `format` that is not [`EXPORT_FORMAT`], a `manifest_generated_at` that is not a string, `verdicts` that is not a list; and beyond what Python checks, a mapping that holds a key twice, a `cleared` that is not a list of objects holding exactly a string `unit` and a string `at` (Python passes over such an entry and drops it when it writes), and what [`crate::pyform::parse`] refuses. No writer writes any of these, so a store the crate refuses was written by hand or damaged, and nothing here ever writes over it. Every reader that refuses one says what the review server makes of it and what mends it in the same words ([`Refused`]).
//!
//! **Carrying it.** [`carry`] is `verdict_store.carry`: a record on one of the corpus's human units stays, a skip among them is dropped and leaves a tombstone at its `at`, or at the time of the carry when its `at` is empty, a record off them goes to the orphans with `reason: orphan`, a skip off them is dropped, and a tombstone stays on those units alone. A dropped skip that has a note goes to the orphans too, with `reason: skip`, since the note is kept nowhere else.
//!
//! **The orphan documents** are `var/verdict-orphans/<stamp>.json` beside the store ([`orphans_dir_for`], [`orphan_path`]), one per stamp the verdicts were made on, each an `ams-review-verdicts/1` document whose records are `{unit, verdict, note, at, reason, recorded_at}`, a clear having a null verdict, with `shown` before `recorded_at` in a record of a unit the land found in the corpus the verdict was made on ([`shown_units`]), which is deleted after the land: `{notation, row_key, codepoints, configs, summary}` as that corpus's fragment has them. A record without it, as every record the review server adds has none unless the document already holds one of the same unit, whose `shown` it takes, stays as it was written. [`OrphanDoc::append`] adds records as `verdict_store.append_orphans` does, passing over one the document holds already, and writes the document with `json.dumps(document, ensure_ascii=False, indent=1)` and a newline through `<name>.tmp`, `exported_at` and each new record's `recorded_at` being the time of the append. The crate rewrites a document only when it reads it whole first ([`read_orphans`]): every record an object holding exactly those six keys in that order, or seven with `shown`, a string unit, note, at, reason and recorded_at and a string or null verdict, which is what every writer writes; Python keeps whatever objects a document holds and starts a document afresh over one that does not read. A stamp that holds a character outside ASCII, which no corpus stamp does, names no document here, since Python's `str.isalnum` and Rust's notion of a letter part ways there. [`summarize_orphans`] counts the records by reason for the readiness check ([`crate::review_status`]), passing over a document or a record that does not read, since it only reports.

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::fs;
use std::path::{Path, PathBuf};

use crate::pyform::{self, Dups, Json};

/// The store's and the orphan documents' format, `verdict_store.EXPORT_FORMAT`.
pub const EXPORT_FORMAT: &str = "ams-review-verdicts/1";

/// The reasons the readiness check counts orphan records by; a dropped skip's note has `skip` ([`carry`]).
pub const ORPHAN_REASONS: [&str; 2] = ["orphan", "conflict"];

/// How many `[recorded_at, count]` pairs [`summarize_orphans`] keeps a reason.
pub const ORPHAN_RECENT_CAP: usize = 200;

/// The keys of an orphan record, in the order every writer writes them, but for `shown`, which stands before the last where a record has it.
const ORPHAN_KEYS: [&str; 6] = ["unit", "verdict", "note", "at", "reason", "recorded_at"];

/// The keys of an orphan record's `shown`, in order: each a string or null, but `configs`, a list of strings.
const SHOWN_KEYS: [&str; 5] = ["notation", "row_key", "codepoints", "configs", "summary"];

/// One verdict record as the store keeps it, `verdict_store._normalize`'s: its note `""` when the record's is missing or false-valued.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record {
    pub unit: String,
    pub verdict: String,
    pub note: String,
    pub at: String,
}

impl Record {
    fn json(&self) -> Json {
        Json::Map(vec![
            ("unit".into(), Json::str(&self.unit)),
            ("verdict".into(), Json::str(&self.verdict)),
            ("note".into(), Json::str(&self.note)),
            ("at".into(), Json::str(&self.at)),
        ])
    }
}

/// A store that reads: its stamp, each unit's latest record, and its tombstones by unit.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Store {
    pub stamp: String,
    pub records: BTreeMap<String, Record>,
    pub cleared: BTreeMap<String, String>,
}

/// Why a store does not read, as the module docstring says.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Refusal {
    /// A record `well_formed` refuses, with `verdict_store.MalformedStore`'s message.
    Malformed(String),
    /// A file Python reads as no store, or one beyond what Python checks, which the review server may read and serve verdicts from ([`Refused`]), with the crate's message.
    Unread(String),
}

/// Why a store could not be read: a refusal of its content, or a file that cannot be read at all.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ReadError {
    Refused(Refusal),
    Io(String),
}

/// `verdict_store.well_formed`: an object with a string `unit`, `verdict` and `at`, and a `note`, if any, that is a string or false-valued.
pub fn well_formed(record: &Json) -> bool {
    matches!(record, Json::Map(_))
        && ["unit", "verdict", "at"]
            .iter()
            .all(|key| matches!(record.get(key), Some(Json::Str(_))))
        && match record.get("note") {
            None => true,
            Some(Json::Str(_)) => true,
            Some(note) => note.falsy(),
        }
}

/// `verdict_store.note_of`: the record's note, or `""` when it is missing or false-valued.
fn note_of(record: &Json) -> String {
    match record.get("note") {
        Some(Json::Str(note)) => note.clone(),
        _ => String::new(),
    }
}

/// `verdict_store.malformed_record`: the clause that refuses the document called `name` when its `verdicts` hold a record [`well_formed`] refuses, naming the first by its unit, or by its index when it names no unit.
pub fn malformed_record(verdicts: &[Json], name: &str) -> Option<String> {
    let (index, record) = verdicts
        .iter()
        .enumerate()
        .find(|(_, record)| !well_formed(record))?;
    let place = match record.get("unit") {
        Some(Json::Str(unit)) => format!("on {unit}"),
        _ => format!("at index {index} of its `verdicts` list"),
    };
    Some(format!(
        "{name} holds a verdict record {place} that is not an object with a string `unit`, `verdict` and `at` and a `note`, if any, that is a string or false-valued"
    ))
}

/// The head checks `verdict_store.parse_autosave_payload` makes, returning the stamp and the records, or why the document is not one.
fn document_head(document: &Json) -> Result<(&str, &[Json]), &'static str> {
    if !matches!(document, Json::Map(_)) {
        return Err("it is not a JSON object");
    }
    if document.get("format").and_then(Json::as_str) != Some(EXPORT_FORMAT) {
        return Err("its `format` is not ams-review-verdicts/1");
    }
    let Some(stamp) = document.get("manifest_generated_at").and_then(Json::as_str) else {
        return Err("its `manifest_generated_at` is not a string");
    };
    let Some(verdicts) = document.get("verdicts").and_then(Json::as_list) else {
        return Err("its `verdicts` is not a list");
    };
    Ok((stamp, verdicts))
}

fn unread(name: &str, why: impl std::fmt::Display) -> Refusal {
    Refusal::Unread(format!(
        "{name} does not read as an {EXPORT_FORMAT} store: {why}"
    ))
}

impl Refusal {
    /// The refusal's message.
    pub fn message(&self) -> &str {
        match self {
            Refusal::Malformed(message) | Refusal::Unread(message) => message,
        }
    }
}

/// What the review server makes of a store this crate refuses, as far as this crate's read can tell, which every reader that refuses a store names with what mends it: the readiness check's store row ([`crate::review_status`]), the accept ([`crate::accept_apply`]) and the land ([`crate::land`]). None advises moving aside or replacing a file that holds verdicts without saying it holds them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Refused {
    /// A verdict store holding a record the server refuses, with the server's message naming it: the server serves no verdict from it and refuses every save. A store the crate refuses for a key held twice is this when, read as the server reads it (the last of the key wins), it holds such a record.
    ByTheServer(String),
    /// A document whose head is not a verdict store's (not an object, another `format`, a `manifest_generated_at` that is not a string, `verdicts` that is not a list), which the server takes for no store and its next save writes over.
    NoStore,
    /// A verdict store the server reads and may serve verdicts from, out of the writers' shape (a key held twice, a `cleared` entry out of shape), which a save that changes a verdict rewrites in the writers' shape.
    OutOfShape,
    /// Text this crate's parser refuses whichever way it reads a key held twice: a syntax error, which the server also takes for no store, or a `NaN`, an `Infinity`, a lone surrogate escape, an integer past `i64` or text that is not UTF-8, some of which the server reads; this crate cannot tell which.
    Unknown,
}

impl Refused {
    /// The kind of the store `raw`, called `name`, that `refusal` refuses, by how far a read of it gets: the strict parse, else one in which the last of a key held twice wins, as Python's `json.loads` reads it, then the head checks, then the records.
    pub fn of(refusal: &Refusal, raw: &[u8], name: &str) -> Self {
        if let Refusal::Malformed(message) = refusal {
            return Refused::ByTheServer(message.clone());
        }
        let Ok(document) =
            pyform::parse(raw, Dups::Refuse).or_else(|_| pyform::parse(raw, Dups::LastWins))
        else {
            return Refused::Unknown;
        };
        match document_head(&document) {
            Err(_) => Refused::NoStore,
            Ok((_, verdicts)) => {
                malformed_record(verdicts, name).map_or(Refused::OutOfShape, Refused::ByTheServer)
            }
        }
    }

    /// What the review server makes of the store, a clause.
    pub fn server(&self) -> &'static str {
        match self {
            Refused::ByTheServer(_) => {
                "the review server serves no verdict from it and refuses every save"
            }
            Refused::NoStore => {
                "the review server takes it for no store and writes over it at its next save"
            }
            Refused::OutOfShape => {
                "the review server reads it as a verdict store and may be serving its verdicts"
            }
            Refused::Unknown => {
                "the review server may read it as a verdict store and serve its verdicts, or take it for no store and write over it at its next save"
            }
        }
    }

    /// What mends the store, a sentence.
    pub fn mend(&self) -> &'static str {
        match self {
            Refused::ByTheServer(_) => {
                "Mend the record it names, which keeps the store's other verdicts, or replace the store with a readable one; a store moved aside keeps its verdicts in the moved file, and the review server starts an empty one."
            }
            Refused::NoStore => {
                "Replace the store with a readable one, or move it aside so the review server starts an empty one."
            }
            Refused::OutOfShape => {
                "Change any verdict in the review app, which rewrites the store in the writers' shape and keeps its verdicts; if that save fails, rewrite the file in that shape by hand, keeping its verdicts."
            }
            Refused::Unknown => {
                "If the review app shows verdicts from it, change any verdict there, which rewrites the store in the writers' shape and keeps them, or rewrite the file in that shape by hand if that save fails; otherwise replace it with a readable store, or move it aside, which keeps any verdicts it holds in the moved file, so the review server starts an empty one."
            }
        }
    }

    /// What follows a writer's refusal of the store in its message, the accept's and the land's: what the review server makes of it (for a store refused for a key held twice that holds a record the server refuses, naming that record) and what mends it, without a closing period.
    pub fn tail(&self, refusal: &Refusal) -> String {
        let server = match (self, refusal) {
            (Refused::ByTheServer(record), Refusal::Unread(_)) => format!(
                "read as the review server reads it, {}, so it serves no verdict from it and refuses every save",
                uncapitalized(record)
            ),
            _ => self.server().to_owned(),
        };
        format!("{server}. {}", self.mend().trim_end_matches('.'))
    }
}

/// `text` with its first letter in upper case.
pub fn capitalized(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map_or_else(String::new, |first| {
        first.to_uppercase().chain(letters).collect()
    })
}

fn uncapitalized(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map_or_else(String::new, |first| {
        first.to_lowercase().chain(letters).collect()
    })
}

/// Reads a store's bytes as the module docstring says, calling the store `name` in a refusal.
pub fn parse_store(raw: &[u8], name: &str) -> Result<Store, Refusal> {
    store_of(
        pyform::parse(raw, Dups::Refuse).map_err(|error| unread(name, error.to_string()))?,
        name,
    )
}

/// Takes the string under `key` out of a well-formed record's entries, leaving an empty one.
fn take_text(entries: &mut [(String, Json)], key: &str) -> String {
    match entries.iter_mut().find(|(name, _)| name == key) {
        Some((_, Json::Str(text))) => std::mem::take(text),
        _ => String::new(),
    }
}

/// The store a parsed document holds, as [`parse_store`] reads it, the document's strings moved into its records as they are read.
fn store_of(mut document: Json, name: &str) -> Result<Store, Refusal> {
    let (stamp, verdicts) = document_head(&document).map_err(|why| unread(name, why))?;
    if let Some(message) = malformed_record(verdicts, name) {
        return Err(Refusal::Malformed(message));
    }
    let stamp = stamp.to_owned();
    let mut cleared: BTreeMap<String, String> = BTreeMap::new();
    match document.get("cleared") {
        None => {}
        Some(Json::List(entries)) => {
            for entry in entries {
                match entry.as_map() {
                    Some([(unit_key, Json::Str(unit)), (at_key, Json::Str(at))])
                        if unit_key == "unit" && at_key == "at" =>
                    {
                        cleared.insert(unit.clone(), at.clone());
                    }
                    _ => {
                        return Err(unread(
                            name,
                            "its `cleared` holds an entry that is not an object of a string `unit` and a string `at`",
                        ));
                    }
                }
            }
        }
        Some(_) => return Err(unread(name, "its `cleared` is not a list")),
    }
    let Json::Map(head) = &mut document else {
        unreachable!("the head reads as a mapping")
    };
    let verdicts = head
        .iter_mut()
        .find(|(key, _)| key == "verdicts")
        .map(|(_, value)| std::mem::replace(value, Json::Null));
    let Some(Json::List(verdicts)) = verdicts else {
        unreachable!("the head reads with a list of verdicts")
    };
    drop(document);
    let mut records: BTreeMap<String, Record> = BTreeMap::new();
    for record in verdicts {
        let note = note_of(&record);
        let Json::Map(mut entries) = record else {
            unreachable!("a well-formed record is a mapping")
        };
        let unit = take_text(&mut entries, "unit");
        let at = take_text(&mut entries, "at");
        if records.get(&unit).is_some_and(|best| at <= best.at) {
            continue;
        }
        let verdict = take_text(&mut entries, "verdict");
        records.insert(
            unit.clone(),
            Record {
                unit,
                verdict,
                note,
                at,
            },
        );
    }
    Ok(Store {
        stamp,
        records,
        cleared,
    })
}

/// Reads the store at `path`, calling it `name` in a refusal: `None` when there is no file. The file's bytes go once they are parsed, before the records are read out of the parse.
pub fn read_store(path: &Path, name: &str) -> Result<Option<Store>, ReadError> {
    match fs::read(path) {
        Ok(raw) => {
            let document = pyform::parse(&raw, Dups::Refuse)
                .map_err(|error| ReadError::Refused(unread(name, error.to_string())))?;
            drop(raw);
            store_of(document, name)
                .map(Some)
                .map_err(ReadError::Refused)
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(ReadError::Io(format!("{}: {error}", path.display()))),
    }
}

/// The store as its file holds it, `verdict_store.store_bytes(store_document(...))`: stamped `stamp`, exported at `exported_at`, its records in unit order, and the tombstones of units that hold no record.
pub fn store_bytes(
    stamp: &str,
    exported_at: &str,
    records: &BTreeMap<String, Record>,
    cleared: &BTreeMap<String, String>,
) -> Vec<u8> {
    let head = Json::Map(vec![
        ("format".into(), Json::str(EXPORT_FORMAT)),
        ("manifest_generated_at".into(), Json::str(stamp)),
        ("exported_at".into(), Json::str(exported_at)),
    ])
    .dumps(false, None);
    let mut text = head[..head.len() - 1].to_owned();
    text.push_str(", \"verdicts\": [\n");
    let lines: Vec<String> = records
        .values()
        .map(|record| record.json().dumps(false, None))
        .collect();
    text.push_str(&lines.join(",\n"));
    text.push_str("\n]");
    let tombstones: Vec<Json> = cleared
        .iter()
        .filter(|(unit, _)| !records.contains_key(*unit))
        .map(|(unit, at)| {
            Json::Map(vec![
                ("unit".into(), Json::str(unit)),
                ("at".into(), Json::str(at)),
            ])
        })
        .collect();
    if !tombstones.is_empty() {
        text.push_str(", \"cleared\": ");
        text.push_str(&Json::List(tombstones).dumps(false, None));
    }
    text.push_str("}\n");
    text.into_bytes()
}

/// Writes the store at `path` whole, as the module docstring says. The caller holds the store's lock.
pub fn write_store(
    path: &Path,
    stamp: &str,
    records: &BTreeMap<String, Record>,
    cleared: &BTreeMap<String, String>,
    now: &str,
) -> Result<(), String> {
    crate::atomic::write(
        path,
        &crate::atomic::staging_path(path, "", ".tmp"),
        &store_bytes(stamp, now, records, cleared),
    )
}

/// One record the orphan document holds or is given: a clear's `verdict` is `None`.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Orphan {
    pub unit: String,
    pub verdict: Option<String>,
    pub note: String,
    pub at: String,
    pub reason: String,
    pub shown: Option<ShownUnit>,
}

/// What a unit's fragment said it showed, as an orphan record keeps it.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct ShownUnit {
    pub notation: Option<String>,
    pub row_key: Option<String>,
    pub codepoints: Option<String>,
    pub configs: Vec<String>,
    pub summary: Option<String>,
}

impl ShownUnit {
    /// Reads the fields of `value`, a fragment or an orphan record's `shown`; `None` when one is missing or of another kind.
    fn read(value: &Json) -> Option<Self> {
        let text = |key: &str| match value.get(key)? {
            Json::Null => Some(None),
            Json::Str(text) => Some(Some(text.clone())),
            _ => None,
        };
        let configs = value.get("configs")?.as_list()?.iter();
        Some(Self {
            notation: text("notation")?,
            row_key: text("row_key")?,
            codepoints: text("codepoints")?,
            configs: configs
                .map(|config| config.as_str().map(str::to_owned))
                .collect::<Option<Vec<String>>>()?,
            summary: text("summary")?,
        })
    }

    fn json(&self) -> Json {
        let text = |value: &Option<String>| Json::opt_str(value.as_deref());
        let configs = self.configs.iter().map(Json::str);
        let values = [
            text(&self.notation),
            text(&self.row_key),
            text(&self.codepoints),
            Json::List(configs.collect()),
            text(&self.summary),
        ];
        let keys = SHOWN_KEYS.iter().map(|key| (*key).to_owned());
        Json::Map(keys.zip(values).collect())
    }
}

/// What the corpus at `corpus` shows for each of `units` it holds, read from its shards one at a time.
pub fn shown_units(
    corpus: &Path,
    units: &BTreeSet<&str>,
) -> Result<BTreeMap<String, ShownUnit>, String> {
    let read = |path: PathBuf| -> Result<Json, String> {
        let failed = |error: String| format!("{}: {error}", path.display());
        let raw = fs::read(&path).map_err(|error| failed(error.to_string()))?;
        pyform::parse(&raw, Dups::LastWins).map_err(failed)
    };
    let manifest = read(corpus.join("manifest.json"))?;
    let mut found = BTreeMap::new();
    let classes = manifest.get("classes").and_then(Json::as_list);
    for class in classes.unwrap_or_default() {
        let shards = class.get("shards").and_then(Json::as_list);
        for shard in shards.unwrap_or_default().iter().filter_map(Json::as_str) {
            let fragments = read(corpus.join(shard))?;
            for fragment in fragments.as_list().unwrap_or_default() {
                let id = fragment.get("id").and_then(Json::as_str);
                if let Some(id) = id.filter(|id| units.contains(id))
                    && let Some(shown) = ShownUnit::read(fragment)
                {
                    found.insert(id.to_owned(), shown);
                }
            }
        }
    }
    Ok(found)
}

impl Orphan {
    fn json(&self, recorded_at: &str) -> Json {
        let mut entries = vec![
            ("unit".into(), Json::str(&self.unit)),
            ("verdict".into(), Json::opt_str(self.verdict.as_deref())),
            ("note".into(), Json::str(&self.note)),
            ("at".into(), Json::str(&self.at)),
            ("reason".into(), Json::str(&self.reason)),
        ];
        if let Some(shown) = &self.shown {
            entries.push(("shown".into(), shown.json()));
        }
        entries.push(("recorded_at".into(), Json::str(recorded_at)));
        Json::Map(entries)
    }

    /// What tells one record from another, `verdict_store._orphan_key`: everything but what the unit showed.
    fn key(&self) -> [Option<&str>; 5] {
        [
            Some(&self.unit),
            self.verdict.as_deref(),
            Some(&self.note),
            Some(&self.at),
            Some(&self.reason),
        ]
    }
}

/// A store carried onto a corpus by unit id ([`carry`]), as `verdict_store.Carried` holds it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Carried {
    pub records: BTreeMap<String, Record>,
    pub cleared: BTreeMap<String, String>,
    pub orphans: Vec<Orphan>,
    pub dropped: Vec<String>,
}

/// Carries `records` and the tombstones `cleared` onto a corpus whose human units are `human`, as the module docstring says; `now` gives the time a skip with an empty `at` leaves its tombstone at.
pub fn carry(
    records: BTreeMap<String, Record>,
    cleared: BTreeMap<String, String>,
    human: &BTreeSet<String>,
    now: &mut dyn FnMut() -> String,
) -> Carried {
    let mut kept: BTreeMap<String, Record> = BTreeMap::new();
    let mut tombstones: BTreeMap<String, String> = cleared
        .into_iter()
        .filter(|(unit, _)| human.contains(unit))
        .collect();
    let mut orphans = Vec::new();
    let mut dropped = Vec::new();
    for (unit, record) in records {
        let skip = record.verdict == "skip";
        let on = human.contains(&unit);
        if (skip && !record.note.is_empty()) || !(skip || on) {
            orphans.push(Orphan {
                unit: record.unit.clone(),
                verdict: Some(record.verdict.clone()),
                note: record.note.clone(),
                at: record.at.clone(),
                reason: if skip { "skip" } else { "orphan" }.to_owned(),
                shown: None,
            });
        }
        if on && !skip {
            tombstones.remove(&unit);
            kept.insert(unit, record);
        } else if on {
            let at = if record.at.is_empty() {
                now()
            } else {
                record.at
            };
            tombstones.insert(unit.clone(), at);
            dropped.push(unit);
        } else if skip {
            dropped.push(unit);
        }
    }
    Carried {
        records: kept,
        cleared: tombstones,
        orphans,
        dropped,
    }
}

/// The orphan documents' directory for the store at `store`, `var/verdict-orphans/` beside it, `verdict_store.orphans_dir_for`.
pub fn orphans_dir_for(store: &Path) -> PathBuf {
    store
        .parent()
        .unwrap_or_else(|| Path::new(""))
        .join("var")
        .join("verdict-orphans")
}

/// `verdict_store._safe_stamp`: every character but an ASCII letter or digit, `.` and `-` made `.`; a stamp holding a character outside ASCII is refused (the module docstring says why).
pub fn safe_stamp(stamp: &str) -> Result<String, String> {
    if !stamp.is_ascii() {
        return Err(format!(
            "the corpus stamp {stamp:?} holds a character outside ASCII, which names no orphan document"
        ));
    }
    Ok(stamp
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || ch == '.' || ch == '-' {
                ch
            } else {
                '.'
            }
        })
        .collect())
}

/// The orphan document for `stamp` under `orphans_dir`, `verdict_store.orphan_path`.
pub fn orphan_path(orphans_dir: &Path, stamp: &str) -> Result<PathBuf, String> {
    Ok(orphans_dir.join(format!("{}.json", safe_stamp(stamp)?)))
}

/// An orphan document read whole before it is added to: where it is, the stamp it is for, and the records it holds with each one's `recorded_at`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OrphanDoc {
    pub path: PathBuf,
    pub stamp: String,
    pub records: Vec<(Orphan, String)>,
}

/// Reads the orphan document for `stamp` under `orphans_dir` as the module docstring says: none there reads as an empty one, and one that does not read whole is refused.
pub fn read_orphans(orphans_dir: &Path, stamp: &str) -> Result<OrphanDoc, String> {
    let path = orphan_path(orphans_dir, stamp)?;
    let raw = match fs::read(&path) {
        Ok(raw) => Some(raw),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
        Err(error) => return Err(format!("{}: {error}", path.display())),
    };
    let mut records = Vec::new();
    if let Some(raw) = raw {
        let refuse = |why: String| {
            format!(
                "the orphan document {} does not read as its writers write one: {why}; move it aside so the next write starts it afresh",
                path.display()
            )
        };
        let document = pyform::parse(&raw, Dups::Refuse).map_err(&refuse)?;
        let (_, verdicts) = document_head(&document).map_err(|why| refuse(why.to_owned()))?;
        for (index, record) in verdicts.iter().enumerate() {
            let mut entries = record.as_map().unwrap_or_default().to_vec();
            let held = entries
                .iter()
                .position(|(key, _)| key == "shown")
                .filter(|at| *at == ORPHAN_KEYS.len() - 1)
                .map(|at| entries.remove(at).1);
            let shown = held.as_ref().map(|held| {
                let keys = held.as_map().unwrap_or_default().iter();
                let whole = keys.map(|(key, _)| key.as_str()).eq(SHOWN_KEYS);
                ShownUnit::read(held).filter(|_| whole)
            });
            let shaped = Some(entries).filter(|entries| {
                shown.as_ref().is_none_or(Option::is_some)
                    && entries.len() == ORPHAN_KEYS.len()
                    && entries.iter().zip(ORPHAN_KEYS).all(|((key, value), name)| {
                        key == name
                            && (matches!(value, Json::Str(_))
                                || (name == "verdict" && matches!(value, Json::Null)))
                    })
            });
            let Some(entries) = shaped else {
                return Err(refuse(format!(
                    "the record at index {index} of its `verdicts` list is not an object of a string `unit`, a string or null `verdict`, and a string `note`, `at`, `reason` and `recorded_at`, in that order, with what the unit showed as `shown` before the last or not at all"
                )));
            };
            let text = |at: usize| entries[at].1.as_str().unwrap_or_default().to_owned();
            records.push((
                Orphan {
                    unit: text(0),
                    verdict: entries[1].1.as_str().map(str::to_owned),
                    note: text(2),
                    at: text(3),
                    reason: text(4),
                    shown: shown.flatten(),
                },
                text(5),
            ));
        }
    }
    Ok(OrphanDoc {
        path,
        stamp: stamp.to_owned(),
        records,
    })
}

impl OrphanDoc {
    /// Adds `entries` the document does not hold yet, recorded at `now`, one that does not say what its unit showed taking that from a record of the unit that does, and returns the document's new bytes, or `None` when every entry was there already, as `verdict_store.append_orphans` decides.
    pub fn append(&mut self, entries: &[Orphan], now: &str) -> Option<Vec<u8>> {
        let mut shown: BTreeMap<&str, &ShownUnit> = BTreeMap::new();
        for (held, _) in &self.records {
            if let Some(what) = &held.shown {
                shown.entry(&held.unit).or_insert(what);
            }
        }
        let mut seen: HashSet<_> = self.records.iter().map(|(held, _)| held.key()).collect();
        let mut added = Vec::new();
        for entry in entries {
            if seen.insert(entry.key()) {
                let mut entry = entry.clone();
                if entry.shown.is_none() {
                    entry.shown = shown.get(entry.unit.as_str()).map(|what| (*what).clone());
                }
                added.push((entry, now.to_owned()));
            }
        }
        if added.is_empty() {
            return None;
        }
        self.records.extend(added);
        let head = Json::Map(vec![
            ("format".into(), Json::str(EXPORT_FORMAT)),
            ("manifest_generated_at".into(), Json::str(&self.stamp)),
            ("exported_at".into(), Json::str(now)),
            ("verdicts".into(), Json::List(Vec::new())),
        ])
        .dumps(false, Some(1));
        let mut text = head[..head.len() - "[]\n}".len()].to_owned();
        text.push_str("[\n");
        for (at, (orphan, recorded_at)) in self.records.iter().enumerate() {
            if at > 0 {
                text.push_str(",\n");
            }
            text.push_str("  ");
            text.push_str(&orphan.json(recorded_at).dumps_at(false, Some(1), 2));
        }
        text.push_str("\n ]\n}\n");
        Some(text.into_bytes())
    }

    /// Writes `bytes`, which [`OrphanDoc::append`] gave, through `<name>.tmp`, making the directory first.
    pub fn write(&self, bytes: &[u8]) -> Result<(), String> {
        crate::atomic::write(
            &self.path,
            &crate::atomic::staging_path(&self.path, "", ".tmp"),
            bytes,
        )
    }
}

/// What the orphan documents hold with one reason: how many records, the newest `recorded_at` among them, the document holding the first record with it, and the `[recorded_at, count]` pairs, newest first.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Kept {
    pub count: usize,
    pub newest_at: Option<String>,
    pub file: Option<PathBuf>,
    pub recent: Vec<(String, usize)>,
}

/// Counts the orphan documents' records under `orphans_dir` by reason, in [`ORPHAN_REASONS`]'s order, as the module docstring says: the documents named `*.json`, hidden ones among them as `pathlib`'s glob finds them, in name order.
pub fn summarize_orphans(orphans_dir: &Path) -> Vec<(&'static str, Kept)> {
    let mut kept: Vec<(&'static str, Kept, BTreeMap<String, usize>)> = ORPHAN_REASONS
        .iter()
        .map(|reason| (*reason, Kept::default(), BTreeMap::new()))
        .collect();
    let mut paths: Vec<PathBuf> = fs::read_dir(orphans_dir)
        .map(|entries| {
            entries
                .filter_map(Result::ok)
                .map(|entry| entry.path())
                .filter(|path| {
                    path.file_name()
                        .and_then(|name| name.to_str())
                        .is_some_and(|name| name.ends_with(".json"))
                })
                .collect()
        })
        .unwrap_or_default();
    paths.sort();
    for path in paths {
        let Ok(raw) = fs::read(&path) else { continue };
        let Ok(document) = pyform::parse(&raw, Dups::LastWins) else {
            continue;
        };
        let Ok((_, verdicts)) = document_head(&document) else {
            continue;
        };
        for record in verdicts {
            let Some(Json::Str(reason)) = record.get("reason") else {
                continue;
            };
            let Some((_, entry, recent)) = kept.iter_mut().find(|(name, _, _)| name == reason)
            else {
                continue;
            };
            entry.count += 1;
            let Some(Json::Str(at)) = record.get("recorded_at") else {
                continue;
            };
            *recent.entry(at.clone()).or_default() += 1;
            if entry.newest_at.as_ref().is_none_or(|newest| at > newest) {
                entry.newest_at = Some(at.clone());
                entry.file = Some(path.clone());
            }
        }
    }
    kept.into_iter()
        .map(|(reason, mut entry, recent)| {
            entry.recent = recent.into_iter().rev().take(ORPHAN_RECENT_CAP).collect();
            (reason, entry)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(unit: &str, verdict: &str, note: &str, at: &str) -> Record {
        Record {
            unit: unit.into(),
            verdict: verdict.into(),
            note: note.into(),
            at: at.into(),
        }
    }

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/verdict-store")
            .join(name);
        let _ = fs::remove_dir_all(&directory);
        fs::create_dir_all(&directory).expect("a scratch directory");
        directory
    }

    /// `well_formed` answers every sample of the fixture the Python and the review app are held to as they answer it.
    #[test]
    fn well_formed_agrees_with_the_shared_samples() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../review/fixtures/verdict-record-samples.json");
        let samples = pyform::parse(&fs::read(path).expect("the samples"), Dups::Refuse)
            .expect("the samples read");
        let samples = samples.as_list().expect("a list");
        assert!(samples.len() > 20);
        for sample in samples {
            let record = sample.get("record").expect("a record");
            let expected = matches!(sample.get("well_formed"), Some(Json::Bool(true)));
            assert_eq!(well_formed(record), expected, "{record:?}");
        }
    }

    /// The latest record by `at` stands for a unit, the first among equals; a false-valued note is read as empty; a unit cleared twice keeps its last tombstone; and the malformed record is named as Python names it.
    #[test]
    fn a_store_reads_as_python_reads_it() {
        let raw = br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "exported_at": "E", "token": "x", "verdicts": [
{"unit": "u-b", "verdict": "approve", "note": "first", "at": "2"},
{"unit": "u-b", "verdict": "reject", "note": "second", "at": "2"},
{"unit": "u-b", "verdict": "neither", "note": "older", "at": "1"},
{"unit": "u-a", "verdict": "skip", "note": false, "at": "", "configs": ["ss03"]}
], "cleared": [{"unit": "u-c", "at": "3"}, {"unit": "u-c", "at": "4"}]}"#;
        let store = parse_store(raw, "the store S").expect("reads");
        assert_eq!(store.stamp, "S");
        assert_eq!(
            store.records.values().cloned().collect::<Vec<_>>(),
            vec![
                record("u-a", "skip", "", ""),
                record("u-b", "approve", "first", "2")
            ]
        );
        assert_eq!(
            store.cleared,
            BTreeMap::from([("u-c".to_owned(), "4".to_owned())])
        );
        let malformed = br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "verdicts": [{"unit": "u-a", "verdict": "approve", "at": "1"}, {"verdict": "approve", "at": "1"}]}"#;
        assert_eq!(
            parse_store(malformed, "the store /x/verdicts-autosave.json"),
            Err(Refusal::Malformed("the store /x/verdicts-autosave.json holds a verdict record at index 1 of its `verdicts` list that is not an object with a string `unit`, `verdict` and `at` and a `note`, if any, that is a string or false-valued".into()))
        );
    }

    /// What Python reads as no store, and what it reads leniently, the crate refuses.
    #[test]
    fn a_store_no_writer_writes_is_refused() {
        for (raw, why) in [
            (&b""[..], "EOF while parsing a value at line 1 column 0"),
            (b"[]", "it is not a JSON object"),
            (br#"{"format": "ams-review-verdicts/2", "manifest_generated_at": "S", "verdicts": []}"#, "its `format` is not ams-review-verdicts/1"),
            (br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": null, "verdicts": []}"#, "its `manifest_generated_at` is not a string"),
            (br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "verdicts": {}}"#, "its `verdicts` is not a list"),
            (br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "verdicts": [], "cleared": {}}"#, "its `cleared` is not a list"),
            (br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "verdicts": [], "cleared": [{"unit": "u-a"}]}"#, "its `cleared` holds an entry that is not an object of a string `unit` and a string `at`"),
            (br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "S", "manifest_generated_at": "T", "verdicts": []}"#, "a mapping holds the key \"manifest_generated_at\" twice at line 1 column 94"),
        ] {
            assert_eq!(
                parse_store(raw, "the store F"),
                Err(Refusal::Unread(format!("the store F does not read as an ams-review-verdicts/1 store: {why}")))
            );
        }
    }

    /// The file's form: the head, a record a line in unit order with notes holding quotes, line ends and letters outside ASCII written as `json.dumps(ensure_ascii=False)` writes them, and the tombstones of units with no record on the closing line; an empty store as the live one reads.
    #[test]
    fn a_store_writes_as_python_writes_it() {
        let records = BTreeMap::from([
            (
                "u-b".to_owned(),
                record(
                    "u-b",
                    "reject",
                    "too \"close\"\n·Tea·Utter",
                    "2026-12-12T03:49:21.657Z",
                ),
            ),
            (
                "u-a".to_owned(),
                record("u-a", "approve", "", "2026-12-12T03:49:12.549Z"),
            ),
        ]);
        let cleared = BTreeMap::from([
            ("u-c".to_owned(), "2026-09-02T00:00:00Z".to_owned()),
            ("u-a".to_owned(), "2026-09-01T00:00:00Z".to_owned()),
        ]);
        assert_eq!(
            String::from_utf8(store_bytes("S", "2026-12-17T11:53:22Z", &records, &cleared))
                .unwrap(),
            "{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"S\", \"exported_at\": \"2026-12-17T11:53:22Z\", \"verdicts\": [\n{\"unit\": \"u-a\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"2026-12-12T03:49:12.549Z\"},\n{\"unit\": \"u-b\", \"verdict\": \"reject\", \"note\": \"too \\\"close\\\"\\n·Tea·Utter\", \"at\": \"2026-12-12T03:49:21.657Z\"}\n], \"cleared\": [{\"unit\": \"u-c\", \"at\": \"2026-09-02T00:00:00Z\"}]}\n"
        );
        assert_eq!(
            String::from_utf8(store_bytes(
                "2026-12-17T11:34:25Z",
                "2026-12-17T11:53:22Z",
                &BTreeMap::new(),
                &BTreeMap::new()
            ))
            .unwrap(),
            "{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"2026-12-17T11:34:25Z\", \"exported_at\": \"2026-12-17T11:53:22Z\", \"verdicts\": [\n\n]}\n"
        );
    }

    /// A carry that keeps, drops and orphans: a verdict on a unit the corpus keeps stays, a skip there leaves a tombstone, one with no `at` at the carry's time, a verdict off it is orphaned, a skip off it dropped, a dropped skip's note kept with the orphans, and a tombstone stays on the corpus's units alone.
    #[test]
    fn a_carry_keeps_drops_and_orphans_as_python_does() {
        let records = BTreeMap::from([
            ("u-1".to_owned(), record("u-1", "reject", "too close", "A1")),
            ("u-2".to_owned(), record("u-2", "approve", "", "A2")),
            ("u-3".to_owned(), record("u-3", "skip", "", "A3")),
            ("u-6".to_owned(), record("u-6", "skip", "", "")),
            ("u-9".to_owned(), record("u-9", "skip", "", "A9")),
            (
                "u-91".to_owned(),
                record("u-91", "skip", "look again with ss03", "A91"),
            ),
        ]);
        let cleared = BTreeMap::from([
            ("u-1".to_owned(), "C1".to_owned()),
            ("u-4".to_owned(), "C4".to_owned()),
            ("u-5".to_owned(), "C5".to_owned()),
        ]);
        let human: BTreeSet<String> = ["u-1", "u-3", "u-4", "u-6"]
            .iter()
            .map(|unit| (*unit).to_owned())
            .collect();
        let carried = carry(records, cleared, &human, &mut || "NOW".to_owned());
        assert_eq!(
            carried.records,
            BTreeMap::from([("u-1".to_owned(), record("u-1", "reject", "too close", "A1"))])
        );
        assert_eq!(
            carried.cleared,
            BTreeMap::from([
                ("u-3".to_owned(), "A3".to_owned()),
                ("u-4".to_owned(), "C4".to_owned()),
                ("u-6".to_owned(), "NOW".to_owned())
            ])
        );
        assert_eq!(carried.dropped, vec!["u-3", "u-6", "u-9", "u-91"]);
        assert_eq!(
            carried.orphans,
            vec![
                Orphan {
                    unit: "u-2".into(),
                    verdict: Some("approve".into()),
                    note: String::new(),
                    at: "A2".into(),
                    reason: "orphan".into(),
                    shown: None,
                },
                Orphan {
                    unit: "u-91".into(),
                    verdict: Some("skip".into()),
                    note: "look again with ss03".into(),
                    at: "A91".into(),
                    reason: "skip".into(),
                    shown: None,
                },
            ]
        );
    }

    /// An append adds only what the document lacks, writes it as Python writes it, and refuses a document no writer writes.
    #[test]
    fn an_orphan_document_appends_as_python_appends() {
        let directory = scratch("orphans");
        let mut doc =
            read_orphans(&directory, "2026-11-26T12:07:46Z").expect("none there reads as empty");
        assert_eq!(doc.path, directory.join("2026-11-26T12.07.46Z.json"));
        let orphan = |unit: &str, verdict: Option<&str>| Orphan {
            unit: unit.into(),
            verdict: verdict.map(str::to_owned),
            note: "cutover proof é".into(),
            at: "2026-11-26T12:17:52Z".into(),
            reason: "orphan".into(),
            shown: None,
        };
        let bytes = doc
            .append(
                &[
                    orphan("u-K", Some("approve")),
                    orphan("u-K", Some("approve")),
                ],
                "2026-11-26T12:25:16Z",
            )
            .expect("added");
        assert_eq!(
            String::from_utf8(bytes.clone()).unwrap(),
            "{\n \"format\": \"ams-review-verdicts/1\",\n \"manifest_generated_at\": \"2026-11-26T12:07:46Z\",\n \"exported_at\": \"2026-11-26T12:25:16Z\",\n \"verdicts\": [\n  {\n   \"unit\": \"u-K\",\n   \"verdict\": \"approve\",\n   \"note\": \"cutover proof é\",\n   \"at\": \"2026-11-26T12:17:52Z\",\n   \"reason\": \"orphan\",\n   \"recorded_at\": \"2026-11-26T12:25:16Z\"\n  }\n ]\n}\n"
        );
        doc.write(&bytes).expect("written");
        let mut again = read_orphans(&directory, "2026-11-26T12:07:46Z").expect("reads");
        assert!(
            again
                .append(&[orphan("u-K", Some("approve"))], "later")
                .is_none()
        );
        assert!(again.append(&[orphan("u-L", None)], "later").is_some());
        fs::write(
            &doc.path,
            bytes
                .iter()
                .map(|byte| if *byte == b'u' { b'U' } else { *byte })
                .collect::<Vec<_>>(),
        )
        .unwrap();
        assert!(
            read_orphans(&directory, "2026-11-26T12:07:46Z")
                .unwrap_err()
                .contains("does not read as its writers write one")
        );
        assert!(orphan_path(&directory, "2026-11-26T12:07:46Zé").is_err());
    }

    /// A document of records written without what their units showed takes one that says it, the older ones staying as they were; the document reads back whole, a later record of the same unit takes what the unit showed from it, and one whose `shown` is another shape is refused.
    #[test]
    fn an_orphan_says_what_its_unit_showed_beside_older_records_that_do_not() {
        let directory = scratch("shown");
        let orphan = |unit: &str, note: &str, shown: Option<ShownUnit>| Orphan {
            unit: unit.into(),
            verdict: Some("reject".into()),
            note: note.into(),
            at: "A".into(),
            reason: "orphan".into(),
            shown,
        };
        let shown = ShownUnit {
            notation: Some("·It·Day".into()),
            row_key: Some("join qsIt + qsDay".into()),
            codepoints: Some("E670:E653".into()),
            configs: vec!["default".into(), "ss03+ss05".into()],
            summary: None,
        };
        let mut doc = read_orphans(&directory, "S").unwrap();
        let old = doc.append(&[orphan("u-old", "x", None)], "1").unwrap();
        doc.write(&old).unwrap();
        let mut doc = read_orphans(&directory, "S").unwrap();
        let new = doc
            .append(&[orphan("u-new", "y", Some(shown.clone()))], "2")
            .unwrap();
        let text = String::from_utf8(new.clone()).unwrap();
        let kept = String::from_utf8(old).unwrap();
        let first = &kept[kept.find("  {").unwrap()..kept.rfind("\n ]").unwrap()];
        assert!(text.contains(first));
        assert!(text.ends_with(
            "   \"reason\": \"orphan\",\n   \"shown\": {\n    \"notation\": \"·It·Day\",\n    \"row_key\": \"join qsIt + qsDay\",\n    \"codepoints\": \"E670:E653\",\n    \"configs\": [\n     \"default\",\n     \"ss03+ss05\"\n    ],\n    \"summary\": null\n   },\n   \"recorded_at\": \"2\"\n  }\n ]\n}\n"
        ));
        doc.write(&new).unwrap();
        let mut doc = read_orphans(&directory, "S").unwrap();
        assert_eq!(doc.records[0].0.shown, None);
        assert_eq!(doc.records[1].0.shown.as_ref(), Some(&shown));
        assert!(doc.append(&[orphan("u-new", "y", None)], "3").is_none());
        doc.append(
            &[orphan("u-new", "z", None), orphan("u-old", "z", None)],
            "3",
        )
        .unwrap();
        assert_eq!(doc.records[2].0.shown.as_ref(), Some(&shown));
        assert_eq!(doc.records[3].0.shown, None);
        fs::write(&doc.path, text.replace("row_key", "row")).unwrap();
        assert!(read_orphans(&directory, "S").is_err());
    }

    /// The counts by reason, the newest record's document and the recent pairs, newest first.
    #[test]
    fn the_orphan_documents_are_summarized_as_python_summarizes_them() {
        let directory = scratch("summary");
        fs::write(directory.join("a.json"), br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "verdicts": [{"unit": "u", "reason": "orphan", "recorded_at": "2"}, {"unit": "v", "reason": "conflict", "recorded_at": "1"}, {"reason": "orphan"}, 5]}"#).unwrap();
        fs::write(directory.join("b.json"), br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "B", "verdicts": [{"reason": "orphan", "recorded_at": "2"}, {"reason": "orphan", "recorded_at": "1"}]}"#).unwrap();
        fs::write(directory.join("c.json"), b"not json").unwrap();
        fs::write(directory.join("d.txt"), br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "D", "verdicts": [{"reason": "orphan", "recorded_at": "9"}]}"#).unwrap();
        let summary = summarize_orphans(&directory);
        assert_eq!(summary[0].0, "orphan");
        assert_eq!(
            summary[0].1,
            Kept {
                count: 4,
                newest_at: Some("2".into()),
                file: Some(directory.join("a.json")),
                recent: vec![("2".into(), 2), ("1".into(), 1)]
            }
        );
        assert_eq!(
            summary[1].1,
            Kept {
                count: 1,
                newest_at: Some("1".into()),
                file: Some(directory.join("a.json")),
                recent: vec![("1".into(), 1)]
            }
        );
        assert_eq!(
            summarize_orphans(&directory.join("missing"))[0].1,
            Kept::default()
        );
    }
}
