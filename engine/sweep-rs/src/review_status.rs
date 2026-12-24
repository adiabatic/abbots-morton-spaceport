//! The review corpus's readiness, `ams-sweep review-status <request>`: whether the table-diff corpus may be adjudicated and accepted, the checklist `make verdict-ready` prints, the review server's `/status` answers, the accept refuses while it fails and a green cycle pass ends with. `engine/review/status.py` writes the request and reads the answer (`status.compute_status`), and answers in this answer's shape when the binary cannot answer; this module is the specification of every row, of the request and of the answer.
//!
//! **What the caller gives.** Two inputs come from the caller, because they are Python's or git's: the table-diff components the sources and the current snapshot give now (`status.table_diff_inputs`, which hashes the pipeline's Python as `engine/pipeline/fingerprint.py` does), and what git says of the tracked pointer (`snapshot.last_pointer_commit`, and the digest the pointer at that commit names, `snapshot.pointer_at`), from which the diff row says what the changes are since. Everything else the crate reads itself: the corpus's manifest, the cycle's summary (`engine/out/cycle_summary.json`, which `engine/tools/artifact_cycle.py` writes and whose `gates` entries' `green`, `skip` and `status` fields its `_emit_cycle_summary` docstring specifies), the tracked pointer, the current snapshot, which it checks in this process ([`crate::snapshot::load`]), the verdict store and its orphan documents ([`crate::verdict_store`]), and who holds the cycle's pass lock ([`crate::store_lock::holder`]). The server's own row is the caller's to add, as `verdict_ready.readiness` adds it.
//!
//! **The request.** One JSON object, [`REQUEST_FORMAT`], with exactly these fields: `repo_root`, `review_dir`, `build_out`, `autosave`, `cycle_summary`, `pointer` and `snapshot_home`, each as Python's `str(Path)` writes it; `human_ids`, the served corpus's human unit ids when the caller holds them, as the review server does, or null for the crate to read them from the manifest ([`human_unit_ids`]); `components`, the table-diff components by name, each a string or null, or null when the caller could not compute them, which fails the freshness row with every component unknown; and `git`, `{commit, digest}`, the last commit that changed the pointer and the digest the pointer at that commit names, each null when there is none or it does not read.
//!
//! **The answer** is one JSON line, [`ANSWER_FORMAT`]: `{"format", "status"}`, `status` an object of these keys in this order: `ready`, whether every row of [`BLOCKING`] is there and none of them fails; `corpus`, the corpus's directory as the request gives it and the manifest's `generated_at`, `repo_head` and `mode`, each null when the manifest does not read or has none; `checks`, the rows below in their order, each an object of `level` (`ok`, `warn` or `fail`), `detail`, `remedy`, a command or an instruction or null, which the `blanks` row leaves out, and the fields a row adds; and `orphans` and `conflicts`, what the verdict store's orphan documents hold with each reason ([`crate::verdict_store::summarize_orphans`]): `count`, `newest_at`, `file`, the document holding the newest record, relative to the repo root when it lies under it, and `recent`, `[recorded_at, count]` pairs newest first, from which the review app counts the saves kept aside since it loaded. Python's `json.loads` reads it with its keys in this order.
//!
//! **The rows.** While a cycle pass holds its pass lock (`var/cycle/pass.lock` under the repo root), a row whose remedy would be `make artifact-cycle` names waiting for that pass, by its pid, instead.
//!
//! - `corpus` ([`corpus_check`]): the manifest reads as a JSON object in the form a corpus build writes, a string `generated_at`, unique `u-` human unit ids and an integer `totals.units`. A corpus whose manifest does not read gets no `freshness` or `diff` row.
//! - `freshness` ([`freshness_check`]): each table-diff component the manifest records (`fingerprint.TABLE_DIFF_COMPONENTS`) against the request's, fresh when they are equal and not null, or both null for `snapshot` (no snapshot), unknown when the manifest records none, and stale otherwise; then the manifest's after font against `Senior-Regular.otf` under `build_out` byte for byte, since the corpus's kern units show that font's kern lookup; then every shard the manifest's classes list on disk, as a finished corpus build leaves them (`shards.missing_shards`). Only a stale `static` (`shards.ASSET_COMPONENTS`) warns, since the cycle refreshes the served copy of the app's files in place; everything else that is not fresh fails. The components compared are [`TABLE_DIFF_COMPONENTS`]: a request whose components name one outside that list or lack one in it, which a fingerprint grown or shrunk on the Python side gives, fails the row, naming them, as does a manifest that records one outside it, so no component either side adds is ever passed over.
//! - `gates` ([`gates_check`]): the cycle summary is for this corpus (its corpus's `generated_at` and `inputs_fingerprint` are the manifest's), the pass neither failed nor was interrupted, and each gate entry is green or skipped with `skip: proved`, which a matching green record that showed this content passing gives. A gate skipped otherwise (`forced`) or not run leaves the row unverified, and any other gate fails it; the status string cannot tell the skip kinds apart, since each starts `skipped (`, so the row reads `skip`.
//! - `snapshot` ([`snapshot_check`]): the tracked pointer reads and names a snapshot in this checkout's format, a snapshot is current under the snapshot home and reads ([`crate::snapshot::load`]), and its digest is the pointer's. A missing, gone or other snapshot names `make review-snapshot-remake`, which remakes it from the commit that last changed the pointer; a pointer that does not read or names another format names a retake; and a `current` that names nothing, pointing it at a snapshot directory or deleting it.
//! - `verdict_store` ([`verdict_store_check`]): the store reads ([`crate::verdict_store::read_store`]) and is stamped for the served corpus, whose land carries it; no store warns, with no remedy. A store the crate refuses fails the row, which says what the review server makes of it, by how far a read of it gets ([`crate::verdict_store::Refused`], whose wording the accept's and the land's refusals share), and never advises moving aside or replacing a file that holds verdicts without saying it holds them: one holding a record the server refuses, which the server serves nothing from, names the record to mend; one whose head is not a verdict store's, which the server takes for no store and writes over at its next save, may be replaced or moved aside; one the server reads as a verdict store but out of the writers' shape (a key held twice, a `cleared` entry out of shape) may be serving its verdicts, and changing any verdict in the app rewrites it in the writers' shape; and text this crate cannot parse at all, which the server may read or may take for no store, gets both remedies, each with its condition.
//! - `blanks` ([`blanks_check`]): how many human units hold no verdict but a skip, `count` null when no store is stamped for the corpus or the human units do not read. It never fails.
//! - `diff` ([`diff_check`]): the corpus's unaccepted changes: every unit (`count`), the human units (`human`), of which `blank` hold no verdict but a skip and `rejected` a reject or neither, the machine-approved units (`machine`), the units of the classes that take no verdict (`none`), and what they are since (`since`, [`baseline_since`]), with how many differences between the fonts no unit shows (`unshown`) and whether the corpus says that the combinations of the stylistic sets were not checked (`unchecked`, a line of its `font_changes.unshown` that opens with [`crate::combined::NOT_CHECKED`]). It never fails; once every human unit holds a verdict and none is rejected, it warns with the accept as its remedy, and while the combinations were not checked it warns with what mends that, which is the accept or the build.
//!
//! **Nothing malformed reads as ready.** On input no writer writes, a blocking row fails: the corpus row on a manifest that is not in the form a corpus build writes, the gates row on a cycle summary that is not in the form `artifact_cycle.cycle_summary_payload` writes ([`summary_shape`]), and the store row on a store [`crate::verdict_store`] does not read. The other rows answer rather than stop: a manifest or cycle summary that is not UTF-8 JSON or holds `NaN` or `Infinity` does not read, a class whose `shards` is not a list of strings reads as a manifest of the wrong shape, a boolean `unit_count` counts no unit, and a pointer that is not UTF-8 or not JSON fails the snapshot row, saying why.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use serde_json::Value as Raw;

use crate::pyform::{self, Dups, Json};
use crate::verdict_store::{self, ReadError, Store};

/// The value of a request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-review-status-request/1";

/// The value of an answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-review-status/1";

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "repo_root",
    "review_dir",
    "build_out",
    "autosave",
    "cycle_summary",
    "pointer",
    "snapshot_home",
    "human_ids",
    "components",
    "git",
];

/// The corpus's inputs fingerprint's components, `fingerprint.TABLE_DIFF_COMPONENTS`, and those of the copied app files, `shards.ASSET_COMPONENTS`. `engine/test_verdict_ready.py` holds both to the Python lists through the binary's answers, and the freshness row fails on a request or a manifest that names a component outside this list.
pub const TABLE_DIFF_COMPONENTS: [&str; 6] = [
    "snapshot",
    "tables",
    "font_inputs",
    "review_code",
    "static",
    "accept_sweep",
];
const ASSET_COMPONENTS: [&str; 1] = ["static"];

/// The checks that block readiness, `status.BLOCKING`.
const BLOCKING: [&str; 5] = ["corpus", "freshness", "gates", "snapshot", "verdict_store"];

const CORPUS_REMEDY: &str = "make artifact-cycle";
const REMAKE_REMEDY: &str = "make review-snapshot-remake";
const RETAKE_REMEDY: &str = "make review-accept ARGS='--apply --retake'";
const ACCEPT_REMEDY: &str = "make review-accept ARGS=--apply";
const COMPONENTS_REMEDY: &str = "when the process asking predates a change to fingerprint.TABLE_DIFF_COMPONENTS, start it again; otherwise hold TABLE_DIFF_COMPONENTS in engine/sweep-rs/src/review_status.rs to fingerprint.TABLE_DIFF_COMPONENTS, then make sweep-build";
const POINTER_FORMAT: &str = "ams-review-snapshot-pointer/1";

/// One parsed request, as the module docstring says.
#[derive(Debug, PartialEq)]
pub struct Request {
    pub repo_root: PathBuf,
    pub review_dir: String,
    pub build_out: PathBuf,
    pub autosave: PathBuf,
    pub cycle_summary: PathBuf,
    pub pointer: PathBuf,
    pub snapshot_home: PathBuf,
    pub human_ids: Option<Vec<String>>,
    pub components: Option<Json>,
    pub git: Git,
}

/// What git says of the tracked pointer: the last commit that changed it and the digest the pointer at that commit names.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Git {
    pub commit: Option<String>,
    pub digest: Option<String>,
}

impl Git {
    /// `snapshot.pointer_commit(digest)`: the commit the snapshot with `digest` stands for, when the last commit to change the pointer names it.
    pub fn pointer_commit(&self, digest: &str) -> Option<&str> {
        self.commit
            .as_deref()
            .filter(|_| self.digest.as_deref() == Some(digest))
    }
}

fn string_field(object: &serde_json::Map<String, Raw>, key: &str) -> Result<String, String> {
    object
        .get(key)
        .and_then(Raw::as_str)
        .filter(|text| !text.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| format!("`{key}` is not a non-empty string"))
}

fn optional_string(value: Option<&Raw>, key: &str) -> Result<Option<String>, String> {
    match value {
        Some(Raw::Null) => Ok(None),
        Some(Raw::String(text)) => Ok(Some(text.clone())),
        _ => Err(format!("`{key}` is not a string or null")),
    }
}

/// Reads a request, refusing any other shape.
pub fn parse_request(text: &str) -> Result<Request, String> {
    let value: Raw =
        serde_json::from_str(text).map_err(|error| format!("the request is not JSON: {error}"))?;
    let Raw::Object(object) = &value else {
        return Err("the request is not a JSON object".to_owned());
    };
    let mut keys: Vec<&str> = object.keys().map(String::as_str).collect();
    keys.sort_unstable();
    let mut expected = REQUEST_FIELDS.to_vec();
    expected.sort_unstable();
    if keys != expected {
        return Err(format!(
            "the request's fields are {keys:?}, not {expected:?}"
        ));
    }
    if object.get("format").and_then(Raw::as_str) != Some(REQUEST_FORMAT) {
        return Err(format!("the request is not an {REQUEST_FORMAT} request"));
    }
    let human_ids = match &object["human_ids"] {
        Raw::Null => None,
        Raw::Array(ids) => Some(
            ids.iter()
                .map(|id| id.as_str().map(str::to_owned))
                .collect::<Option<Vec<String>>>()
                .ok_or("`human_ids` holds an id that is not a string")?,
        ),
        _ => return Err("`human_ids` is not a list or null".to_owned()),
    };
    let components = match &object["components"] {
        Raw::Null => None,
        Raw::Object(entries) => {
            let mut values = Vec::new();
            for (name, value) in entries {
                values.push((
                    name.clone(),
                    Json::opt_str(optional_string(Some(value), "components")?),
                ));
            }
            Some(Json::Map(values))
        }
        _ => return Err("`components` is not a mapping or null".to_owned()),
    };
    let Raw::Object(git) = &object["git"] else {
        return Err("`git` is not a mapping".to_owned());
    };
    if git.len() != 2 {
        return Err("`git` holds other fields than `commit` and `digest`".to_owned());
    }
    Ok(Request {
        repo_root: PathBuf::from(string_field(object, "repo_root")?),
        review_dir: string_field(object, "review_dir")?,
        build_out: PathBuf::from(string_field(object, "build_out")?),
        autosave: PathBuf::from(string_field(object, "autosave")?),
        cycle_summary: PathBuf::from(string_field(object, "cycle_summary")?),
        pointer: PathBuf::from(string_field(object, "pointer")?),
        snapshot_home: PathBuf::from(string_field(object, "snapshot_home")?),
        human_ids,
        components,
        git: Git {
            commit: optional_string(git.get("commit"), "git.commit")?,
            digest: optional_string(git.get("digest"), "git.digest")?,
        },
    })
}

/// A count with commas between its thousands, as Python's `{:,}` writes it.
pub fn thousands(count: i64) -> String {
    let digits = count.unsigned_abs().to_string();
    let mut out = String::new();
    if count < 0 {
        out.push('-');
    }
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

fn count(value: usize) -> i64 {
    i64::try_from(value).expect("a count fits an i64")
}

/// A check row: `level`, `detail`, `remedy` (absent when `remedy` is `None` and `with_remedy` is false), then `extra`.
fn row(level: &str, detail: String, remedy: Option<&str>, extra: Vec<(String, Json)>) -> Json {
    let mut entries = vec![
        ("level".to_owned(), Json::str(level)),
        ("detail".to_owned(), Json::Str(detail)),
        ("remedy".to_owned(), Json::opt_str(remedy)),
    ];
    entries.extend(extra);
    Json::Map(entries)
}

/// The JSON object at `path`, or `None` when it does not read as one.
fn load_json_dict(path: &Path) -> Option<Json> {
    let raw = std::fs::read(path).ok()?;
    pyform::parse(&raw, Dups::LastWins)
        .ok()
        .filter(|value| matches!(value, Json::Map(_)))
}

/// A mapping's value at `key`, `None` for a missing key, as `dict.get` reads it into a comparison.
fn get<'a>(value: Option<&'a Json>, key: &str) -> Option<&'a Json> {
    value.and_then(|value| value.get(key))
}

/// Python's `==` between two values `dict.get` gave, a missing one being `None`.
fn same(left: Option<&Json>, right: Option<&Json>) -> bool {
    left.unwrap_or(&Json::Null)
        .py_eq(right.unwrap_or(&Json::Null))
}

/// Python's truth of a value `dict.get` gave.
fn truthy(value: Option<&Json>) -> bool {
    value.is_some_and(|value| !value.falsy())
}

/// The value as a mapping, or an empty one for anything else, as `x or {}` reads a falsy value.
fn mapping(value: Option<&Json>) -> &[(String, Json)] {
    value.and_then(Json::as_map).unwrap_or_default()
}

/// The human unit ids of a manifest: a list of unique strings each beginning `u-`, or why not.
fn human_unit_ids(manifest: &Json) -> Result<Vec<String>, &'static str> {
    let ids = manifest
        .get("human_unit_ids")
        .and_then(Json::as_list)
        .ok_or("its `human_unit_ids` is not a list")?;
    let ids: Vec<String> = ids
        .iter()
        .map(|id| {
            id.as_str()
                .filter(|id| id.starts_with("u-"))
                .map(str::to_owned)
        })
        .collect::<Option<_>>()
        .ok_or("its `human_unit_ids` holds an id that is not a `u-` string")?;
    let unique: BTreeSet<&String> = ids.iter().collect();
    if unique.len() != ids.len() {
        return Err("its `human_unit_ids` names a unit twice");
    }
    Ok(ids)
}

/// The corpus row: a manifest that reads, in the form a corpus build writes, a string `generated_at`, its human unit ids ([`human_unit_ids`]) and an integer `totals.units`, since a manifest that is not would otherwise pass every blocking row it is read by.
fn corpus_check(manifest: Option<&Json>, path: &Path) -> Json {
    let Some(manifest) = manifest else {
        return row(
            "fail",
            "The review corpus has no readable manifest.json.".into(),
            Some(CORPUS_REMEDY),
            vec![],
        );
    };
    let shape = if manifest
        .get("generated_at")
        .and_then(Json::as_str)
        .is_none()
    {
        Err("its `generated_at` is not a string")
    } else if !matches!(
        get(get(Some(manifest), "totals"), "units"),
        Some(Json::Int(_))
    ) {
        Err("its `totals.units` is not an integer")
    } else {
        human_unit_ids(manifest).map(|_| ())
    };
    if let Err(why) = shape {
        return row(
            "fail",
            format!(
                "The review corpus manifest {} is not in the form a corpus build writes: {why}.",
                path.display()
            ),
            Some(CORPUS_REMEDY),
            vec![],
        );
    }
    row(
        "ok",
        "The review corpus manifest is present and readable.".into(),
        None,
        vec![],
    )
}

/// `sweep_record.NO_FINDS`.
fn no_finds() -> String {
    crate::pyform::sha256_hex(b"ams-review-accept-sweep: no finds")
}

/// The shards the manifest's classes list that are not files under `review_dir`, as `shards.missing_shards` finds them, or `Err` for classes or shards that are not lists of the shape a corpus build writes.
fn missing_shards(review_dir: &Path, manifest: &Json) -> Result<Vec<String>, ()> {
    let classes: &[Json] = match manifest.get("classes") {
        Some(Json::List(classes)) => classes,
        Some(other) if !other.falsy() => return Err(()),
        _ => &[],
    };
    let mut missing = Vec::new();
    for meta in classes {
        let Json::Map(_) = meta else { return Err(()) };
        let shards: &[Json] = match meta.get("shards") {
            Some(Json::List(shards)) => shards,
            Some(other) if !other.falsy() => return Err(()),
            _ => &[],
        };
        for part in shards {
            let Json::Str(part) = part else {
                return Err(());
            };
            if !review_dir.join(part).is_file() {
                missing.push(part.clone());
            }
        }
    }
    Ok(missing)
}

/// The names a mapping of components holds that [`TABLE_DIFF_COMPONENTS`] does not, in the mapping's order, and the names of that list the mapping lacks, so a component added to or dropped from the fingerprint on the Python side, or a manifest a build of other code wrote, is never passed over.
fn against_components(components: &Json) -> (Vec<String>, Vec<&'static str>) {
    let entries = components.as_map().unwrap_or_default();
    let named = entries
        .iter()
        .map(|(name, _)| name.clone())
        .filter(|name| !TABLE_DIFF_COMPONENTS.contains(&name.as_str()))
        .collect();
    let lacked = TABLE_DIFF_COMPONENTS
        .iter()
        .copied()
        .filter(|name| !entries.iter().any(|(entry, _)| entry == name))
        .collect();
    (named, lacked)
}

fn freshness_check(manifest: &Json, request: &Request, remedy: &str) -> Json {
    let manifest_fp = manifest.get("inputs_fingerprint");
    let unknown = || {
        Json::Map(
            TABLE_DIFF_COMPONENTS
                .iter()
                .map(|name| ((*name).to_owned(), Json::str("unknown")))
                .collect(),
        )
    };
    if !matches!(manifest_fp, Some(Json::Map(_))) {
        return row(
            "fail",
            "The corpus manifest records no input fingerprint, so its freshness cannot be verified.".into(),
            Some(remedy),
            vec![("components".into(), unknown())],
        );
    }
    let Some(current) = request.components.as_ref() else {
        return row(
            "fail",
            "The current build inputs could not be recomputed, so the corpus freshness is unknown."
                .into(),
            Some(remedy),
            vec![("components".into(), unknown())],
        );
    };
    let (named, lacked) = against_components(current);
    if !named.is_empty() || !lacked.is_empty() {
        let why = match (named.is_empty(), lacked.is_empty()) {
            (false, true) => format!(
                "name {}, which this check does not compare",
                named.join(", ")
            ),
            (true, false) => format!("lack {}, which this check compares", lacked.join(", ")),
            _ => format!(
                "name {}, which this check does not compare, and lack {}, which it compares",
                named.join(", "),
                lacked.join(", ")
            ),
        };
        return row(
            "fail",
            format!("The corpus freshness cannot be checked: the current build inputs {why}."),
            Some(COMPONENTS_REMEDY),
            vec![("components".into(), unknown())],
        );
    }
    let (recorded_only, _) = against_components(manifest_fp.expect("a mapping, checked above"));
    if !recorded_only.is_empty() {
        return row(
            "fail",
            format!(
                "The corpus manifest records components this check does not compare: {}.",
                recorded_only.join(", ")
            ),
            Some(remedy),
            vec![("components".into(), unknown())],
        );
    }
    let mut components: Vec<(String, Json)> = Vec::new();
    for name in TABLE_DIFF_COMPONENTS {
        let recorded = get(manifest_fp, name);
        let state = if same(recorded, current.get(name))
            && (recorded.is_some_and(|value| *value != Json::Null) || name == "snapshot")
        {
            "fresh"
        } else if recorded.is_none_or(|value| *value == Json::Null) {
            "unknown"
        } else {
            "stale"
        };
        components.push((name.to_owned(), Json::str(state)));
    }
    let state = |name: &str| {
        components
            .iter()
            .find(|(component, _)| component == name)
            .and_then(|(_, value)| value.as_str())
            .unwrap_or_default()
            .to_owned()
    };
    let hard: Vec<&str> = TABLE_DIFF_COMPONENTS
        .iter()
        .copied()
        .filter(|name| !ASSET_COMPONENTS.contains(name) && state(name) != "fresh")
        .collect();
    let components_value = Json::Map(components.clone());
    if !hard.is_empty() {
        let stale: Vec<&str> = hard
            .iter()
            .copied()
            .filter(|name| state(name) == "stale")
            .collect();
        let mut detail = if stale.is_empty() {
            format!(
                "These components cannot be verified until the next build records them: {}.",
                hard.join(", ")
            )
        } else {
            format!(
                "The build inputs changed since the corpus was generated: {}.",
                stale.join(", ")
            )
        };
        if stale.contains(&"accept_sweep") {
            detail.push_str(
                if same(current.get("accept_sweep"), Some(&Json::Str(no_finds()))) {
                    " The corpus was built with an accept-sweep record that no longer applies."
                } else {
                    " The accept's sweep found changes this corpus does not show, which a corpus build adds."
                },
            );
        }
        return row(
            "fail",
            detail,
            Some(remedy),
            vec![("components".into(), components_value)],
        );
    }
    let recorded_sha =
        get(get(get(Some(manifest), "fonts"), "after"), "sha256").and_then(Json::as_str);
    let after_sha = std::fs::read(request.build_out.join("Senior-Regular.otf"))
        .ok()
        .map(|bytes| crate::pyform::sha256_hex(&bytes));
    if recorded_sha.is_none() || after_sha.as_deref() != recorded_sha {
        return row(
            "fail",
            "The corpus's after font is not the built font on disk: engine/out/build/Senior-Regular.otf is missing or has moved on since this corpus was built, so the review app is serving last build's font.".into(),
            Some(remedy),
            vec![("components".into(), components_value)],
        );
    }
    let missing = missing_shards(Path::new(&request.review_dir), manifest)
        .unwrap_or_else(|()| vec!["the manifest's classes".to_owned()]);
    if !missing.is_empty() {
        return row(
            "fail",
            format!(
                "These shards the manifest lists are missing: {}. The build writes the manifest after its shards, so this corpus is not the one a build left.",
                missing.join(", ")
            ),
            Some(remedy),
            vec![("components".into(), components_value)],
        );
    }
    if ASSET_COMPONENTS.iter().any(|name| state(name) != "fresh") {
        return row(
            "warn",
            "Only the review UI assets changed since the corpus was generated; the units are unchanged, and the cycle refreshes the served copy in place.".into(),
            Some(remedy),
            vec![("components".into(), components_value)],
        );
    }
    row(
        "ok",
        "The corpus reflects the current build inputs.".into(),
        None,
        vec![("components".into(), components_value)],
    )
}

/// Whether a cycle summary is in the form `artifact_cycle.cycle_summary_payload` writes it, as far as the gates row reads it: format `ams-cycle-summary/1`, a string `finished_at` and `exit`, a `corpus` mapping whose `generated_at` is a string or null and whose `inputs_fingerprint` a mapping or null, and `gates`, a mapping of entries each `{status, green, skip}` with a string status, a boolean `green` and a string or null `skip` (`artifact_cycle._gate_entry`); or why not.
fn summary_shape(summary: &Json) -> Result<(), &'static str> {
    if summary.get("format").and_then(Json::as_str) != Some("ams-cycle-summary/1") {
        return Err("its `format` is not ams-cycle-summary/1");
    }
    if summary.get("finished_at").and_then(Json::as_str).is_none()
        || summary.get("exit").and_then(Json::as_str).is_none()
    {
        return Err("its `finished_at` or `exit` is not a string");
    }
    let corpus = summary.get("corpus");
    if !matches!(corpus, Some(Json::Map(_)))
        || !matches!(get(corpus, "generated_at"), Some(Json::Str(_) | Json::Null))
        || !matches!(
            get(corpus, "inputs_fingerprint"),
            Some(Json::Map(_) | Json::Null)
        )
    {
        return Err(
            "its `corpus` is not a mapping of a `generated_at` and an `inputs_fingerprint`",
        );
    }
    let Some(Json::Map(gates)) = summary.get("gates") else {
        return Err("its `gates` is not a mapping");
    };
    for (_, entry) in gates {
        if !matches!(entry.get("status"), Some(Json::Str(_)))
            || !matches!(entry.get("green"), Some(Json::Bool(_)))
            || !matches!(entry.get("skip"), Some(Json::Str(_) | Json::Null))
        {
            return Err(
                "a gate's entry is not a `status` string, a `green` boolean and a `skip` string or null",
            );
        }
    }
    Ok(())
}

fn gates_check(
    summary: Option<&Json>,
    path: &Path,
    generated_at: Option<&Json>,
    manifest_fp: Option<&Json>,
    remedy: &str,
) -> Json {
    let Some(summary) = summary else {
        return row(
            "fail",
            "There is no recorded artifact cycle for this corpus.".into(),
            Some(remedy),
            vec![],
        );
    };
    if let Err(why) = summary_shape(summary) {
        return row(
            "fail",
            format!(
                "The cycle summary {} is not in the form the artifact cycle writes ({why}), so the gates it records cannot be read.",
                path.display()
            ),
            Some(remedy),
            vec![],
        );
    }
    let corpus = summary
        .get("corpus")
        .filter(|value| matches!(value, Json::Map(_)));
    if !same(get(corpus, "generated_at"), generated_at)
        || !same(get(corpus, "inputs_fingerprint"), manifest_fp)
    {
        return row(
            "fail",
            "The recorded cycle is for a different corpus than the one being served.".into(),
            Some(remedy),
            vec![],
        );
    }
    let gates = mapping(summary.get("gates"));
    let entry = |name: &str| -> &[(String, Json)] {
        mapping(
            gates
                .iter()
                .find(|(gate, _)| gate == name)
                .map(|(_, value)| value),
        )
    };
    let field = |name: &str, key: &str| -> Option<Json> {
        entry(name)
            .iter()
            .find(|(field, _)| field == key)
            .map(|(_, value)| value.clone())
    };
    let mut names: Vec<&str> = gates.iter().map(|(name, _)| name.as_str()).collect();
    names.sort_unstable();
    names.dedup();
    let non_green: Vec<&str> = names
        .iter()
        .copied()
        .filter(|name| !truthy(field(name, "green").as_ref()))
        .collect();
    let exit = summary.get("exit").and_then(Json::as_str);
    let finished_at = summary
        .get("finished_at")
        .map_or_else(|| "None".to_owned(), Json::py_str);
    if let Some(exit @ ("interrupted" | "failed")) = exit {
        let failed: Vec<&str> = non_green
            .iter()
            .copied()
            .filter(|name| !truthy(field(name, "skip").as_ref()))
            .collect();
        let detail = if failed.is_empty() {
            format!("The last artifact cycle {exit}.")
        } else {
            format!(
                "The last artifact cycle {exit} with failing gates: {}.",
                failed.join(", ")
            )
        };
        return row("fail", detail, Some(remedy), vec![]);
    }
    if non_green.is_empty() {
        return row(
            "ok",
            format!("The last artifact cycle finished green at {finished_at}."),
            None,
            vec![],
        );
    }
    let unproved: Vec<&str> = non_green
        .iter()
        .copied()
        .filter(|name| !same(field(name, "skip").as_ref(), Some(&Json::str("proved"))))
        .collect();
    if unproved.is_empty() {
        return row(
            "ok",
            format!(
                "The last artifact cycle finished green at {finished_at}; every gate it skipped was already proved on this exact content."
            ),
            None,
            vec![],
        );
    }
    let unverified: Vec<&str> = unproved
        .iter()
        .copied()
        .filter(|name| {
            truthy(field(name, "skip").as_ref())
                || field(name, "status")
                    .and_then(|status| status.as_str().map(str::to_owned))
                    .is_some_and(|status| {
                        status.starts_with("skipped") || status.starts_with("not run")
                    })
        })
        .collect();
    let failing: Vec<&str> = unproved
        .iter()
        .copied()
        .filter(|name| !unverified.contains(name))
        .collect();
    if !failing.is_empty() {
        return row(
            "fail",
            format!(
                "The last artifact cycle has failing gates: {}.",
                failing.join(", ")
            ),
            Some(remedy),
            vec![],
        );
    }
    row(
        "fail",
        format!(
            "The last artifact cycle left gates unverified: {}.",
            unverified.join(", ")
        ),
        Some(remedy),
        vec![],
    )
}

/// `snapshot.parse_pointer` over the pointer at `path` (`snapshot.read_pointer`): the record, `None` when there is no file, or the refusal's message.
fn read_pointer(path: &Path) -> Result<Option<Json>, String> {
    let shown = path.display();
    let raw = match std::fs::read(path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(format!("{shown} does not read: {error}")),
    };
    if std::str::from_utf8(&raw).is_err() {
        return Err(format!("{shown} does not read: it is not UTF-8"));
    }
    let record = pyform::parse(&raw, Dups::LastWins)
        .map_err(|error| format!("{shown} does not read: {error}"))?;
    if record.get("format").and_then(Json::as_str) != Some(POINTER_FORMAT) {
        return Err(format!("{shown} is not an {POINTER_FORMAT} record"));
    }
    let digest = record.get("digest").and_then(Json::as_str);
    if !digest.is_some_and(|digest| {
        digest.len() == 64
            && digest
                .bytes()
                .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    }) {
        return Err(format!("{shown} names no snapshot digest"));
    }
    Ok(Some(record))
}

/// Python's `repr` of a value a pointer holds, for a message that quotes it.
fn py_repr(value: Option<&Json>) -> String {
    match value {
        Some(Json::Str(text)) => crate::pystr::repr(text),
        Some(other) => other.py_str(),
        None => "None".to_owned(),
    }
}

fn snapshot_check(pointer_path: &Path, home: &Path) -> Json {
    let pointer = match read_pointer(pointer_path) {
        Ok(Some(pointer)) => pointer,
        Ok(None) => {
            let name = pointer_path
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_default();
            return row(
                "fail",
                format!("{name} is missing, so no snapshot is the accepted one."),
                Some(RETAKE_REMEDY),
                vec![],
            );
        }
        Err(error) => {
            return row(
                "fail",
                format!("{error}, so no snapshot is the accepted one."),
                Some(RETAKE_REMEDY),
                vec![],
            );
        }
    };
    let digest = pointer
        .get("digest")
        .and_then(Json::as_str)
        .expect("a pointer that reads names a digest");
    let short = &digest[..12];
    if !crate::snapshot::reads_format(pointer.get("snapshot_format").and_then(Json::as_str)) {
        return row(
            "fail",
            format!(
                "The pointer names an {} snapshot, and this checkout reads only {}.",
                py_repr(pointer.get("snapshot_format")),
                crate::snapshot::READABLE_FORMATS.join(" and ")
            ),
            Some(RETAKE_REMEDY),
            vec![],
        );
    }
    let named = match crate::snapshot::current(home) {
        Ok(named) => named,
        Err(error) => {
            let remedy = format!(
                "point {} at a snapshot directory or delete it",
                home.join("current").display()
            );
            return row("fail", format!("{error}."), Some(&remedy), vec![]);
        }
    };
    let directory = match named {
        crate::snapshot::Current::Dangling(name) => {
            return row(
                "fail",
                format!(
                    "The current snapshot, {name}, is gone from this machine; the pointer names {short}."
                ),
                Some(REMAKE_REMEDY),
                vec![],
            );
        }
        crate::snapshot::Current::Missing => {
            return row(
                "fail",
                format!("No snapshot is current on this machine; the pointer names {short}."),
                Some(REMAKE_REMEDY),
                vec![],
            );
        }
        crate::snapshot::Current::Snapshot(directory) => directory,
    };
    let found = match crate::snapshot::load(&directory) {
        Ok(found) => found,
        Err(error) => {
            return row(
                "fail",
                format!("The current snapshot does not read: {error}."),
                Some(REMAKE_REMEDY),
                vec![],
            );
        }
    };
    if found.digest() != digest {
        return row(
            "fail",
            format!(
                "The current snapshot, {}, is not the accepted one the pointer names, {short}.",
                &found.digest()[..12]
            ),
            Some(REMAKE_REMEDY),
            vec![],
        );
    }
    row(
        "ok",
        format!(
            "The current snapshot is the accepted one the pointer names, {short}, taken at {}.",
            found.taken_at().unwrap_or("None")
        ),
        None,
        vec![],
    )
}

/// What the corpus's changes are since: the first twelve hex digits of the commit the snapshot stands for, read from git (`git`, when the last commit to change the pointer names the baseline's digest) or else from the manifest's `baseline`; when neither names one, as while the accept that took it is not committed, when it was taken; and `no snapshot` for a corpus built with none.
pub fn baseline_since(manifest: Option<&Json>, git: &Git) -> String {
    let baseline = get(manifest, "baseline").filter(|value| matches!(value, Json::Map(_)));
    if !truthy(get(baseline, "present")) {
        return "no snapshot".to_owned();
    }
    let from_git = get(baseline, "digest")
        .and_then(Json::as_str)
        .and_then(|digest| git.pointer_commit(digest))
        .map(str::to_owned);
    let commit = from_git.map(Json::Str).or_else(|| {
        get(baseline, "commit")
            .filter(|value| !value.falsy())
            .cloned()
    });
    if let Some(Json::Str(commit)) = commit.filter(|commit| !commit.falsy()) {
        return commit.chars().take(12).collect();
    }
    format!(
        "the snapshot taken at {}",
        get(baseline, "taken_at").map_or_else(|| "None".to_owned(), Json::py_str)
    )
}

const MEND_UNREADABLE: &str = "Make the store readable to this process; it may hold verdicts, so mend it rather than move it aside.";
/// The store row for a store the crate refuses: what the review server makes of it and what mends it, by kind ([`verdict_store::Refused`]), the wording the accept's and the land's refusals share.
fn refused_row(message: &str, kind: &verdict_store::Refused) -> Json {
    let server = kind.server();
    let detail = match kind {
        verdict_store::Refused::ByTheServer(record) => {
            format!("{record}, so {server}, and a pass refuses to land over it.")
        }
        verdict_store::Refused::NoStore => format!(
            "{message}, so {server}, a pass refuses to land over it, and the accept refuses to empty it."
        ),
        verdict_store::Refused::OutOfShape => format!(
            "{message}. {}, but a pass refuses to land over it and the accept to empty it until it is in the shape the writers write.",
            verdict_store::capitalized(server)
        ),
        verdict_store::Refused::Unknown => format!(
            "{message}, so a pass refuses to land over it and the accept to empty it; {server}."
        ),
    };
    row("fail", detail, Some(kind.mend()), vec![])
}

fn verdict_store_check(
    autosave: &Path,
    generated_at: Option<&Json>,
    remedy: &str,
) -> (Json, Option<Store>) {
    let name = format!(
        "The store {}",
        autosave
            .file_name()
            .map(|name| name.to_string_lossy().into_owned())
            .unwrap_or_default()
    );
    let store = match verdict_store::read_store(autosave, &name) {
        Ok(store) => store,
        Err(ReadError::Io(error)) => {
            return (
                row(
                    "fail",
                    format!(
                        "{name} does not read ({error}), so whether it holds verdicts for this corpus is unknown."
                    ),
                    Some(MEND_UNREADABLE),
                    vec![],
                ),
                None,
            );
        }
        Err(ReadError::Refused(refusal)) => {
            let found = std::fs::read(autosave).unwrap_or_default();
            let kind = verdict_store::Refused::of(&refusal, &found, &name);
            return (refused_row(refusal.message(), &kind), None);
        }
    };
    let Some(store) = store else {
        return (
            row(
                "warn",
                "There is no autosave yet, so no in-progress verdicts are loaded.".into(),
                None,
                vec![],
            ),
            None,
        );
    };
    if !same(Some(&Json::str(&store.stamp)), generated_at) {
        return (
            row(
                "fail",
                format!(
                    "The autosave is stamped for a different corpus ({}) than the one being served.",
                    store.stamp
                ),
                Some(remedy),
                vec![],
            ),
            None,
        );
    }
    let effective = store
        .records
        .values()
        .filter(|record| record.verdict != "skip")
        .count();
    (
        row(
            "ok",
            format!(
                "The autosave is aligned with this corpus and holds {} effective verdicts.",
                thousands(count(effective))
            ),
            None,
            vec![],
        ),
        Some(store),
    )
}

fn blanks_check(store: Option<&Store>, human_ids: Option<&[String]>) -> Json {
    let unknown = |detail: &str| {
        Json::Map(vec![
            ("level".into(), Json::str("ok")),
            ("detail".into(), Json::str(detail)),
            ("count".into(), Json::Null),
        ])
    };
    let Some(store) = store else {
        return unknown("The blank count needs an autosave aligned with this corpus.");
    };
    let Some(human_ids) = human_ids else {
        return unknown(
            "The corpus manifest's human unit ids could not be read, so the blank count is unavailable.",
        );
    };
    let human: BTreeSet<&String> = human_ids.iter().collect();
    let remaining = human
        .iter()
        .filter(|unit| {
            store
                .records
                .get(unit.as_str())
                .is_none_or(|record| record.verdict == "skip")
        })
        .count();
    Json::Map(vec![
        ("level".into(), Json::str("ok")),
        (
            "detail".into(),
            Json::Str(format!("{} blanks remaining.", thousands(count(remaining)))),
        ),
        ("count".into(), Json::int(remaining)),
    ])
}

fn diff_check(
    manifest: &Json,
    store: Option<&Store>,
    human_ids: Option<&[String]>,
    git: &Git,
) -> Json {
    let units = get(get(Some(manifest), "totals"), "units").and_then(|units| match units {
        Json::Int(units) => Some(*units),
        _ => None,
    });
    let total = units.unwrap_or(0);
    let none: i64 = manifest
        .get("classes")
        .and_then(Json::as_list)
        .unwrap_or_default()
        .iter()
        .filter(|meta| matches!(meta.get("no_verdict"), Some(Json::Bool(true))))
        .filter_map(|meta| match meta.get("unit_count") {
            Some(Json::Int(count)) => Some(*count),
            _ => None,
        })
        .sum();
    let human: BTreeSet<&String> = human_ids.unwrap_or_default().iter().collect();
    let machine = (total - count(human.len()) - none).max(0);
    let verdict = |unit: &String| {
        store
            .and_then(|store| store.records.get(unit.as_str()))
            .map(|record| record.verdict.as_str())
    };
    let blank = human
        .iter()
        .filter(|unit| matches!(verdict(unit), None | Some("skip")))
        .count();
    let rejected = human
        .iter()
        .filter(|unit| matches!(verdict(unit), Some("reject" | "neither")))
        .count();
    let since = baseline_since(Some(manifest), git);
    let detail = format!(
        "{} unaccepted change{} since {since}: {} need a verdict ({} blank, {} rejected), {} machine-approved, {} need none.",
        thousands(total),
        if total == 1 { "" } else { "s" },
        thousands(count(human.len())),
        thousands(count(blank)),
        thousands(count(rejected)),
        thousands(machine),
        thousands(none)
    );
    let lines = get(get(Some(manifest), "font_changes"), "unshown")
        .and_then(Json::as_list)
        .unwrap_or_default();
    let unchecked = lines
        .iter()
        .map(|line| line.py_str())
        .find(|line| line.starts_with(crate::combined::NOT_CHECKED));
    let unshown = lines.len() - usize::from(unchecked.is_some());
    let detail = match &unchecked {
        None => detail,
        Some(line) => format!("{detail} {line}."),
    };
    let detail = if unshown == 0 {
        detail
    } else {
        format!(
            "{detail} {} between the fonts that no unit shows, which `make review-accept` lists.",
            if unshown == 1 {
                "1 difference".to_owned()
            } else {
                format!("{} differences", thousands(count(unshown)))
            }
        )
    };
    let settled = blank == 0 && rejected == 0;
    let due = total > 0 && settled;
    let remedy = match unchecked.as_deref().map(crate::combined::remedy) {
        None => due.then(|| ACCEPT_REMEDY.to_owned()),
        Some(Some(ACCEPT_REMEDY)) if !settled => {
            Some(format!("settle every verdict, then {ACCEPT_REMEDY}"))
        }
        Some(remedy) => Some(remedy.unwrap_or(ACCEPT_REMEDY).to_owned()),
    };
    row(
        if due || unchecked.is_some() {
            "warn"
        } else {
            "ok"
        },
        detail,
        remedy.as_deref(),
        vec![
            ("count".into(), Json::Int(total)),
            ("human".into(), Json::int(human.len())),
            ("blank".into(), Json::int(blank)),
            ("rejected".into(), Json::int(rejected)),
            ("machine".into(), Json::Int(machine)),
            ("none".into(), Json::Int(none)),
            ("since".into(), Json::Str(since)),
            ("unshown".into(), Json::int(unshown)),
            ("unchecked".into(), Json::Bool(unchecked.is_some())),
        ],
    )
}

/// The file's path relative to the repo root, both resolved, or as it is when it is not under the root.
fn relative(repo_root: &Path, path: &Path) -> String {
    match (
        std::fs::canonicalize(path),
        std::fs::canonicalize(repo_root),
    ) {
        (Ok(path_resolved), Ok(root)) => path_resolved.strip_prefix(&root).map_or_else(
            |_| path.display().to_string(),
            |relative| relative.to_string_lossy().into_owned(),
        ),
        _ => path.display().to_string(),
    }
}

/// The status over the request, as the module docstring says.
pub fn compute_status(request: &Request) -> Json {
    let review_dir = Path::new(&request.review_dir);
    let manifest = load_json_dict(&review_dir.join("manifest.json"));
    let generated_at = get(manifest.as_ref(), "generated_at");
    let manifest_fp = get(manifest.as_ref(), "inputs_fingerprint");
    let running = crate::store_lock::holder(&request.repo_root.join("var/cycle/pass.lock"));
    let remedy = running.map_or_else(
        || CORPUS_REMEDY.to_owned(),
        |pid| format!("wait for the running pass (pid {pid}) to finish"),
    );
    let summary = load_json_dict(&request.cycle_summary);
    let human_ids = request.human_ids.clone().or_else(|| {
        manifest
            .as_ref()
            .and_then(|manifest| human_unit_ids(manifest).ok())
    });
    let corpus = corpus_check(manifest.as_ref(), &review_dir.join("manifest.json"));
    let (store_row, store) = verdict_store_check(&request.autosave, generated_at, &remedy);
    let mut checks: Vec<(String, Json)> = vec![("corpus".into(), corpus)];
    if let Some(manifest) = manifest.as_ref() {
        checks.push((
            "freshness".into(),
            freshness_check(manifest, request, &remedy),
        ));
    }
    checks.push((
        "gates".into(),
        gates_check(
            summary.as_ref(),
            &request.cycle_summary,
            generated_at,
            manifest_fp,
            &remedy,
        ),
    ));
    checks.push((
        "snapshot".into(),
        snapshot_check(&request.pointer, &request.snapshot_home),
    ));
    checks.push(("verdict_store".into(), store_row));
    checks.push((
        "blanks".into(),
        blanks_check(store.as_ref(), human_ids.as_deref()),
    ));
    if let Some(manifest) = manifest.as_ref() {
        checks.push((
            "diff".into(),
            diff_check(manifest, store.as_ref(), human_ids.as_deref(), &request.git),
        ));
    }
    let ready = BLOCKING.iter().all(|name| {
        checks
            .iter()
            .find(|(check, _)| check == name)
            .is_some_and(|(_, check)| check.get("level").and_then(Json::as_str) != Some("fail"))
    });
    let kept = verdict_store::summarize_orphans(&verdict_store::orphans_dir_for(&request.autosave));
    let kept_value = |reason: &str| {
        let entry = &kept
            .iter()
            .find(|(name, _)| *name == reason)
            .expect("every reason is counted")
            .1;
        Json::Map(vec![
            ("count".into(), Json::int(entry.count)),
            (
                "newest_at".into(),
                Json::opt_str(entry.newest_at.as_deref()),
            ),
            (
                "file".into(),
                Json::opt_str(
                    entry
                        .file
                        .as_deref()
                        .map(|file| relative(&request.repo_root, file)),
                ),
            ),
            (
                "recent".into(),
                Json::List(
                    entry
                        .recent
                        .iter()
                        .map(|(at, count)| Json::List(vec![Json::str(at), Json::int(*count)]))
                        .collect(),
                ),
            ),
        ])
    };
    Json::Map(vec![
        ("ready".into(), Json::Bool(ready)),
        (
            "corpus".into(),
            Json::Map(vec![
                ("dir".into(), Json::str(&request.review_dir)),
                (
                    "generated_at".into(),
                    generated_at.cloned().unwrap_or(Json::Null),
                ),
                (
                    "repo_head".into(),
                    get(manifest.as_ref(), "repo_head")
                        .cloned()
                        .unwrap_or(Json::Null),
                ),
                (
                    "mode".into(),
                    get(manifest.as_ref(), "mode")
                        .cloned()
                        .unwrap_or(Json::Null),
                ),
            ]),
        ),
        ("checks".into(), Json::Map(checks)),
        ("orphans".into(), kept_value("orphan")),
        ("conflicts".into(), kept_value("conflict")),
    ])
}

/// Reads the request (a file, or standard input for `-`) and writes the answer.
pub fn run(request: &str) -> Result<(), String> {
    let text = crate::read_input(request)?;
    let parsed = parse_request(&text).map_err(|error| format!("{request}: {error}"))?;
    let status = compute_status(&parsed);
    let answer = Json::Map(vec![
        ("format".into(), Json::str(ANSWER_FORMAT)),
        ("status".into(), status),
    ]);
    crate::write_out(&format!("{}\n", answer.dumps(true, None)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_are_written_with_thousands_separators() {
        for (value, text) in [
            (0, "0"),
            (999, "999"),
            (1000, "1,000"),
            (1_234_567, "1,234,567"),
            (-4321, "-4,321"),
        ] {
            assert_eq!(thousands(value), text);
        }
    }

    /// The commit the diff row names: git's when the pointer it last committed names the baseline's digest, else the manifest's, else when the snapshot was taken.
    #[test]
    fn the_baseline_reads_as_python_reads_it() {
        let manifest = |baseline: &str| {
            pyform::parse(
                format!("{{\"baseline\": {baseline}}}").as_bytes(),
                Dups::Refuse,
            )
            .unwrap()
        };
        let git = Git {
            commit: Some("0123456789abcdef0123".into()),
            digest: Some("d".into()),
        };
        assert_eq!(
            baseline_since(
                Some(&manifest(
                    r#"{"present": true, "digest": "d", "commit": "fedcba9876543210"}"#
                )),
                &git
            ),
            "0123456789ab"
        );
        assert_eq!(
            baseline_since(
                Some(&manifest(
                    r#"{"present": true, "digest": "e", "commit": "fedcba9876543210"}"#
                )),
                &git
            ),
            "fedcba987654"
        );
        assert_eq!(
            baseline_since(
                Some(&manifest(
                    r#"{"present": true, "digest": "e", "commit": null, "taken_at": "2026-11-25T00:00:00Z"}"#
                )),
                &git
            ),
            "the snapshot taken at 2026-11-25T00:00:00Z"
        );
        assert_eq!(
            baseline_since(
                Some(&manifest(
                    r#"{"present": true, "digest": "e", "commit": ""}"#
                )),
                &git
            ),
            "the snapshot taken at None"
        );
        assert_eq!(
            baseline_since(Some(&manifest(r#"{"present": false}"#)), &git),
            "no snapshot"
        );
        assert_eq!(baseline_since(None, &git), "no snapshot");
    }

    /// The gates row reads each skip kind of the cycle summary.
    #[test]
    fn the_gates_row_reads_each_skip_kind() {
        let summary = |gates: &str, exit: &str| {
            pyform::parse(
                format!("{{\"format\": \"ams-cycle-summary/1\", \"corpus\": {{\"generated_at\": \"S\", \"inputs_fingerprint\": {{\"a\": 1}}}}, \"gates\": {gates}, \"exit\": {exit}, \"finished_at\": \"F\"}}").as_bytes(),
                Dups::Refuse,
            )
            .unwrap()
        };
        let fp = pyform::parse(br#"{"a": 1.0}"#, Dups::Refuse).unwrap();
        let path = Path::new("/r/engine/out/cycle_summary.json");
        let detail = |gates: &str, exit: &str| {
            let checked = gates_check(
                Some(&summary(gates, exit)),
                path,
                Some(&Json::str("S")),
                Some(&fp),
                "R",
            );
            format!(
                "{} {}",
                checked.get("level").unwrap().py_str(),
                checked.get("detail").unwrap().py_str()
            )
        };
        let gate = |status: &str, green: bool, skip: &str| {
            format!("{{\"status\": \"{status}\", \"green\": {green}, \"skip\": {skip}}}")
        };
        assert_eq!(
            detail(
                &format!(
                    "{{\"b\": {}, \"a\": {}}}",
                    gate("green", true, "null"),
                    gate("green", true, "null")
                ),
                "\"ok\""
            ),
            "ok The last artifact cycle finished green at F."
        );
        assert_eq!(
            detail(
                &format!("{{\"b\": {}}}", gate("skipped (x)", false, "\"proved\"")),
                "\"ok\""
            ),
            "ok The last artifact cycle finished green at F; every gate it skipped was already proved on this exact content."
        );
        assert_eq!(
            detail(
                &format!(
                    "{{\"b\": {}, \"a\": {}, \"c\": {}}}",
                    gate("skipped", false, "\"forced\""),
                    gate("not run", false, "null"),
                    gate("FAILED", false, "null")
                ),
                "\"ok\""
            ),
            "fail The last artifact cycle has failing gates: c."
        );
        assert_eq!(
            detail(
                &format!(
                    "{{\"b\": {}, \"a\": {}}}",
                    gate("skipped", false, "\"forced\""),
                    gate("skipped (x)", false, "null")
                ),
                "\"ok\""
            ),
            "fail The last artifact cycle left gates unverified: a, b."
        );
        assert_eq!(
            detail(
                &format!(
                    "{{\"b\": {}, \"a\": {}}}",
                    gate("skipped", false, "\"forced\""),
                    gate("FAILED", false, "null")
                ),
                "\"failed\""
            ),
            "fail The last artifact cycle failed with failing gates: a."
        );
        assert_eq!(
            gates_check(
                Some(&summary("{}", "\"ok\"")),
                path,
                Some(&Json::str("T")),
                Some(&fp),
                "R"
            )
            .get("detail")
            .unwrap()
            .py_str(),
            "The recorded cycle is for a different corpus than the one being served."
        );
    }

    /// A cycle summary that is not in the form the artifact cycle writes fails the gates row, naming the file: a `gates` that is not a mapping, an entry missing a field, no `format`.
    #[test]
    fn a_summary_no_writer_writes_fails_the_gates_row() {
        let path = Path::new("/r/engine/out/cycle_summary.json");
        for summary in [
            r#"{"format": "ams-cycle-summary/1", "exit": "ok", "finished_at": "F", "corpus": {"generated_at": "S", "inputs_fingerprint": null}, "gates": ["js"]}"#,
            r#"{"format": "ams-cycle-summary/1", "exit": "ok", "finished_at": "F", "corpus": {"generated_at": "S", "inputs_fingerprint": null}, "gates": {"js": {"green": true}}}"#,
            r#"{"exit": "ok", "finished_at": "F", "corpus": {"generated_at": "S", "inputs_fingerprint": null}, "gates": {}}"#,
            r#"{"format": "ams-cycle-summary/1", "exit": "ok", "finished_at": "F", "corpus": [], "gates": {}}"#,
        ] {
            let checked = gates_check(
                Some(&pyform::parse(summary.as_bytes(), Dups::Refuse).unwrap()),
                path,
                Some(&Json::str("S")),
                Some(&Json::Null),
                "R",
            );
            assert_eq!(checked.get("level"), Some(&Json::str("fail")), "{summary}");
            assert!(checked.get("detail").unwrap().py_str().starts_with("The cycle summary /r/engine/out/cycle_summary.json is not in the form the artifact cycle writes"), "{summary}");
        }
    }

    /// A manifest not in the form a corpus build writes fails the corpus row, naming the file.
    #[test]
    fn a_manifest_no_writer_writes_fails_the_corpus_row() {
        let path = Path::new("/r/manifest.json");
        let good = r#"{"generated_at": "S", "human_unit_ids": ["u-1"], "totals": {"units": 1}}"#;
        assert_eq!(
            corpus_check(
                Some(&pyform::parse(good.as_bytes(), Dups::Refuse).unwrap()),
                path
            )
            .get("level"),
            Some(&Json::str("ok"))
        );
        for (manifest, why) in [
            (
                r#"{"human_unit_ids": ["u-1"], "totals": {"units": 1}}"#,
                "its `generated_at` is not a string",
            ),
            (
                r#"{"generated_at": "S", "human_unit_ids": ["u-1"], "totals": {"units": true}}"#,
                "its `totals.units` is not an integer",
            ),
            (
                r#"{"generated_at": "S", "human_unit_ids": ["x-1"], "totals": {"units": 1}}"#,
                "its `human_unit_ids` holds an id that is not a `u-` string",
            ),
            (
                r#"{"generated_at": "S", "human_unit_ids": ["u-1", "u-1"], "totals": {"units": 1}}"#,
                "its `human_unit_ids` names a unit twice",
            ),
        ] {
            let checked = corpus_check(
                Some(&pyform::parse(manifest.as_bytes(), Dups::Refuse).unwrap()),
                path,
            );
            assert_eq!(
                checked.get("detail").unwrap().py_str(),
                format!(
                    "The review corpus manifest /r/manifest.json is not in the form a corpus build writes: {why}."
                )
            );
        }
    }
}
