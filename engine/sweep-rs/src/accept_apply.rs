//! The accept's writes and what it says of them, `ams-sweep accept-apply <request> [--lifeline=<path>] [--now=STAMP]`: the section of the accept (`make review-accept`) that holds the verdict store's lock, which reads the store against the corpus, takes the snapshot, writes the tracked pointer and keeps and empties the store, and the dry run's reading of the same store and its plan of those writes. `engine/review/accept.py`'s `run` runs both (`accept.accept_apply`, `accept.accept_plan`); its docstring says what the accept is for and the order of its refusals, and this module is the specification of the section, step for step, and of its request and answers. The refusals before it, the readiness check, the corpus's match with the build, `current`, the pass lock and the accept's sweep, and the open tabs' reload and the two lines after it, are the caller's.
//!
//! **The request.** One JSON object, [`REQUEST_FORMAT`], with exactly these fields: `mode`, `plan` for the dry run or `apply`; `store`, `corpus`, `tables`, `home` and `pointer`, the verdict store, the served corpus's directory, the build, the snapshots' home and the tracked pointer, each as Python's `str(Path)` writes it; `retake`, whether the accept is a retake; `checked`, for a retake's `apply`, the build as the caller found it before checking it against the sources on disk, `{font, tables}`, the font's SHA-256 and the stamp its tables carry, each null where there is none, and null for anything else; `git`, `{commit, digest}`, what git says of the tracked pointer, as the readiness request carries it ([`crate::review_status`]); `sweep`, the accept's sweep as the caller found it, `{path, record}` with the record or null, or null when none was found; and `take`, for `apply`, the take's `spec`, `configs`, `source` and `python` as a take request carries them ([`crate::snapshot`]), and null for `plan`.
//!
//! **Reading the corpus and the store.** The corpus's manifest is read as `accept.read_corpus` reads it: its human units are the strings of its `human_unit_ids`, none when that is not a list, its stamp its `generated_at`, and what a retake prints its `totals.units` and its `baseline`. The store is read whole ([`crate::verdict_store::parse_store`], naming it `the store <path>`): each human unit's verdict, or none for a blank, and the store's bytes. A store holding a record `verdict_store.well_formed` refuses refuses the accept with the message the review server gives it (`verdict_store.MalformedStore`); one this crate does not read at all refuses it too ([`crate::verdict_store::Refusal::Unread`]), retake or not, so the accept never empties a store it cannot keep as found. The review server takes some such stores for no store and reads others as verdict stores it may be serving; each refusal says which, and what mends it, in the words the readiness check's store row uses ([`crate::verdict_store::Refused`]).
//!
//! **The plan**, `mode: plan`, reads the corpus and the store without the lock and answers [`PLAN_FORMAT`]: `{"format", "refusal", "span", "lines"}`. `refusal` is the store's refusal, or, but for a retake, the verdicts' while a human unit is blank, skipped, rejected or neither, or null; `span` is the line a retake says first, what it accepts unreviewed (every change since the commit the old snapshot stands for, and the corpus's counts), null for any other accept; `lines` are what `--apply` writes, in its order, the sweep's line first; a store that is there and does not read is planned as no store, with the line saying so beside the refusal that names it.
//!
//! **The apply**, `mode: apply`, takes the store's lock, waiting and saying so first ([`crate::store_lock::announce_wait`]); reads the corpus and the store; for a retake says the span line, and otherwise refuses while a human unit is blank, skipped, rejected or neither; says the plan's lines; takes the snapshot of the build into the home in this process ([`crate::snapshot::take_checked`]), refused before it is installed while it is not of the build the corpus shows, its font not the corpus's after font or its tables' stamp not the corpus's `tables` component, or for a retake while it is not of the build `checked` names ([`is_the_build`]), so a build that changed after the caller's own check is never accepted; writes the pointer, `{format, snapshot_format, digest, taken_at, python}` as `json.dumps(record, indent=2)` and a newline, through `.<name>.partial`; keeps the store's bytes as found, gzipped at level 6 with a zero time, at `var/keep/review-accept/store.json.gz` beside the store, through `store.json.gz.tmp`, replacing what the last accept kept; and writes an empty store stamped for the corpus ([`crate::verdict_store::write_store`]). Each line goes to stderr as it is said, for the caller to print. A refusal exits 1 with its message, and nothing is written; the answer is one JSON line, [`APPLY_FORMAT`]: `{"format", "state": "accepted", "digest", "message": null}` once everything is written, or `{"format", "state": "partly-written", "digest": null, "message"}` when a step failed after the take installed the snapshot, the message saying what is installed and what to run. The kept store's deflate stream is `miniz_oxide`'s ([`crate::gzip::pack`]), so its packed bytes are not the ones Python's zlib writes; its header and its unpacked bytes are.
//!
//! **Its caller's end.** With `--lifeline`, the caller's end or SIGINT, SIGTERM or SIGHUP before the take installs the snapshot stops the accept at once, exit 3, with nothing written but what a take killed outright leaves, as the take's own lifeline does ([`crate::lifeline`]). One after the install ends nothing ([`crate::lifeline::finish_after_commit`]): the accept writes the pointer and the store and its answer and exits as it would have, 0, a line on stderr saying it was stopped; so a stop never leaves the snapshot current with the pointer or the store unwritten, and the exit status says which happened, 3 for nothing written and 0 with the answer for everything. Only SIGKILL leaves part of an accept, and a caller that meets an exit other than 0 or 1 reads the state from disk (`accept.accept_written`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde_json::Value as Raw;

use crate::pyform::{self, Dups, Json};
use crate::review_status::{Git, baseline_since, thousands};
use crate::snapshot::{self, Current, TakeRequest};
use crate::store_lock;
use crate::verdict_store::{self, Refusal};

/// The value of a request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-accept-apply-request/1";

/// The value of a plan's answer's `format` key.
pub const PLAN_FORMAT: &str = "ams-accept-plan/1";

/// The value of an apply's answer's `format` key.
pub const APPLY_FORMAT: &str = "ams-accept-apply/1";

/// The tracked pointer's format, `snapshot.POINTER_FORMAT`.
const POINTER_FORMAT: &str = "ams-review-snapshot-pointer/1";

/// Where the accept keeps the store as found, beside the store, `accept.KEEP` and `KEPT_STORE`.
const KEPT_STORE: &str = "var/keep/review-accept/store.json.gz";

/// The verdicts that stand between a human unit and the accept, beside a blank.
const OPEN_VERDICTS: [&str; 3] = ["skip", "reject", "neither"];

const REQUEST_FIELDS: &[&str] = &[
    "format", "mode", "store", "corpus", "tables", "home", "pointer", "retake", "checked", "git",
    "sweep", "take",
];

/// A build by what tells it from another: its font's SHA-256 and the stamp its tables carry, each `None` where there is none.
#[derive(Debug, PartialEq, Eq)]
pub struct Build {
    pub font: Option<String>,
    pub tables: Option<String>,
}

/// One parsed request, as the module docstring says.
#[derive(Debug, PartialEq)]
pub struct Request {
    pub apply: bool,
    pub store: PathBuf,
    pub corpus: PathBuf,
    pub tables: String,
    pub home: PathBuf,
    pub pointer: PathBuf,
    pub retake: bool,
    pub checked: Option<Build>,
    pub git: Git,
    pub sweep: Option<(String, Option<serde_json::Map<String, Raw>>)>,
    pub take: Option<TakeRequest>,
}

fn text(object: &serde_json::Map<String, Raw>, key: &str) -> Result<String, String> {
    object
        .get(key)
        .and_then(Raw::as_str)
        .filter(|text| !text.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| format!("`{key}` is not a non-empty string"))
}

fn optional_text(value: Option<&Raw>, key: &str) -> Result<Option<String>, String> {
    match value {
        Some(Raw::Null) => Ok(None),
        Some(Raw::String(text)) => Ok(Some(text.clone())),
        _ => Err(format!("`{key}` is not a string or null")),
    }
}

/// Reads a request, refusing any other shape.
pub fn parse_request(text_in: &str) -> Result<Request, String> {
    let value: Raw = serde_json::from_str(text_in)
        .map_err(|error| format!("the request is not JSON: {error}"))?;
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
    let apply = match object.get("mode").and_then(Raw::as_str) {
        Some("apply") => true,
        Some("plan") => false,
        _ => return Err("`mode` is neither `plan` nor `apply`".to_owned()),
    };
    let Some(Raw::Bool(retake)) = object.get("retake") else {
        return Err("`retake` is not a boolean".to_owned());
    };
    let checked = match object.get("checked") {
        Some(Raw::Null) => None,
        Some(Raw::Object(checked)) if checked.len() == 2 => Some(Build {
            font: optional_text(checked.get("font"), "checked.font")?,
            tables: optional_text(checked.get("tables"), "checked.tables")?,
        }),
        _ => return Err("`checked` is not `{font, tables}` or null".to_owned()),
    };
    if checked.is_some() != (apply && *retake) {
        return Err("`checked` is given for a retake's `apply` and for nothing else".to_owned());
    }
    let Some(Raw::Object(git)) = object.get("git") else {
        return Err("`git` is not a mapping".to_owned());
    };
    if git.len() != 2 {
        return Err("`git` holds other fields than `commit` and `digest`".to_owned());
    }
    let sweep = match object.get("sweep") {
        Some(Raw::Null) => None,
        Some(Raw::Object(sweep)) if sweep.len() == 2 => {
            let path = text(sweep, "path")?;
            let record = match sweep.get("record") {
                Some(Raw::Null) => None,
                Some(Raw::Object(record)) => Some(record.clone()),
                _ => return Err("`sweep.record` is not a mapping or null".to_owned()),
            };
            Some((path, record))
        }
        _ => return Err("`sweep` is not `{path, record}` or null".to_owned()),
    };
    let take = match object.get("take") {
        Some(Raw::Null) => None,
        Some(Raw::Object(take)) => {
            let mut request = serde_json::Map::new();
            request.insert(
                "format".into(),
                Raw::String(snapshot::TAKE_REQUEST_FORMAT.into()),
            );
            request.insert("tables".into(), Raw::String(text(object, "tables")?));
            request.insert("home".into(), Raw::String(text(object, "home")?));
            for (key, value) in take {
                request.insert(key.clone(), value.clone());
            }
            Some(
                snapshot::parse_take_request(&Raw::Object(request).to_string())
                    .map_err(|error| format!("`take`: {error}"))?,
            )
        }
        _ => return Err("`take` is not a mapping or null".to_owned()),
    };
    if apply != take.is_some() {
        return Err("`take` is given for `apply` and for nothing else".to_owned());
    }
    Ok(Request {
        apply,
        store: PathBuf::from(text(object, "store")?),
        corpus: PathBuf::from(text(object, "corpus")?),
        tables: text(object, "tables")?,
        home: PathBuf::from(text(object, "home")?),
        pointer: PathBuf::from(text(object, "pointer")?),
        retake: *retake,
        checked,
        git: Git {
            commit: optional_text(git.get("commit"), "git.commit")?,
            digest: optional_text(git.get("digest"), "git.digest")?,
        },
        sweep,
        take,
    })
}

/// The corpus as the accept reads it: its manifest, its human units and its stamp.
struct Corpus {
    manifest: Json,
    human: Vec<String>,
    stamp: Option<Json>,
}

/// The corpus's manifest as `accept.read_corpus` reads it, refused when it does not read as a JSON object, with its human units and its stamp.
fn read_corpus(corpus: &Path) -> Result<Corpus, String> {
    let path = corpus.join("manifest.json");
    let raw = std::fs::read(&path).map_err(|error| {
        format!(
            "the corpus {} has no manifest that reads ({error})",
            corpus.display()
        )
    })?;
    let manifest = pyform::parse(&raw, Dups::LastWins).map_err(|error| {
        format!(
            "the corpus {} has no manifest that reads ({error})",
            corpus.display()
        )
    })?;
    if !matches!(manifest, Json::Map(_)) {
        return Err(format!(
            "the corpus {} has no manifest that reads (it is not a JSON object)",
            corpus.display()
        ));
    }
    let mut human: Vec<String> = manifest
        .get("human_unit_ids")
        .and_then(Json::as_list)
        .unwrap_or_default()
        .iter()
        .filter_map(Json::as_str)
        .map(str::to_owned)
        .collect();
    human.sort();
    human.dedup();
    let stamp = manifest.get("generated_at").cloned();
    Ok(Corpus {
        manifest,
        human,
        stamp,
    })
}

/// The store against the corpus: its bytes, `None` with no file, and each human unit's verdict, `None` for a blank.
struct Standing {
    raw: Option<Vec<u8>>,
    verdicts: BTreeMap<String, Option<String>>,
}

impl Standing {
    fn units(&self, verdict: Option<&str>) -> usize {
        self.verdicts
            .values()
            .filter(|found| found.as_deref() == verdict)
            .count()
    }

    /// Why the corpus's changes cannot be accepted as the store stands, or `None`: every human unit holds a verdict, and none is a skip, a reject or a neither.
    fn refusal(&self) -> Option<String> {
        let parts: Vec<String> = [None]
            .into_iter()
            .chain(OPEN_VERDICTS.iter().map(|verdict| Some(*verdict)))
            .filter_map(|verdict| {
                let count = self.units(verdict);
                (count > 0).then(|| {
                    format!(
                        "{} {}",
                        thousands(i64::try_from(count).expect("a count")),
                        verdict.unwrap_or("blank")
                    )
                })
            })
            .collect();
        if parts.is_empty() {
            return None;
        }
        Some(format!(
            "of the corpus's {} human units, {}: verdict every unit, approving, finding either fine or calling identical, before the accept, or fix what was rejected and run `make artifact-cycle` first",
            thousands(i64::try_from(self.verdicts.len()).expect("a count")),
            parts.join(", ")
        ))
    }

    fn open(&self) -> usize {
        self.verdicts
            .values()
            .filter(|verdict| {
                verdict
                    .as_deref()
                    .is_none_or(|verdict| OPEN_VERDICTS.contains(&verdict))
            })
            .count()
    }
}

/// The store at `store` against the human units, refused as the module docstring says.
fn read_standing(store: &Path, human: &[String]) -> Result<Standing, String> {
    let raw = match std::fs::read(store) {
        Ok(raw) => Some(raw),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
        Err(error) => return Err(format!("{}: {error}", store.display())),
    };
    let records = match &raw {
        None => BTreeMap::new(),
        Some(raw) => {
            let name = format!("the store {}", store.display());
            verdict_store::parse_store(raw, &name)
                .map_err(|refusal| {
                    let tail = verdict_store::Refused::of(&refusal, raw, &name).tail(&refusal);
                    match refusal {
                        Refusal::Malformed(message) => format!(
                            "{message}, and the accept refuses a store holding such a record so that it never empties one; {tail}"
                        ),
                        Refusal::Unread(message) => format!(
                            "{message}, and the accept refuses a store it does not read so that it never empties one; {tail}"
                        ),
                    }
                })?
                .records
        }
    };
    let verdicts = human
        .iter()
        .map(|unit| {
            (
                unit.clone(),
                records.get(unit).map(|record| record.verdict.clone()),
            )
        })
        .collect();
    Ok(Standing { raw, verdicts })
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// What a retake accepts unreviewed: every change since the commit the old snapshot stands for, and the corpus's counts.
fn span_line(corpus: &Corpus, standing: Option<&Standing>, git: &Git) -> String {
    let mut line = format!(
        "--retake accepts unreviewed every change since {}",
        baseline_since(Some(&corpus.manifest), git)
    );
    if let Some(standing) = standing {
        let units = corpus
            .manifest
            .get("totals")
            .filter(|totals| !totals.falsy())
            .and_then(|totals| totals.get("units"))
            .map_or_else(|| "None".to_owned(), Json::py_str);
        line.push_str(&format!(
            ": the corpus lists {units} changes, {} of them human units, {} not accepted",
            thousands(i64::try_from(standing.verdicts.len()).expect("a count")),
            thousands(i64::try_from(standing.open()).expect("a count"))
        ));
    }
    line
}

/// The plan's line for the accept's sweep: what its record found, that it runs once the refusals clear, or that a retake skips it.
fn sweep_line(request: &Request) -> String {
    if request.retake {
        return "skip the accept's sweep, as --retake skips the verdict checks".to_owned();
    }
    match &request.sweep {
        Some((path, Some(record))) => format!(
            "take the accept sweep's record {}, which found {}",
            file_name(Path::new(path)),
            crate::accept_sweep::summary(record)
        ),
        _ => "run the accept's sweep once the refusals below clear, and refuse while it finds a change the corpus does not show".to_owned(),
    }
}

/// The tables' stamp as `snapshot.tables_stamp` gives it, `None` where a head does not read or two disagree, written as Python writes it into a line.
fn tables_stamp(tables: &str) -> String {
    match crate::review_corpus::tables_stamp(tables) {
        Ok(Some(stamp)) => stamp,
        _ => "None".to_owned(),
    }
}

/// The current snapshot's name for a message: a snapshot's directory name, or a dangling name.
fn current_name(named: &Current) -> Option<String> {
    match named {
        Current::Snapshot(directory) => Some(file_name(directory)),
        Current::Dangling(name) => Some(name.clone()),
        Current::Missing => None,
    }
}

/// What `--apply` checks and writes, in its order.
fn plan_lines(
    request: &Request,
    corpus: &Corpus,
    standing: Option<&Standing>,
    named: Option<&Current>,
) -> Vec<String> {
    let records = standing.map_or(0, |standing| {
        standing
            .verdicts
            .values()
            .filter(|verdict| verdict.is_some())
            .count()
    });
    let kept = match named {
        Some(Current::Snapshot(directory)) => {
            format!(", and keep {} as the previous one", file_name(directory))
        }
        Some(Current::Dangling(name)) => {
            format!(", and delete no other snapshot, since the current one, {name}, is gone")
        }
        Some(Current::Missing) => {
            ", and delete no other snapshot, since none is current".to_owned()
        }
        None => String::new(),
    };
    let store = file_name(&request.store);
    let kept_store = request
        .store
        .parent()
        .unwrap_or_else(|| Path::new(""))
        .join(KEPT_STORE);
    let mut lines = vec![
        sweep_line(request),
        format!(
            "take a snapshot of {} (tables {}) into {}, make it current{kept}",
            request.tables,
            tables_stamp(&request.tables),
            request.home.display()
        ),
        format!("write {} naming it", request.pointer.display()),
        match standing {
            Some(standing) if standing.raw.is_some() => {
                format!("keep {store} as found at {}", kept_store.display())
            }
            None if request.store.symlink_metadata().is_ok() => format!(
                "keep no store: {store} does not read as a verdict store, which --apply refuses (below)"
            ),
            _ => format!("keep no store ({store} does not exist)"),
        },
        format!(
            "write an empty {store} stamped for the corpus {}, dropping its {} verdicts on the corpus's human units",
            corpus.stamp.as_ref().map_or_else(|| "None".to_owned(), Json::py_str),
            thousands(i64::try_from(records).expect("a count"))
        ),
        "tell the open review tabs to reload onto the empty store, when this checkout's review server listens".to_owned(),
    ];
    lines.extend(if request.retake && !shows_the_font(request, &corpus.manifest) {
        vec![
            "accept whatever differs between the fonts that no unit shows, which this corpus does not list, since it shows another font than the build's".to_owned(),
        ]
    } else {
        unshown_lines(&corpus.manifest)
    });
    lines
}

/// Whether the corpus's after font is the build's, which a retake does not require.
fn shows_the_font(request: &Request, manifest: &Json) -> bool {
    let built = std::fs::read(Path::new(&request.tables).join(snapshot::FONT_NAME));
    built.is_ok_and(|built| shown_build(manifest).font == Some(pyform::sha256_hex(&built)))
}

/// What the accept says of the differences between the two fonts that no unit of the corpus shows, the manifest's `font_changes.unshown` ([`crate::review_corpus::rest`]): nothing where there is none.
fn unshown_lines(manifest: &Json) -> Vec<String> {
    let Some(unshown) = manifest
        .get("font_changes")
        .and_then(|changes| changes.get("unshown"))
        .and_then(Json::as_list)
    else {
        return vec![
            "accept whatever differs between the fonts that no unit shows, which this corpus does not list".to_owned(),
        ];
    };
    if unshown.is_empty() {
        return Vec::new();
    }
    let mut lines = vec![format!(
        "accept with the units {} between the fonts that no unit shows:",
        if unshown.len() == 1 {
            "1 difference".to_owned()
        } else {
            format!("{} differences", unshown.len())
        }
    )];
    lines.extend(unshown.iter().map(|line| format!("  {}", line.py_str())));
    lines
}

/// The dry run's reading: the store's refusal or the verdicts', the retake's span line, and the plan's lines.
fn plan(request: &Request) -> Result<Json, String> {
    let corpus = read_corpus(&request.corpus)?;
    let named = snapshot::current(&request.home).ok();
    let (standing, refusal) = match read_standing(&request.store, &corpus.human) {
        Ok(standing) => {
            let refusal = if request.retake {
                None
            } else {
                standing.refusal()
            };
            (Some(standing), refusal)
        }
        Err(refusal) => (None, Some(refusal)),
    };
    let span = request
        .retake
        .then(|| span_line(&corpus, standing.as_ref(), &request.git));
    Ok(Json::Map(vec![
        ("format".into(), Json::str(PLAN_FORMAT)),
        ("refusal".into(), Json::opt_str(refusal)),
        ("span".into(), Json::opt_str(span)),
        (
            "lines".into(),
            Json::List(
                plan_lines(request, &corpus, standing.as_ref(), named.as_ref())
                    .into_iter()
                    .map(Json::Str)
                    .collect(),
            ),
        ),
    ]))
}

/// The recovery a partial write names for the snapshot `now` installed and current: a retake runs again as it is, its take finding that snapshot; an ordinary accept's readiness check fails while `current` names another snapshot than the pointer, so the remake makes the accepted one current again first.
fn recovery(request: &Request, before: Option<&Current>, now: &str) -> String {
    if request.retake {
        return "`make review-accept ARGS='--apply --retake'` again keeps that snapshot and writes them".to_owned();
    }
    let accepted = before.and_then(current_name).map_or_else(
        || "the accepted snapshot".to_owned(),
        |name| format!("the accepted snapshot {name}"),
    );
    format!(
        "`make review-snapshot-remake` makes {accepted} current again, keeping {now} beside it, and `make review-accept ARGS=--apply` then keeps {now} and writes them"
    )
}

/// The build the corpus shows, as `accept.match_refusal` reads it: its after font's digest and its `tables` component.
fn shown_build(manifest: &Json) -> Build {
    let shown = |keys: &[&str]| {
        keys.iter()
            .try_fold(manifest, |value, key| value.get(key))
            .and_then(Json::as_str)
            .map(str::to_owned)
    };
    Build {
        font: shown(&["fonts", "after", "sha256"]),
        tables: shown(&["inputs_fingerprint", "tables"]),
    }
}

/// Refuses a staged snapshot that is not of `build`, the one a retake's caller checked or the one the corpus shows, by its font's digest and the stamp its tables carry.
fn is_the_build(build: &Build, staged: &snapshot::Snapshot, retake: bool) -> Result<(), String> {
    let font = staged
        .record
        .get("files")
        .and_then(|files| files.get(snapshot::FONT_NAME))
        .and_then(|file| file.get("sha256"))
        .and_then(Raw::as_str);
    let tables = staged.record.get("tables_stamp").and_then(Raw::as_str);
    let moved = match (
        font.is_some() && font == build.font.as_deref(),
        tables.is_some() && tables == build.tables.as_deref(),
    ) {
        (true, true) => return Ok(()),
        (false, true) => "its font is",
        (true, false) => "its tables are",
        (false, false) => "its font and its tables are",
    };
    Err(if retake {
        format!(
            "the build changed while the retake ran: {moved} not what was checked against the sources on disk, so the snapshot may not be of this tree's build; the accepted snapshot and the store are as they were; once the build is over, run `make review-accept ARGS='--apply --retake'` again"
        )
    } else {
        format!(
            "the build changed while the accept ran: {moved} not what the corpus shows, so the verdicts are not on it; the accepted snapshot and the store are as they were; run `make artifact-cycle`, which builds the corpus over the build as it is and keeps every verdict whose unit is still in it, and verdict what is new"
        )
    })
}

/// What the accept answers after a take that refused: a partial write when `current` names another snapshot than before, which the take installed, and otherwise the take's refusal.
fn take_failure(request: &Request, before: Option<&Current>, error: &str) -> Outcome {
    let now = snapshot::current(&request.home).ok();
    if let Some(Current::Snapshot(directory)) = &now {
        let name = file_name(directory);
        if before.and_then(current_name).as_deref() != Some(name.as_str()) {
            return Outcome::Partly(format!(
                "the take refused after it installed the snapshot {name}, which is current under {} ({error}); {} is not written and {} is as found; {}",
                request.home.display(),
                file_name(&request.pointer),
                file_name(&request.store),
                recovery(request, before, &name)
            ));
        }
    }
    Outcome::Refused(error.to_owned())
}

/// How an apply ended.
enum Outcome {
    Accepted(String),
    Partly(String),
    Refused(String),
}

/// The pointer's bytes for a snapshot, `snapshot.write_pointer`'s.
fn pointer_bytes(taken: &snapshot::Snapshot) -> Vec<u8> {
    let field = |key: &str| match taken.record.get(key) {
        Some(Raw::String(text)) => Json::str(text),
        _ => Json::Null,
    };
    let record = Json::Map(vec![
        ("format".into(), Json::str(POINTER_FORMAT)),
        ("snapshot_format".into(), field("format")),
        ("digest".into(), Json::str(taken.digest())),
        ("taken_at".into(), field("taken_at")),
        ("python".into(), field("python")),
    ]);
    let mut text = record.dumps(true, Some(2));
    text.push('\n');
    text.into_bytes()
}

/// Keeps the store's bytes as found and writes the empty store; the caller holds the store's lock.
fn clear_store(store: &Path, stamp: &str, raw: Option<&[u8]>, now: &str) -> Result<(), String> {
    if let Some(raw) = raw {
        let kept = store
            .parent()
            .unwrap_or_else(|| Path::new(""))
            .join(KEPT_STORE);
        if let Some(parent) = kept.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|error| format!("{}: {error}", parent.display()))?;
        }
        crate::atomic::write(
            &kept,
            &crate::atomic::staging_path(&kept, "", ".tmp"),
            &crate::gzip::pack(raw),
        )?;
    }
    verdict_store::write_store(store, stamp, &BTreeMap::new(), &BTreeMap::new(), now)
}

/// The apply's section, as the module docstring says; `say` takes each line as it is said.
fn apply(request: &Request, now: Option<&str>, say: &mut dyn FnMut(&str)) -> Outcome {
    let lock = store_lock::lock_path_for(&request.store);
    let _held = match store_lock::hold(&lock, &mut || say(&store_lock::announce_wait(&lock))) {
        Ok(held) => held,
        Err(error) => return Outcome::Refused(error),
    };
    let corpus = match read_corpus(&request.corpus) {
        Ok(corpus) => corpus,
        Err(error) => return Outcome::Refused(error),
    };
    let Some(Json::Str(stamp)) = corpus.stamp.clone() else {
        return Outcome::Refused(format!(
            "the corpus {} names no generated_at",
            request.corpus.display()
        ));
    };
    let named = match snapshot::current(&request.home) {
        Ok(named) => named,
        Err(error) => return Outcome::Refused(error),
    };
    let standing = match read_standing(&request.store, &corpus.human) {
        Ok(standing) => standing,
        Err(error) => return Outcome::Refused(error),
    };
    if request.retake {
        say(&span_line(&corpus, Some(&standing), &request.git));
    } else if let Some(refusal) = standing.refusal() {
        return Outcome::Refused(refusal);
    }
    for line in plan_lines(request, &corpus, Some(&standing), Some(&named)) {
        say(&line);
    }
    let take = request
        .take
        .as_ref()
        .expect("an apply's request holds its take");
    crate::lifeline::finish_after_commit();
    let shown = shown_build(&corpus.manifest);
    let build = request.checked.as_ref().unwrap_or(&shown);
    let taken =
        match snapshot::take_checked(take, &|staged| is_the_build(build, staged, request.retake)) {
            Ok(taken) => taken,
            Err(error) => return take_failure(request, Some(&named), &error),
        };
    let name = file_name(&taken.directory);
    let written = crate::atomic::write(
        &request.pointer,
        &crate::atomic::staging_path(&request.pointer, ".", ".partial"),
        &pointer_bytes(&taken),
    );
    if let Err(error) = written {
        return Outcome::Partly(format!(
            "the snapshot {name} is installed and current under {}, but {} is not written ({error}) and {} is as found; {}",
            request.home.display(),
            file_name(&request.pointer),
            file_name(&request.store),
            recovery(request, Some(&named), &name)
        ));
    }
    let now = now.map_or_else(snapshot::utc_now, str::to_owned);
    if let Err(error) = clear_store(&request.store, &stamp, standing.raw.as_deref(), &now) {
        return Outcome::Partly(format!(
            "the snapshot {name} is current under {} and {} names it, but {} is not emptied ({error}) and still holds the verdicts the accept took; `make review-accept ARGS='--apply --retake'` keeps it as found and empties it",
            request.home.display(),
            file_name(&request.pointer),
            file_name(&request.store)
        ));
    }
    Outcome::Accepted(taken.digest().to_owned())
}

/// What `accept-apply` was asked for: the request (`-` for standard input), the lifeline to watch, if any, and the time a write stamps, for the tests.
#[derive(Debug, PartialEq, Eq)]
pub struct CommandPlan<'a> {
    pub request: &'a str,
    pub lifeline: Option<&'a str>,
    pub now: Option<&'a str>,
}

/// Reads `accept-apply`'s arguments, returning `None` on a usage error: one positional, at most one `--lifeline=` naming a path and at most one `--now=` naming a time.
pub fn plan_command(rest: &[String]) -> Option<CommandPlan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut lifeline: Option<&str> = None;
    let mut now: Option<&str> = None;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--lifeline=") {
            if path.is_empty() || lifeline.replace(path).is_some() {
                return None;
            }
        } else if let Some(time) = argument.strip_prefix("--now=") {
            if time.is_empty() || now.replace(time).is_some() {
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
    Some(CommandPlan {
        request,
        lifeline,
        now,
    })
}

/// Runs the plan or the apply the request asks for and writes its answer, its lines on stderr as they come.
pub fn run(command: &CommandPlan<'_>) -> Result<(), String> {
    if let Some(path) = command.lifeline {
        crate::lifeline::watch(
            path,
            "accept-apply",
            "stopping with nothing written",
            "the take had installed the snapshot, so it writes the pointer and the store and answers before it ends",
        )?;
    }
    let text = crate::read_input(command.request)?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", command.request))?;
    if !request.apply {
        return crate::write_out(&format!("{}\n", plan(&request)?.dumps(true, None)));
    }
    let mut say = |line: &str| {
        use std::io::Write as _;
        let mut stderr = std::io::stderr().lock();
        let _ = writeln!(stderr, "{line}");
    };
    let (state, digest, message) = match apply(&request, command.now, &mut say) {
        Outcome::Refused(message) => return Err(message),
        Outcome::Accepted(digest) => ("accepted", Some(digest), None),
        Outcome::Partly(message) => ("partly-written", None, Some(message)),
    };
    let answer = Json::Map(vec![
        ("format".into(), Json::str(APPLY_FORMAT)),
        ("state".into(), Json::str(state)),
        ("digest".into(), Json::opt_str(digest)),
        ("message".into(), Json::opt_str(message)),
    ]);
    crate::write_out(&format!("{}\n", answer.dumps(true, None)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn standing(verdicts: &[(&str, Option<&str>)]) -> Standing {
        Standing {
            raw: Some(Vec::new()),
            verdicts: verdicts
                .iter()
                .map(|(unit, verdict)| ((*unit).to_owned(), verdict.map(str::to_owned)))
                .collect(),
        }
    }

    /// The verdicts' refusal counts each kind that stands between a unit and the accept; a store whose every human unit is approved, found fine or called identical refuses nothing.
    #[test]
    fn the_verdicts_refuse_as_python_words_it() {
        assert_eq!(
            standing(&[
                ("u-1", None),
                ("u-2", Some("skip")),
                ("u-3", Some("reject")),
                ("u-4", Some("reject")),
                ("u-5", Some("approve"))
            ])
            .refusal()
            .as_deref(),
            Some(
                "of the corpus's 5 human units, 1 blank, 1 skip, 2 reject: verdict every unit, approving, finding either fine or calling identical, before the accept, or fix what was rejected and run `make artifact-cycle` first"
            )
        );
        assert_eq!(
            standing(&[
                ("u-1", Some("approve")),
                ("u-2", Some("identical")),
                ("u-3", Some("banana"))
            ])
            .refusal(),
            None
        );
        assert_eq!(
            standing(&[
                ("u-1", None),
                ("u-2", Some("neither")),
                ("u-3", Some("approve"))
            ])
            .open(),
            2
        );
    }

    /// The pointer is written as `json.dumps(record, indent=2)` writes it.
    #[test]
    fn the_pointer_writes_as_python_writes_it() {
        let mut record = serde_json::Map::new();
        record.insert(
            "format".into(),
            Raw::String(snapshot::SNAPSHOT_FORMAT.into()),
        );
        record.insert("digest".into(), Raw::String("4".repeat(64)));
        record.insert(
            "taken_at".into(),
            Raw::String("2026-12-13T04:37:05Z".into()),
        );
        record.insert("python".into(), Raw::Null);
        let taken = snapshot::Snapshot {
            directory: PathBuf::from("/h/444444444444"),
            record,
        };
        assert_eq!(
            String::from_utf8(pointer_bytes(&taken)).unwrap(),
            format!(
                "{{\n  \"format\": \"ams-review-snapshot-pointer/1\",\n  \"snapshot_format\": \"ams-review-snapshot/7\",\n  \"digest\": \"{}\",\n  \"taken_at\": \"2026-12-13T04:37:05Z\",\n  \"python\": null\n}}\n",
                "4".repeat(64)
            )
        );
    }
}
