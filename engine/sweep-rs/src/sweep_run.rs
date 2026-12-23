//! The sweep driver, `ams-sweep sweep-run <request> [--lifeline=<path>] [--plan]`: everything around the `sweep-font` units ([`crate::sweep`]) of gate:conform's per-edit sweep (`run_build_gates.run_font_conformance`) and of `make conform-deep` in both its modes (`deep_sweep.run_sweep`, `run_targeted`). It cuts the units, runs them `jobs` at a time, each one `sweep-font` process of this executable, merges their results per configuration and across, checks the text counts, writes the summary and answers the summary and the peaks. It exits 0 for a run whose units diverged as for a clean one: only the answer's `summary.pass` says whether the font passed. `engine/tools/sweep_run_exec.py` writes the request and reads the answer, and `tests/sweep_run.rs` holds whole runs over the mini build to goldens.
//!
//! **The request**, one JSON object read from a file or from standard input for `-`, with exactly these fields: `format` ([`REQUEST_FORMAT`]); `driver`, `conform` for gate:conform's sweep or `deep` for `make conform-deep`'s, which names the sweep in the count check's message and allows the deep sweep's fields; `spec`, the `ams-spec/1` dump every unit reads; `facts`, the facts file `ams-build sweep-facts` wrote for the font, whose `alphabet` the units are cut over; `font`, the font's path as the summary's `font` writes it; `summary`, where the summary is written; `jobs`, at least one; `memo_windows`, null or the window ceiling each walk releases its memos at; `settlement_flags`, the flags `kernel_exec.settlement_flags` writes, each passed to every unit; `report_seconds`, null or the interval of the deep sweep's progress report ([`crate::sweep_report`]); `relink_lock`, the relink lock `sweep_binary.LOCK_PATH` names, held shared around each unit's spawn as `sweep_binary.spawn` holds it, never across a wait; `unit_program`, null for this executable or another program each unit runs, which takes `sweep-font`'s arguments and answers as it does (the tests' stand-ins); `configs`, the configurations the sweep covers in `conform.swept_configs` order, settlement, overlay, cosmetic and combined, each `{name, roster, features, settle_features, cosmetic, overlay}`: its name, the roster it is listed in (`settlement`, `overlay`, `cosmetic` or `combined`), its features and its settlement features as `sweep_run_exec.settle_features` gives them, sorted, and whether it is a cosmetic configuration (its features differ from its settlement features) and whether the isolated overlay is active under it, which decide its units' arguments ([`unit_arguments`]); `overlay_max_length`, `cosmetic_max_length` and `combined_max_length`, `conform`'s constants; and `texts`, the mode: `{"kind": "exhaustive", "max_length": N, "triggers": {config: [[code point, …], …]}}`, every text up to `N` symbols, a settlement or combined configuration listed in `triggers` shaping only the texts that hold a letter of each of its groups, and a combined configuration no text longer than `combined_max_length`, or, for `deep` alone, `{"kind": "targeted", "build": <directory>, "unit_texts": N}`, the `settle:bk1-la4` rules' texts read from the settlement tables' heads in `build` and cut into units of at least `N` texts ([`crate::sweep_targeted`]), with `"every_set": true` beside them where the build ships the table for every combination of the stylistic sets, whose rules alone then give the texts, to the combined configurations too. `conform` takes no triggers but a combined configuration's, no window ceiling and no report.
//!
//! **The units** are [`sweep_units`]' for the exhaustive mode: each overlay configuration whole, then each cosmetic configuration whole, then one unit per settlement configuration and symbol, of the texts that end in that symbol, and each combined configuration whole, largest first and otherwise in configuration and then alphabet order; and [`crate::sweep_targeted`]'s for the targeted mode. A unit's arguments are [`unit_arguments`]', with `--progress` and, last, `--lifeline=` naming the read end of the units' lifeline ([`crate::sweep_proc::UnitLifeline`]); a cosmetic configuration given a last symbol, triggers or texts, and an overlay configuration given triggers or texts, are refused before any unit starts. A targeted unit's texts are spelled on its thread and written to its standard input.
//!
//! **The run** keeps `jobs` units running, no more than there are units, starting them in unit order, each on a thread of its own that takes the relink lock shared (giving up once the run stops), spawns the unit under a lock of its own ([`SPAWN`], since on macOS a spawn on another thread can otherwise take this unit's pipe ends with it), lets the locks go, reads the unit's `[p] shaped <count>` lines from its stderr as they come, keeps any other line as its error, the first and the last [`ERROR_LINES_KEPT`] of them each cut at [`ERROR_LINE_BYTES`], reads its answer up to [`ANSWER_CEILING`], waits for it to exit without reaping it (`waitid` with `WNOWAIT`), reads its peak footprint, and only then reaps it, under the lock every kill is sent under, so no kill reaches a pid after its reap ([`crate::sweep_proc`]); a wait that fails forgets the pid under that lock too, so no kill reaches a pid that may no longer be the driver's. No thread waits on a child or on another thread while it holds any of these locks. The driver gives SIGCHLD its default disposition before it starts a unit ([`crate::sweep_proc::default_child_signal`]), so a parent that ignores it cannot have the units reaped behind the driver's back. A panic on a unit's thread is caught there and ends the unit as a failure, which ends the run as every failure does (the crate unwinds on a panic), and the driver's panic messages go to stderr as its error lines. A `[progress] <k>/<n> units` line follows each unit's finish on stderr, and with `report_seconds` the deep sweep's report is printed on stderr at each interval a reading reaches, the slots read every [`SAMPLE_SECONDS`] and at each finish; both are lines of `console`'s protocol, which the caller passes on as they arrive. A unit's peak is its peak footprint, or its resident peak where the footprint cannot be read, and each configuration's highest unit peak is answered.
//!
//! **Stops.** When a unit fails, every unit's process is killed, the units still queued never start, and once every unit's thread has reaped its process the run exits 1 with the unit's failure, `the sweep binary exited <status> on sweep-font: ` and the unit's error lines, a process a signal ended exiting with the negative signal number, after the unit it names. A failure is held for [`STOP_GRACE`] first, so a stop signal that reached the whole process group, and the units with it, ends the run as a stop. SIGINT, SIGTERM and SIGHUP, which are blocked in every thread before any starts and taken on a thread of their own ([`crate::stop_signal`]), kill every unit's process the same way and end the run with 128 plus the signal's number, as `make conform-deep` exits when stopped; a closed `--lifeline` ([`crate::lifeline`]) ends it with [`crate::lifeline::EXIT`]. The stops are taken from before the request is read, and the request is read on a thread of its own, so a stop while the run waits for its request, its standard input still open, ends the run at once. A step that fails yields to a stop taken before it, and to a lifeline that has hung up though its watcher has not yet taken that stop ([`Gate::behind`]): a caller that stops closes its lifeline before the request's standard input, so a request it cut short ends the run as the lifeline's stop, not as a request that does not read. **The publication rule.** Each stop is taken under one lock with the summary's write ([`Gate`]), and that write is the run's publication: a stop taken before it ends the run with the stop's status and writes no summary, however far the run had got, its units all reaped and merged included; once the write begins no stop is taken, so a run whose summary is written goes on to its answer and exits 0 whatever stop arrives after, or 1 when its answer cannot be written, as when its caller is gone. `--plan` publishes its answer under the same rule. The first stop signal taken is the one reported: the signals' thread waits for them from the start, so one that arrives while it waits is taken alone, but two that are both pending before it takes one, as two sent together are, are taken in the kernel's order, not in the order they came, since the kernel keeps pending signals as a set and `sigwait` says nothing of their order. A stop kills the units and waits for each unit's thread, which ends at its unit's end of file on stdout and stderr, so a unit whose own children held those pipes open would hold the stop up until they ended; `sweep-font` starts none. The driver killed outright cannot kill its units, and each then ends by its own lifeline, the units' lifeline whose write end only the driver held.
//!
//! **The merge.** Once every unit has returned, each configuration's units merge in unit order ([`merge_unit_results`]): sequences and shaping runs summed, every sum of counts checked, a sum past what a count holds failing the run with the unit and the field it names, the divergence counts summed by kind in the order of each kind's earliest first appearance, the exemplars ordered by their text's length and rank, stably, and the first [`EXEMPLAR_LIMIT`] kept, the modes merged and sorted. Each configuration's sequences must be every text of its lengths, or of them every one that holds a letter of each of its trigger groups, or every text planned for it, or the run exits 1 naming the sweep and the configuration before anything is written. The configurations then merge in the request's order ([`merge_conformance_results`]), the targeted mode's sequences summed, and the summary is written at `summary` in `json.dumps(indent=2)` form, kept when the file already holds those bytes, and what the write did counted on the artifact cycle's counts file for its pass as `output_sink` counts a write ([`count_output`]); a count past `i64::MAX`, which the summary's integers do not reach, fails the run before anything is written, never clamped. So the summary and its exemplars do not depend on the width or on the order the units finish in.
//!
//! **The answer**, one JSON line on stdout: `format` ([`ANSWER_FORMAT`]); `summary`, the dict `run_font_conformance` returns; `sequences_by_config`; `results`, each configuration's merged result ([`ConfigResult`]'s fields); `peaks`, each configuration's highest unit peak, in the request's order; `driver_peak`, this process's own peak footprint and resident peak, `{"footprint": …, "resident": …}`; `units` and `width`; and `targeted`, null or each settlement configuration's `{rules, guards, texts}`. With `--plan` nothing runs: the stops are taken as a run takes them, from before the request is read, and the first ends the process at once with a run's status and a last line that says nothing was planned; the answer ([`PLAN_FORMAT`]) is the plan: the width, each unit's configuration, last symbol, text count, trigger groups, `sweep-font` arguments less the lifeline, and for a targeted unit the SHA-256 of its standard input, and each configuration's text count.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fmt::Write as _;
use std::fs::File;
use std::io::{BufRead as _, BufReader, Read, Write as _};
use std::path::{Path, PathBuf};
use std::process::{ExitCode, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use ams_kernel::emit::json_string;
use serde_json::{Map, Value};

use crate::pyform::Json;
use crate::sweep_proc::{self, UnitLifeline};
use crate::sweep_report::{self, Kind, Progress, Reports};
use crate::sweep_targeted;

/// The request's `format`.
pub const REQUEST_FORMAT: &str = "ams-sweep-run-request/2";

/// The answer's `format`.
pub const ANSWER_FORMAT: &str = "ams-sweep-run/1";

/// The plan's `format`.
pub const PLAN_FORMAT: &str = "ams-sweep-run-plan/2";

/// How often the slots are read between finishes while a report is due.
pub const SAMPLE_SECONDS: f64 = 5.0;

/// How long a failed unit is held before the run fails, for a stop signal that reached its process too.
pub const STOP_GRACE: Duration = Duration::from_millis(500);

/// How long a unit's thread waits between tries of the relink lock while a build holds it.
const RELINK_POLL: Duration = Duration::from_millis(50);

/// How many divergences a merged result keeps in full.
pub const EXEMPLAR_LIMIT: usize = crate::sweep::EXEMPLAR_LIMIT;

/// What `sweep-font --progress` writes before its count.
const PROGRESS_PREFIX: &str = "[p] shaped ";

/// The most a unit's answer on stdout may hold: a real answer, its counts and at most [`EXEMPLAR_LIMIT`] exemplars, holds kilobytes. A unit that writes more is read to its end, the rest left unkept, and fails the run.
pub const ANSWER_CEILING: usize = 16 << 20;

/// How many of a unit's stderr lines that are not progress lines are kept from its start and from its end; the lines between are counted and left out of its failure's message.
pub const ERROR_LINES_KEPT: usize = 64;

/// The most bytes of one stderr line a unit's failure keeps; the rest of the line is counted and left out.
pub const ERROR_LINE_BYTES: usize = 4096;

/// Held across every unit's spawn, so no two spawns of the pool overlap. On macOS the standard library makes each child's pipes with `pipe` and then marks them close-on-exec with `fcntl`, and a `posix_spawn` on another thread between the two would give its child the other unit's pipe ends: the driver would then see no end of file on that unit's stdout or stderr until the other child exits, or for a targeted unit its standard input would stay open, so a finished unit would hold its slot. The relink lock is shared, so it serializes nothing. Only the spawn is held under this lock, never a wait on a child.
pub(crate) static SPAWN: Mutex<()> = Mutex::new(());

/// The two settlement flags `kernel_exec.settlement_flags` writes.
const SETTLEMENT_FLAGS: [&str; 2] = ["--candidacy-prospect", "--follower-prefer-slots-off"];

/// The command line: the request, the lifeline, and whether to answer the plan alone.
pub struct Command<'a> {
    request: &'a str,
    lifeline: Option<&'a str>,
    plan: bool,
}

/// Reads `sweep-run`'s arguments, `None` on a usage error: one request, at most one non-empty `--lifeline=`, and `--plan`.
pub fn plan_command(rest: &[String]) -> Option<Command<'_>> {
    let mut request = None;
    let mut lifeline = None;
    let mut plan = false;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--lifeline=") {
            if path.is_empty() || lifeline.replace(path).is_some() {
                return None;
            }
        } else if argument == "--plan" && !plan {
            plan = true;
        } else if argument.starts_with("--")
            || argument.is_empty()
            || request.replace(argument.as_str()).is_some()
        {
            return None;
        }
    }
    Some(Command {
        request: request?,
        lifeline,
        plan,
    })
}

// ---------------------------------------------------------------- the request

/// Which sweep the run is: gate:conform's or `make conform-deep`'s.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Driver {
    Conform,
    Deep,
}

impl Driver {
    /// The name the count check's message gives the sweep.
    fn label(self) -> &'static str {
        match self {
            Self::Conform => "conformance sweep",
            Self::Deep => "deep sweep",
        }
    }
}

/// The roster a configuration is listed in.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Roster {
    Settlement,
    Overlay,
    Cosmetic,
    /// The stylistic sets no settlement configuration turns on together (`conform.combined_configs`), each settled as a settlement configuration is and swept whole.
    Combined,
}

/// One configuration, as the request gives it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    pub name: String,
    pub roster: Roster,
    pub features: Vec<String>,
    pub settle_features: Vec<String>,
    pub cosmetic: bool,
    pub overlay: bool,
}

/// The letters a configuration's texts must hold, by its index in the request: a letter of each group.
pub type Triggers = [(usize, Vec<Vec<u32>>)];

/// The most trigger groups a configuration may carry, one bit of a [`texts_holding`] state each.
const TRIGGER_GROUPS: usize = 64;

/// The mode.
#[derive(Clone, Debug, PartialEq)]
pub enum Texts {
    Exhaustive {
        max_length: usize,
        triggers: Vec<(usize, Vec<Vec<u32>>)>,
    },
    Targeted {
        build: PathBuf,
        every_set: bool,
        unit_texts: u64,
    },
}

/// A request, read as the module docstring says.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub driver: Driver,
    pub spec: String,
    pub facts: String,
    pub font: String,
    pub summary: PathBuf,
    pub jobs: usize,
    pub memo_windows: Option<u64>,
    pub settlement_flags: Vec<String>,
    pub report_seconds: Option<f64>,
    pub relink_lock: PathBuf,
    pub unit_program: Option<PathBuf>,
    pub configs: Vec<Config>,
    pub overlay_max_length: usize,
    pub cosmetic_max_length: usize,
    pub combined_max_length: usize,
    pub texts: Texts,
}

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "driver",
    "spec",
    "facts",
    "font",
    "summary",
    "jobs",
    "memo_windows",
    "settlement_flags",
    "report_seconds",
    "relink_lock",
    "unit_program",
    "configs",
    "overlay_max_length",
    "cosmetic_max_length",
    "combined_max_length",
    "texts",
];

const CONFIG_FIELDS: &[&str] = &[
    "name",
    "roster",
    "features",
    "settle_features",
    "cosmetic",
    "overlay",
];

/// An object with exactly `fields`.
fn record<'v>(
    value: &'v Value,
    what: &str,
    fields: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(object) = value else {
        return Err(format!("{what} is not an object"));
    };
    if let Some(stray) = object.keys().find(|key| !fields.contains(&key.as_str())) {
        return Err(format!(
            "{what} holds the field {stray:?}, which it does not take"
        ));
    }
    if let Some(missing) = fields.iter().find(|field| !object.contains_key(**field)) {
        return Err(format!("{what} has no {missing:?}"));
    }
    Ok(object)
}

fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .filter(|text| !text.is_empty())
        .ok_or_else(|| format!("{what} is not a non-empty string"))
}

fn count(value: &Value, what: &str) -> Result<u64, String> {
    value
        .as_u64()
        .filter(|count| *count >= 1)
        .ok_or_else(|| format!("{what} is not a count of at least one"))
}

fn small_count(value: &Value, what: &str) -> Result<usize, String> {
    usize::try_from(count(value, what)?).map_err(|_| format!("{what} is too large"))
}

fn names(value: &Value, what: &str) -> Result<Vec<String>, String> {
    let list = value
        .as_array()
        .ok_or_else(|| format!("{what} is not a list"))?;
    let mut found: Vec<String> = list
        .iter()
        .map(|name| text(name, what).map(str::to_owned))
        .collect::<Result<_, _>>()?;
    let given = found.clone();
    found.sort();
    found.dedup();
    if found != given {
        return Err(format!("{what} is not sorted and distinct"));
    }
    Ok(found)
}

fn flag(value: &Value, what: &str) -> Result<bool, String> {
    value
        .as_bool()
        .ok_or_else(|| format!("{what} is not true or false"))
}

/// One trigger group of `config`'s, its letters sorted and distinct: a list of at least one code point.
fn trigger_group(group: &Value, config: &str) -> Result<Vec<u32>, String> {
    let mut points: Vec<u32> = group
        .as_array()
        .filter(|points| !points.is_empty())
        .ok_or_else(|| {
            format!("texts.triggers.{config} holds {group}, which is no list of letters")
        })?
        .iter()
        .map(|point| {
            point
                .as_u64()
                .and_then(|point| u32::try_from(point).ok())
                .filter(|point| char::from_u32(*point).is_some())
                .ok_or_else(|| {
                    format!("texts.triggers.{config} holds {point}, which is no code point")
                })
        })
        .collect::<Result<_, _>>()?;
    points.sort_unstable();
    points.dedup();
    Ok(points)
}

/// Reads a request's text, as the module docstring says.
pub fn parse_request(source: &str) -> Result<Request, String> {
    let value: Value = serde_json::from_str(source)
        .map_err(|error| format!("the request is not JSON: {error}"))?;
    let request = record(&value, "the request", REQUEST_FIELDS)?;
    if request["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!("the request is not an {REQUEST_FORMAT} request"));
    }
    let driver = match request["driver"].as_str() {
        Some("conform") => Driver::Conform,
        Some("deep") => Driver::Deep,
        _ => return Err("the request's driver is neither conform nor deep".to_owned()),
    };
    let optional_count = |key: &str| -> Result<Option<u64>, String> {
        match &request[key] {
            Value::Null => Ok(None),
            value => count(value, key).map(Some),
        }
    };
    let memo_windows = optional_count("memo_windows")?;
    let settlement_flags: Vec<String> = request["settlement_flags"]
        .as_array()
        .ok_or("settlement_flags is not a list")?
        .iter()
        .map(|flag| {
            flag.as_str()
                .filter(|flag| SETTLEMENT_FLAGS.contains(flag))
                .map(str::to_owned)
                .ok_or_else(|| {
                    format!("settlement_flags holds {flag}, which is no settlement flag")
                })
        })
        .collect::<Result<_, _>>()?;
    if settlement_flags.iter().collect::<HashSet<_>>().len() != settlement_flags.len() {
        return Err("settlement_flags holds a flag twice".to_owned());
    }
    let report_seconds = match &request["report_seconds"] {
        Value::Null => None,
        value => Some(
            value
                .as_f64()
                .filter(|seconds| seconds.is_finite() && *seconds > 0.0)
                .ok_or("report_seconds is not a positive number of seconds")?,
        ),
    };
    let unit_program = match &request["unit_program"] {
        Value::Null => None,
        value => Some(PathBuf::from(text(value, "unit_program")?)),
    };
    let mut configs: Vec<Config> = Vec::new();
    for (at, entry) in request["configs"]
        .as_array()
        .ok_or("configs is not a list")?
        .iter()
        .enumerate()
    {
        let what = format!("configs[{at}]");
        let config = record(entry, &what, CONFIG_FIELDS)?;
        let name = text(&config["name"], &format!("{what}.name"))?.to_owned();
        if configs.iter().any(|seen| seen.name == name) {
            return Err(format!("configs lists {name} twice"));
        }
        let roster = match config["roster"].as_str() {
            Some("settlement") => Roster::Settlement,
            Some("overlay") => Roster::Overlay,
            Some("cosmetic") => Roster::Cosmetic,
            Some("combined") => Roster::Combined,
            _ => {
                return Err(format!(
                    "{what}.roster is not settlement, overlay, cosmetic or combined"
                ));
            }
        };
        if configs.last().is_some_and(|last| last.roster > roster) {
            return Err(format!(
                "configs lists {name} after a configuration of a later roster"
            ));
        }
        configs.push(Config {
            name,
            roster,
            features: names(&config["features"], &format!("{what}.features"))?,
            settle_features: names(
                &config["settle_features"],
                &format!("{what}.settle_features"),
            )?,
            cosmetic: flag(&config["cosmetic"], &format!("{what}.cosmetic"))?,
            overlay: flag(&config["overlay"], &format!("{what}.overlay"))?,
        });
    }
    if configs.is_empty() {
        return Err("configs lists no configuration".to_owned());
    }
    let mode = &request["texts"];
    let texts = match mode.get("kind").and_then(Value::as_str) {
        Some("exhaustive") => {
            let mode = record(mode, "texts", &["kind", "max_length", "triggers"])?;
            let Value::Object(given) = &mode["triggers"] else {
                return Err("texts.triggers is not an object".to_owned());
            };
            let mut triggers = Vec::new();
            for (name, letters) in given {
                let Some(config) = configs.iter().position(|config| {
                    config.name == *name
                        && matches!(config.roster, Roster::Settlement | Roster::Combined)
                }) else {
                    return Err(format!(
                        "texts.triggers names {name}, which is no settlement or combined configuration"
                    ));
                };
                let groups = letters
                    .as_array()
                    .ok_or_else(|| format!("texts.triggers.{name} is not a list"))?
                    .iter()
                    .map(|group| trigger_group(group, name))
                    .collect::<Result<Vec<_>, _>>()?;
                if groups.is_empty() || groups.len() > TRIGGER_GROUPS {
                    return Err(format!(
                        "texts.triggers.{name} holds {} groups, not 1 to {TRIGGER_GROUPS}",
                        groups.len()
                    ));
                }
                triggers.push((config, groups));
            }
            Texts::Exhaustive {
                max_length: small_count(&mode["max_length"], "texts.max_length")?,
                triggers,
            }
        }
        Some("targeted") => {
            let mut fields = vec!["kind", "build", "unit_texts"];
            let every_set = mode.get("every_set");
            if every_set.is_some() {
                fields.push("every_set");
            }
            if every_set.is_some_and(|asked| *asked != Value::Bool(true)) {
                return Err("texts.every_set is there and is not true".to_owned());
            }
            let mode = record(mode, "texts", &fields)?;
            Texts::Targeted {
                every_set: every_set.is_some(),
                build: PathBuf::from(text(&mode["build"], "texts.build")?),
                unit_texts: count(&mode["unit_texts"], "texts.unit_texts")?,
            }
        }
        _ => return Err("texts is neither an exhaustive nor a targeted mode".to_owned()),
    };
    if driver == Driver::Conform {
        let simple = match &texts {
            Texts::Exhaustive { triggers, .. } => triggers
                .iter()
                .all(|(config, _)| configs[*config].roster == Roster::Combined),
            Texts::Targeted { .. } => false,
        };
        if !simple || memo_windows.is_some() || report_seconds.is_some() {
            return Err(
                "the conform driver sweeps every text of a settlement configuration, with no triggers, window ceiling or report"
                    .to_owned(),
            );
        }
    }
    Ok(Request {
        driver,
        spec: text(&request["spec"], "spec")?.to_owned(),
        facts: text(&request["facts"], "facts")?.to_owned(),
        font: text(&request["font"], "font")?.to_owned(),
        summary: PathBuf::from(text(&request["summary"], "summary")?),
        jobs: small_count(&request["jobs"], "jobs")?,
        memo_windows,
        settlement_flags,
        report_seconds,
        relink_lock: PathBuf::from(text(&request["relink_lock"], "relink_lock")?),
        unit_program,
        configs,
        overlay_max_length: small_count(&request["overlay_max_length"], "overlay_max_length")?,
        cosmetic_max_length: small_count(&request["cosmetic_max_length"], "cosmetic_max_length")?,
        combined_max_length: small_count(&request["combined_max_length"], "combined_max_length")?,
        texts,
    })
}

/// The facts file's alphabet, its code points in order, the file read as it streams and only its `format` and `alphabet` kept.
pub fn read_alphabet(path: &str) -> Result<Vec<u32>, String> {
    let source = crate::read_input(path)?;
    let mut reader = serde_json::Deserializer::from_str(&source);
    let read = serde::Deserializer::deserialize_map(&mut reader, facts::FactsVisitor)
        .and_then(|read| reader.end().map(|()| read))
        .map_err(|error| format!("{path}: the facts do not read: {error}"))?;
    if read.format.as_deref() != Some(crate::sweep::FACTS_FORMAT) {
        return Err(format!(
            "{path}: the facts are not {:?}",
            crate::sweep::FACTS_FORMAT
        ));
    }
    let alphabet = read
        .alphabet
        .ok_or_else(|| format!("{path}: the facts have no alphabet"))?;
    if alphabet.is_empty() || alphabet.iter().collect::<HashSet<_>>().len() != alphabet.len() {
        return Err(format!(
            "{path}: the facts' alphabet is empty or names a symbol twice"
        ));
    }
    Ok(alphabet)
}

mod facts {
    use std::fmt;

    use serde::de::{self, IgnoredAny, MapAccess, Visitor};

    #[derive(Default)]
    pub struct Read {
        pub format: Option<String>,
        pub alphabet: Option<Vec<u32>>,
    }

    pub struct FactsVisitor;

    impl<'de> Visitor<'de> for FactsVisitor {
        type Value = Read;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Read, A::Error> {
            let mut read = Read::default();
            while let Some(key) = map.next_key::<String>()? {
                match key.as_str() {
                    "format" => read.format = Some(map.next_value()?),
                    "alphabet" => {
                        let points: Vec<u32> = map.next_value()?;
                        if points.iter().any(|point| char::from_u32(*point).is_none()) {
                            return Err(de::Error::custom("the alphabet holds no code point"));
                        }
                        read.alphabet = Some(points);
                    }
                    _ => {
                        map.next_value::<IgnoredAny>()?;
                    }
                }
            }
            Ok(read)
        }
    }
}

// ---------------------------------------------------------------- the units

/// One unit: its configuration (an index into the request's), its last symbol, its count of texts, its trigger groups, and for a targeted unit its run of bases.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Unit {
    pub config: usize,
    pub last: Option<u32>,
    pub texts: u64,
    pub triggers: Vec<Vec<u32>>,
    pub listed: Option<sweep_targeted::Slice>,
}

/// How many texts of `lengths` symbols over `alphabet` hold a letter of each of `groups`, every text when there is none, or `None` past a `u64`. The texts of each length are counted by which groups they have a letter of, one bit a group, and adding a symbol to a text adds the bits of the groups that hold the symbol.
fn texts_holding(
    alphabet: &[u32],
    groups: &[Vec<u32>],
    lengths: std::ops::RangeInclusive<usize>,
) -> Option<u64> {
    let whole = groups
        .iter()
        .enumerate()
        .fold(0u64, |bits, (at, _)| bits | 1 << at);
    let mut symbols: BTreeMap<u64, u64> = BTreeMap::new();
    for symbol in alphabet {
        let held = groups
            .iter()
            .enumerate()
            .filter(|(_, group)| group.contains(symbol))
            .fold(0u64, |bits, (at, _)| bits | 1 << at);
        *symbols.entry(held).or_default() += 1;
    }
    let mut texts = BTreeMap::from([(0u64, 1u64)]);
    let mut total = 0u64;
    for length in 0..=*lengths.end() {
        if length > 0 {
            let mut longer: BTreeMap<u64, u64> = BTreeMap::new();
            for (held, count) in &texts {
                for (added, choices) in &symbols {
                    let entry = longer.entry(held | added).or_default();
                    *entry = entry.checked_add(count.checked_mul(*choices)?)?;
                }
            }
            texts = longer;
        }
        if lengths.contains(&length) {
            total = total.checked_add(texts.get(&whole).copied().unwrap_or(0))?;
        }
    }
    Some(total)
}

/// The most symbols a text of a unit of `roster` holds in an exhaustive sweep up to `max_length`.
fn longest(request: &Request, roster: Roster, max_length: usize) -> usize {
    match roster {
        Roster::Overlay => request.overlay_max_length,
        Roster::Cosmetic => request.cosmetic_max_length,
        Roster::Settlement => max_length,
        Roster::Combined => max_length.min(request.combined_max_length),
    }
}

fn too_many() -> String {
    "the sweep's texts are more than a count holds".to_owned()
}

/// The trigger groups `config` carries, none when it carries none.
fn triggers_of(triggers: &Triggers, config: usize) -> &[Vec<u32>] {
    triggers
        .iter()
        .find(|(at, _)| *at == config)
        .map_or(&[], |(_, groups)| groups.as_slice())
}

/// The exhaustive mode's units, as the module docstring says.
pub fn sweep_units(
    request: &Request,
    alphabet: &[u32],
    max_length: usize,
    triggers: &Triggers,
) -> Result<Vec<Unit>, String> {
    let whole = |at: usize, config: &Config| -> Result<Unit, String> {
        let groups = triggers_of(triggers, at);
        let longest = longest(request, config.roster, max_length);
        Ok(Unit {
            config: at,
            last: None,
            texts: texts_holding(alphabet, groups, 1..=longest).ok_or_else(too_many)?,
            triggers: groups.to_vec(),
            listed: None,
        })
    };
    let mut units = Vec::new();
    let mut settling = Vec::new();
    for (at, config) in request.configs.iter().enumerate() {
        match config.roster {
            Roster::Overlay | Roster::Cosmetic => units.push(whole(at, config)?),
            Roster::Combined => settling.push(whole(at, config)?),
            Roster::Settlement => {
                let groups = triggers_of(triggers, at);
                for symbol in alphabet {
                    let before: Vec<Vec<u32>> = groups
                        .iter()
                        .filter(|group| !group.contains(symbol))
                        .cloned()
                        .collect();
                    settling.push(Unit {
                        config: at,
                        last: Some(*symbol),
                        texts: texts_holding(alphabet, &before, 0..=max_length - 1)
                            .ok_or_else(too_many)?,
                        triggers: groups.to_vec(),
                        listed: None,
                    });
                }
            }
        }
    }
    settling.sort_by_key(|unit| std::cmp::Reverse(unit.texts));
    units.extend(settling);
    Ok(units)
}

/// How many texts each configuration's units shape between them: every text of its lengths, or of them every one that holds a letter of each of its trigger groups.
pub fn config_texts(
    request: &Request,
    alphabet: &[u32],
    max_length: usize,
    triggers: &Triggers,
) -> Result<Vec<u64>, String> {
    request
        .configs
        .iter()
        .enumerate()
        .map(|(at, config)| {
            let longest = longest(request, config.roster, max_length);
            texts_holding(alphabet, triggers_of(triggers, at), 1..=longest).ok_or_else(too_many)
        })
        .collect()
}

/// `U+XXXX`.
fn codepoint(point: u32) -> String {
    format!("U+{point:04X}")
}

/// A unit's `sweep-font` arguments less the lifeline: a cosmetic configuration's at its own maximum length, the overlay's at its own and a combined configuration's at its own where the sweep goes deeper, one `--triggers=` a trigger group, refusing a cosmetic configuration a last symbol, triggers or texts and the overlay triggers or texts.
pub fn unit_arguments(request: &Request, unit: &Unit) -> Result<Vec<String>, String> {
    let config = &request.configs[unit.config];
    let listed = unit.listed.is_some();
    let mut max_length = match &request.texts {
        Texts::Exhaustive { max_length, .. } => Some(longest(request, config.roster, *max_length)),
        Texts::Targeted { .. } => None,
    };
    let mut settle_features = config.settle_features.as_slice();
    let mut memo_windows = request.memo_windows;
    if config.cosmetic {
        if listed || unit.last.is_some() || !unit.triggers.is_empty() {
            return Err(format!(
                "{} is a cosmetic configuration, swept whole to its own maximum length: give it no texts, last or triggers",
                config.name
            ));
        }
        max_length = Some(request.cosmetic_max_length);
    }
    if config.overlay {
        if listed || !unit.triggers.is_empty() {
            return Err(format!(
                "{} is an overlay configuration, which sweeps every text to its own maximum length: give it no texts or triggers",
                config.name
            ));
        }
        max_length = Some(request.overlay_max_length);
        settle_features = &[];
        memo_windows = None;
    }
    let mut arguments = vec![
        "sweep-font".to_owned(),
        request.spec.clone(),
        request.facts.clone(),
        request.font.clone(),
        match (listed, max_length) {
            (false, Some(max_length)) => format!("--max-length={max_length}"),
            _ => "--texts=-".to_owned(),
        },
        format!("--config={}", config.name),
    ];
    if let Some(last) = unit.last {
        arguments.push(format!("--last={}", codepoint(last)));
    }
    if !config.features.is_empty() {
        arguments.push(format!("--features={}", config.features.join(",")));
    }
    if !settle_features.is_empty() {
        arguments.push(format!("--settle-features={}", settle_features.join(",")));
    }
    for group in &unit.triggers {
        let letters: Vec<String> = group.iter().map(|point| codepoint(*point)).collect();
        arguments.push(format!("--triggers={}", letters.join(",")));
    }
    if let Some(memo_windows) = memo_windows {
        arguments.push(format!("--memo-windows={memo_windows}"));
    }
    arguments.extend(request.settlement_flags.iter().cloned());
    arguments.push("--progress".to_owned());
    Ok(arguments)
}

/// What a unit is, for a message that names it.
fn describe(request: &Request, units: &[Unit], slot: usize) -> String {
    let unit = &units[slot];
    let config = &request.configs[unit.config].name;
    let what = match (unit.last, unit.listed) {
        (Some(last), _) => format!("the texts that end in {}", codepoint(last)),
        (None, Some(slice)) => format!("a list of {} texts", slice.texts),
        (None, None) if !unit.triggers.is_empty() => {
            "the texts that hold a letter of each of its trigger groups".to_owned()
        }
        (None, None) => "swept whole".to_owned(),
    };
    format!("unit {} of {} ({config}, {what})", slot + 1, units.len())
}

/// The work a request asks for: its units, its alphabet and, for the targeted mode, the plan their texts come from.
pub struct Work {
    pub units: Vec<Unit>,
    pub alphabet: Vec<u32>,
    pub targeted: Option<Arc<sweep_targeted::Plan>>,
    pub arguments: Vec<Vec<String>>,
}

/// Cuts a request's units and builds each unit's arguments, refusing what [`unit_arguments`] refuses before any unit starts.
pub fn cut(request: &Request, stopped: &AtomicBool) -> Result<Work, String> {
    let alphabet = read_alphabet(&request.facts)?;
    let (units, targeted) = match &request.texts {
        Texts::Exhaustive {
            max_length,
            triggers,
        } => (
            sweep_units(request, &alphabet, *max_length, triggers)?,
            None,
        ),
        Texts::Targeted {
            build,
            every_set,
            unit_texts,
        } => {
            let covered: Vec<(usize, String)> = request
                .configs
                .iter()
                .enumerate()
                .filter(|(_, config)| {
                    config.roster == Roster::Settlement
                        || (*every_set && config.roster == Roster::Combined)
                })
                .map(|(at, config)| (at, config.name.clone()))
                .collect();
            let names: Vec<String> = covered.iter().map(|(_, name)| name.clone()).collect();
            let plan = sweep_targeted::plan(
                build,
                &names,
                *every_set,
                &alphabet,
                &request.spec,
                *unit_texts,
                stopped,
            )?;
            let units = plan
                .slices
                .iter()
                .map(|slice| Unit {
                    config: covered[slice.config].0,
                    last: None,
                    texts: slice.texts,
                    triggers: Vec::new(),
                    listed: Some(*slice),
                })
                .collect();
            (units, Some(Arc::new(plan)))
        }
    };
    let arguments = units
        .iter()
        .map(|unit| unit_arguments(request, unit))
        .collect::<Result<_, _>>()?;
    Ok(Work {
        units,
        alphabet,
        targeted,
        arguments,
    })
}

// ---------------------------------------------------------------- one unit's result and the merges

/// A kept divergence, less the configuration.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Exemplar {
    pub text: String,
    pub position: i64,
    pub expected: String,
    pub got: String,
    pub kind: String,
    pub length: u64,
    pub rank: u128,
}

/// One configuration's result, a unit's or a merge of units'.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ConfigResult {
    pub config: String,
    pub sequences: u64,
    pub shaping_runs: u64,
    pub by_kind: Vec<(String, u64)>,
    pub first_seen: Vec<(String, (u64, u128, u64))>,
    pub exemplars: Vec<Exemplar>,
    pub notes: Vec<String>,
    pub modes: Vec<String>,
}

fn whole_number(value: &Value, what: &str) -> Result<u128, String> {
    match value {
        Value::Number(number) => number
            .to_string()
            .parse()
            .map_err(|_| format!("{what} is {number}, which is no count")),
        other => Err(format!("{what} is {other}, which is no count")),
    }
}

fn whole_u64(value: &Value, what: &str) -> Result<u64, String> {
    u64::try_from(whole_number(value, what)?).map_err(|_| format!("{what} is too large"))
}

/// A unit's answer, the document `sweep-font` writes ([`crate::sweep::UnitResult`]), its two objects read in the order they give their keys.
pub fn decode_result(stdout: &[u8]) -> Result<ConfigResult, String> {
    let value: Value = serde_json::from_slice(stdout).map_err(|error| error.to_string())?;
    let document = record(
        &value,
        "the result",
        &[
            "config",
            "sequences",
            "shaping_runs",
            "divergences_by_kind",
            "first_seen",
            "exemplars",
            "modes",
        ],
    )?;
    let object = |key: &str| -> Result<&Map<String, Value>, String> {
        document[key]
            .as_object()
            .ok_or_else(|| format!("{key} is not an object"))
    };
    let by_kind = object("divergences_by_kind")?
        .iter()
        .map(|(kind, count)| Ok((kind.clone(), whole_u64(count, kind)?)))
        .collect::<Result<_, String>>()?;
    let first_seen = object("first_seen")?
        .iter()
        .map(|(kind, seen)| match seen.as_array().map(Vec::as_slice) {
            Some([length, rank, within]) => Ok((
                kind.clone(),
                (
                    whole_u64(length, kind)?,
                    whole_number(rank, kind)?,
                    whole_u64(within, kind)?,
                ),
            )),
            _ => Err(format!("first_seen.{kind} is not [length, rank, within]")),
        })
        .collect::<Result<_, String>>()?;
    let exemplars = document["exemplars"]
        .as_array()
        .ok_or("exemplars is not a list")?
        .iter()
        .map(|exemplar| {
            let exemplar = record(
                exemplar,
                "an exemplar",
                &[
                    "text", "position", "expected", "got", "kind", "length", "rank",
                ],
            )?;
            let string = |key: &str| {
                exemplar[key]
                    .as_str()
                    .map(str::to_owned)
                    .ok_or_else(|| format!("an exemplar's {key} is not a string"))
            };
            Ok(Exemplar {
                text: string("text")?,
                position: exemplar["position"]
                    .as_i64()
                    .ok_or("an exemplar's position is not an integer")?,
                expected: string("expected")?,
                got: string("got")?,
                kind: string("kind")?,
                length: whole_u64(&exemplar["length"], "an exemplar's length")?,
                rank: whole_number(&exemplar["rank"], "an exemplar's rank")?,
            })
        })
        .collect::<Result<_, String>>()?;
    let modes = document["modes"]
        .as_array()
        .ok_or("modes is not a list")?
        .iter()
        .map(|mode| {
            mode.as_str()
                .map(str::to_owned)
                .ok_or_else(|| "a mode is not a string".to_owned())
        })
        .collect::<Result<_, String>>()?;
    Ok(ConfigResult {
        config: document["config"]
            .as_str()
            .ok_or("config is not a string")?
            .to_owned(),
        sequences: whole_u64(&document["sequences"], "sequences")?,
        shaping_runs: whole_u64(&document["shaping_runs"], "shaping_runs")?,
        by_kind,
        first_seen,
        exemplars,
        notes: Vec::new(),
        modes,
    })
}

/// `total` plus `count`, or the run's failure naming `whose` count of `field` when the sum passes what a count holds.
fn summed(total: u64, count: u64, whose: &str, field: &str) -> Result<u64, String> {
    total.checked_add(count).ok_or_else(|| {
        format!("{whose}: its {field}, {count}, summed with what came before it, passes what a count holds")
    })
}

/// Adds `count` to `kind`'s count, appending a kind not yet counted, as [`summed`] sums.
fn add_count(
    counts: &mut Vec<(String, u64)>,
    kind: &str,
    count: u64,
    whose: &str,
) -> Result<(), String> {
    match counts.iter_mut().find(|(seen, _)| seen == kind) {
        Some((_, total)) => *total = summed(*total, count, whose, &format!("{kind:?} count"))?,
        None => counts.push((kind.to_owned(), count)),
    }
    Ok(())
}

/// `config`'s units' results, in the order given, each beside what names its unit, merged as the module docstring says.
pub fn merge_unit_results(
    config: &str,
    results: &[(String, &ConfigResult)],
) -> Result<ConfigResult, String> {
    let mut merged = ConfigResult {
        config: config.to_owned(),
        ..ConfigResult::default()
    };
    let mut counts: Vec<(String, u64)> = Vec::new();
    let mut first_seen: HashMap<String, (u64, u128, u64)> = HashMap::new();
    let mut modes: Vec<String> = Vec::new();
    for (unit, result) in results {
        if result.config != config {
            return Err(format!("{unit} answered for {}", result.config));
        }
        merged.sequences = summed(merged.sequences, result.sequences, unit, "sequences")?;
        merged.shaping_runs = summed(
            merged.shaping_runs,
            result.shaping_runs,
            unit,
            "shaping_runs",
        )?;
        for (kind, count) in &result.by_kind {
            add_count(&mut counts, kind, *count, unit)?;
        }
        for (kind, seen) in &result.first_seen {
            first_seen
                .entry(kind.clone())
                .and_modify(|earliest| *earliest = (*earliest).min(*seen))
                .or_insert(*seen);
        }
        merged.exemplars.extend(result.exemplars.iter().cloned());
        merged.notes.extend(result.notes.iter().cloned());
        modes.extend(result.modes.iter().cloned());
    }
    let mut order: Vec<(String, u64)> = counts;
    for (kind, _) in &order {
        if !first_seen.contains_key(kind) {
            return Err(format!(
                "{config}: the kind {kind} is counted with no first appearance"
            ));
        }
    }
    order.sort_by_key(|(kind, _)| first_seen[kind]);
    merged.first_seen = order
        .iter()
        .map(|(kind, _)| (kind.clone(), first_seen[kind]))
        .collect();
    merged.by_kind = order;
    merged
        .exemplars
        .sort_by_key(|exemplar| (exemplar.length, exemplar.rank));
    merged.exemplars.truncate(EXEMPLAR_LIMIT);
    modes.sort();
    modes.dedup();
    merged.modes = modes;
    Ok(merged)
}

/// The report, as [`merge_conformance_results`] gives it, which the summary file is written from.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub font: String,
    pub sequences: u64,
    pub shaping_runs: u64,
    pub by_kind: Vec<(String, u64)>,
    pub exemplars: Vec<(String, Exemplar)>,
    pub notes: Vec<String>,
}

impl Report {
    /// The divergences of every kind, or the run's failure when their sum passes what a count holds.
    pub fn divergences(&self) -> Result<u64, String> {
        self.by_kind.iter().try_fold(0u64, |total, (kind, count)| {
            summed(
                total,
                *count,
                "the summary",
                &format!("{kind:?} divergences"),
            )
        })
    }

    /// The summary file's text, `json.dumps(indent=2)` and a newline, or the run's failure for a count past what the summary writes ([`int`]).
    pub fn file_text(&self) -> Result<String, String> {
        let divergences = self.divergences()?;
        let by_kind = self
            .by_kind
            .iter()
            .map(|(kind, count)| Ok((kind.clone(), int(*count, &format!("{kind:?} count"))?)))
            .collect::<Result<_, String>>()?;
        let summary = Json::Map(vec![
            ("font".to_owned(), Json::str(&self.font)),
            ("sequences".to_owned(), int(self.sequences, "sequences")?),
            (
                "shaping_runs".to_owned(),
                int(self.shaping_runs, "shaping_runs")?,
            ),
            ("divergences".to_owned(), int(divergences, "divergences")?),
            ("divergences_by_kind".to_owned(), Json::Map(by_kind)),
            ("pass".to_owned(), Json::Bool(divergences == 0)),
            ("notes".to_owned(), Json::strs(&self.notes)),
        ]);
        Ok(format!("{}\n", summary.dumps(true, Some(2))))
    }

    /// Each exemplar as the summary line `run_font_conformance` writes it.
    pub fn exemplar_lines(&self) -> Vec<String> {
        self.exemplars
            .iter()
            .map(|(config, exemplar)| {
                let points: Vec<String> = exemplar
                    .text
                    .chars()
                    .map(|ch| format!("{:04X}", u32::from(ch)))
                    .collect();
                format!(
                    "{config} {} position {} [{}] expected {} got {}",
                    points.join(":"),
                    exemplar.position,
                    exemplar.kind,
                    exemplar.expected,
                    exemplar.got
                )
            })
            .collect()
    }
}

/// A count as the summary writes it, or the run's failure for one past `i64::MAX`, which the summary's integers do not reach: refused, never clamped.
fn int(value: u64, field: &str) -> Result<Json, String> {
    i64::try_from(value)
        .map(Json::Int)
        .map_err(|_| format!("the summary's {field}, {value}, is more than it writes"))
}

/// The configurations' merged results, in the order given, merged into one report, or the run's failure naming the configuration whose counts pass what a count holds.
pub fn merge_conformance_results(font: &str, results: &[ConfigResult]) -> Result<Report, String> {
    let mut report = Report {
        font: font.to_owned(),
        sequences: results.first().map_or(0, |result| result.sequences),
        ..Report::default()
    };
    let mut modes: Vec<String> = Vec::new();
    for result in results {
        let whose = format!("{}'s merged result", result.config);
        report.shaping_runs = summed(
            report.shaping_runs,
            result.shaping_runs,
            &whose,
            "shaping_runs",
        )?;
        for (kind, count) in &result.by_kind {
            add_count(&mut report.by_kind, kind, *count, &whose)?;
        }
        let room = EXEMPLAR_LIMIT.saturating_sub(report.exemplars.len());
        report.exemplars.extend(
            result
                .exemplars
                .iter()
                .take(room)
                .map(|exemplar| (result.config.clone(), exemplar.clone())),
        );
        report.notes.extend(result.notes.iter().cloned());
        modes.extend(result.modes.iter().cloned());
    }
    modes.sort();
    modes.dedup();
    report.notes.extend(modes);
    Ok(report)
}

/// Writes `text` at `path` unless it already holds those bytes, its directory made first, as `output_sink.write_output` writes with `keep_if_equal`; the file is replaced whole through a staging file beside it ([`crate::atomic`]).
fn write_keep_if_equal(path: &Path, text: &str) -> Result<bool, String> {
    let found = std::fs::symlink_metadata(path);
    let bytes = text.len() as u64;
    if found.as_ref().is_ok_and(|meta| meta.is_file())
        && std::fs::read(path).is_ok_and(|held| held == text.as_bytes())
    {
        count_output("kept", bytes);
        return Ok(false);
    }
    let staging = crate::atomic::staging_path(path, "", ".partial");
    crate::atomic::replace_bytes(path, &staging, false, text.as_bytes())?;
    let outcome = if found.is_ok_and(|meta| !meta.is_file()) {
        "written"
    } else {
        "changed"
    };
    count_output(outcome, bytes);
    Ok(true)
}

/// The variable that names the artifact cycle's counts file for its pass (`output_sink.OUTPUT_COUNTS_ENV`), which this process inherits.
const OUTPUT_COUNTS_ENV: &str = "AMS_OUTPUT_COUNTS";

/// Appends what writing the summary did to the counts file [`OUTPUT_COUNTS_ENV`] names, when it names one, as `output_sink.write_output` counts a write with `keep_if_equal`: `<outcome>\t<bytes>` and a newline, the outcome `kept` for a summary that already held these bytes, `changed` for one written over other bytes or none, and `written` for a target that was not a regular file. It never creates the file, so a process that outlives its pass counts nothing, and a line that cannot be written is lost rather than failing the write it counts.
fn count_output(outcome: &str, bytes: u64) {
    let Some(path) = std::env::var_os(OUTPUT_COUNTS_ENV).filter(|path| !path.is_empty()) else {
        return;
    };
    if let Ok(mut file) = std::fs::OpenOptions::new().append(true).open(path) {
        let _ = file.write_all(format!("{outcome}\t{bytes}\n").as_bytes());
    }
}

// ---------------------------------------------------------------- the pool

/// Why the run stopped.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Stop {
    Signal(i32),
    Lifeline,
}

/// How a unit's thread ended.
enum UnitEnd {
    Done(ConfigResult, Option<u64>),
    Failed(String),
    Cancelled,
}

/// What the run's threads tell its main thread.
enum Event {
    Read(Result<String, String>),
    Spawned { slot: usize, at: Instant },
    Counted { slot: usize, done: u64 },
    Finished { slot: usize, end: UnitEnd },
    Stop(Stop),
}

/// Where the run's stops meet its publication, behind one lock ([`Gate::take`], [`Gate::publish`]), as the module docstring's stops say.
#[derive(Default)]
struct Gate {
    /// Set once a stop is taken, for the targeted plan to read between configurations ([`cut`]).
    stopped: AtomicBool,
    state: Mutex<GateState>,
    /// A second descriptor of the run's `--lifeline`, for [`Gate::behind`] to ask whether it has hung up.
    lifeline: OnceLock<File>,
}

#[derive(Default)]
struct GateState {
    stop: Option<Stop>,
    published: bool,
}

impl Gate {
    fn lock(&self) -> MutexGuard<'_, GateState> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Takes `stop` for the run, and says whether it did: not when a stop was taken first, nor once the run has begun to publish. A watcher sends the main thread a stop only once it has taken it, so the run hears of one stop at most.
    fn take(&self, stop: Stop) -> bool {
        let mut state = self.lock();
        if state.published || state.stop.is_some() {
            return false;
        }
        state.stop = Some(stop);
        self.stopped.store(true, Ordering::SeqCst);
        true
    }

    /// The stop taken, if one was.
    fn taken(&self) -> Option<Stop> {
        self.lock().stop
    }

    /// The stop a failed step yields to: the one taken, or else the lifeline's when the lifeline has hung up though its watcher has not yet taken that ([`sweep_proc::hung_up`]). A caller that stops while it writes the request closes the lifeline before the request's standard input, so a request it cut short is refused only after the lifeline has hung up, and the run ends as the lifeline's stop.
    fn behind(&self) -> Option<Stop> {
        self.taken().or_else(|| {
            self.lifeline
                .get()
                .is_some_and(sweep_proc::hung_up)
                .then_some(Stop::Lifeline)
        })
    }

    /// Runs `publish`, the write that makes the run's outcome public, unless a stop was taken before it, which is given back instead and leaves `publish` unrun. Once `publish` begins no stop is taken ([`Gate::take`]), and the lock is held through it, so a stop is taken either before the publication, and nothing is published, or not at all.
    fn publish<T>(&self, publish: impl FnOnce() -> T) -> Result<T, Stop> {
        let mut state = self.lock();
        if let Some(stop) = state.stop {
            return Err(stop);
        }
        state.published = true;
        Ok(publish())
    }
}

/// The units' processes the run has spawned and not reaped, by slot, behind the one lock every kill and every reap is made under.
struct Registry {
    live: Vec<Option<u32>>,
    killed: bool,
}

/// What every unit's thread shares.
struct Pool {
    registry: Mutex<Registry>,
    stopping: AtomicBool,
    program: PathBuf,
    relink_lock: PathBuf,
    lifeline: String,
}

impl Pool {
    fn lock(&self) -> std::sync::MutexGuard<'_, Registry> {
        self.registry.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Records the unit `slot`'s process, killing it at once when the run has killed every other, so a unit spawned while the run stops never outlives it.
    fn register(&self, slot: usize, pid: u32) {
        let mut registry = self.lock();
        if registry.killed {
            sweep_proc::kill(pid);
        }
        registry.live[slot] = Some(pid);
    }

    /// Kills every unit's process not yet reaped, and every one registered after, and tells the threads still waiting for the relink lock to give up.
    fn kill_all(&self) {
        self.stopping.store(true, Ordering::SeqCst);
        let mut registry = self.lock();
        registry.killed = true;
        for pid in registry.live.iter().flatten() {
            sweep_proc::kill(*pid);
        }
    }

    /// Forgets the unit `slot`'s pid without reaping it, for a unit whose exit could not be waited for: its pid may no longer be the driver's child, so no kill may reach it.
    fn forget(&self, slot: usize) {
        self.lock().live[slot] = None;
    }

    /// Reaps the unit `slot`'s process, which has exited, and forgets its pid in the same hold of the lock.
    fn reap(&self, slot: usize, pid: u32) -> Result<sweep_proc::Reaped, String> {
        let mut registry = self.lock();
        let reaped = sweep_proc::reap(pid);
        registry.live[slot] = None;
        reaped?.ok_or_else(|| format!("process {pid} exited and then had not"))
    }

    /// The footprint now of each of `slots`' processes not yet reaped.
    fn footprints(&self, slots: &[usize]) -> Vec<(usize, Option<u64>)> {
        let registry = self.lock();
        slots
            .iter()
            .map(|slot| {
                (
                    *slot,
                    registry.live[*slot].and_then(sweep_proc::footprint_now),
                )
            })
            .collect()
    }
}

/// One unit's job: its arguments, and for a targeted unit where its texts come from.
struct Job {
    arguments: Vec<String>,
    listed: Option<(Arc<sweep_targeted::Plan>, sweep_targeted::Slice)>,
}

/// Runs one unit on its thread, as the module docstring says.
fn run_unit(pool: &Pool, slot: usize, job: Job, tx: &Sender<Event>) -> UnitEnd {
    let payload = job.listed.map(|(plan, slice)| plan.texts_input(&slice));
    let held = loop {
        if pool.stopping.load(Ordering::SeqCst) {
            return UnitEnd::Cancelled;
        }
        match sweep_proc::try_shared(&pool.relink_lock) {
            Ok(Some(held)) => break held,
            Ok(None) => std::thread::sleep(RELINK_POLL),
            Err(error) => return UnitEnd::Failed(error),
        }
    };
    let spawned = {
        let _spawning = SPAWN.lock().unwrap_or_else(PoisonError::into_inner);
        std::process::Command::new(&pool.program)
            .args(&job.arguments)
            .arg(format!("--lifeline={}", pool.lifeline))
            .stdin(if payload.is_some() {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
    };
    drop(held);
    let mut child = match spawned {
        Ok(child) => child,
        Err(error) => return UnitEnd::Failed(format!("{}: {error}", pool.program.display())),
    };
    let pid = child.id();
    pool.register(slot, pid);
    let _ = tx.send(Event::Spawned {
        slot,
        at: Instant::now(),
    });
    let (Some(mut stdout), Some(stderr)) = (child.stdout.take(), child.stderr.take()) else {
        unreachable!("both pipes were asked for");
    };
    let stdin = child.stdin.take();
    drop(child);
    let reader = std::thread::spawn(move || read_answer(&mut stdout, ANSWER_CEILING));
    let writer = stdin.zip(payload).map(|(mut stdin, payload)| {
        std::thread::spawn(move || {
            let _ = stdin.write_all(&payload);
        })
    });
    let mut errors = ErrorLines::default();
    let mut shown = 0u64;
    read_lines(stderr, ERROR_LINE_BYTES, |line| {
        match line
            .strip_prefix(PROGRESS_PREFIX)
            .filter(|count| !count.is_empty() && count.bytes().all(|byte| byte.is_ascii_digit()))
            .and_then(|count| count.parse::<u64>().ok())
        {
            Some(done) => {
                if done != shown {
                    shown = done;
                    let _ = tx.send(Event::Counted { slot, done });
                }
            }
            None => errors.push(line),
        }
    });
    let (stdout, past_ceiling) = reader.join().unwrap_or_default();
    if let Some(writer) = writer {
        let _ = writer.join();
    }
    if let Err(error) = sweep_proc::wait_exit(pid) {
        pool.forget(slot);
        return UnitEnd::Failed(error);
    }
    let footprint = sweep_proc::peak_footprint(pid);
    let reaped = match pool.reap(slot, pid) {
        Ok(reaped) => reaped,
        Err(error) => return UnitEnd::Failed(error),
    };
    let command = job.arguments.first().map_or("sweep-font", String::as_str);
    if reaped.returncode != 0 {
        return UnitEnd::Failed(format!(
            "the sweep binary exited {} on {command}: {}",
            reaped.returncode,
            errors.joined()
        ));
    }
    if !errors.is_empty() {
        return UnitEnd::Failed(format!(
            "the sweep binary wrote to stderr on a clean exit: {}",
            errors.joined()
        ));
    }
    if past_ceiling {
        return UnitEnd::Failed(format!(
            "the sweep binary's answer on {command} passed {ANSWER_CEILING} bytes, more than any answer holds"
        ));
    }
    match decode_result(&stdout) {
        Ok(result) => UnitEnd::Done(result, footprint.or(Some(reaped.resident))),
        Err(error) => UnitEnd::Failed(format!(
            "the sweep binary's answer on {command} does not read: {error}"
        )),
    }
}

/// A unit's answer read from its stdout to the end: up to `ceiling` bytes kept, and whether more came, which are read and dropped so the unit is never held up writing them.
fn read_answer(stdout: &mut impl Read, ceiling: usize) -> (Vec<u8>, bool) {
    let mut taken = Vec::new();
    let mut buffer = [0u8; 1 << 16];
    let mut past = false;
    loop {
        match stdout.read(&mut buffer) {
            Ok(0) => break,
            Ok(read) => {
                let room = ceiling.saturating_sub(taken.len());
                taken.extend_from_slice(&buffer[..read.min(room)]);
                past = past || read > room;
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
            Err(_) => break,
        }
    }
    (taken, past)
}

/// Calls `each` with every line of `stream`, lossily decoded and without its newline, a line past `line_bytes` cut there with what was cut counted on it; a last line without a newline is a line too.
fn read_lines(stream: impl Read, line_bytes: usize, mut each: impl FnMut(String)) {
    let mut reader = BufReader::new(stream);
    let mut line: Vec<u8> = Vec::new();
    let mut cut = 0usize;
    let mut finish = |line: &mut Vec<u8>, cut: &mut usize| {
        let mut text = String::from_utf8_lossy(line).into_owned();
        if *cut > 0 {
            let _ = write!(text, " [… {cut} bytes left out]");
        }
        each(text);
        line.clear();
        *cut = 0;
    };
    loop {
        let chunk = match reader.fill_buf() {
            Ok([]) => break,
            Ok(chunk) => chunk,
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        };
        let (piece, ends) = match chunk.iter().position(|byte| *byte == b'\n') {
            Some(at) => (&chunk[..at], Some(at + 1)),
            None => (chunk, None),
        };
        let room = line_bytes.saturating_sub(line.len());
        line.extend_from_slice(&piece[..piece.len().min(room)]);
        cut += piece.len().saturating_sub(room);
        let used = ends.unwrap_or(chunk.len());
        reader.consume(used);
        if ends.is_some() {
            finish(&mut line, &mut cut);
        }
    }
    if !line.is_empty() || cut > 0 {
        finish(&mut line, &mut cut);
    }
}

/// A unit's stderr lines that are not progress lines, as its failure's message shows them: the first and the last [`ERROR_LINES_KEPT`], and a count of those between.
#[derive(Default)]
struct ErrorLines {
    head: Vec<String>,
    tail: std::collections::VecDeque<String>,
    left_out: u64,
}

impl ErrorLines {
    fn push(&mut self, line: String) {
        if self.head.len() < ERROR_LINES_KEPT {
            self.head.push(line);
            return;
        }
        self.tail.push_back(line);
        if self.tail.len() > ERROR_LINES_KEPT {
            self.tail.pop_front();
            self.left_out += 1;
        }
    }

    fn is_empty(&self) -> bool {
        self.head.is_empty()
    }

    /// The lines kept, one a line, with a line saying how many were left out between the first and the last.
    fn joined(&self) -> String {
        let mut lines: Vec<String> = self.head.clone();
        if self.left_out > 0 {
            lines.push(format!("[… {} lines left out …]", self.left_out));
        }
        lines.extend(self.tail.iter().cloned());
        lines.join("\n")
    }
}

/// What a unit's thread sends the main thread when `run` returns, or when it panics: the panic is caught here and ends the unit as a failure, so the main loop, which waits for every unit's finish, is never left waiting on a thread that died. The crate is built to unwind on a panic (its profiles do not set `panic = "abort"`).
fn unit_end(run: impl FnOnce() -> UnitEnd) -> UnitEnd {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(run)).unwrap_or_else(|panic| {
        let what = panic
            .downcast_ref::<&str>()
            .map(|text| (*text).to_owned())
            .or_else(|| panic.downcast_ref::<String>().cloned())
            .unwrap_or_else(|| "a panic".to_owned());
        UnitEnd::Failed(format!("the unit's thread panicked: {what}"))
    })
}

/// Writes one line to stderr in one call.
fn say(line: &str) {
    let mut stderr = std::io::stderr().lock();
    let _ = stderr.write_all(format!("{line}\n").as_bytes());
    let _ = stderr.flush();
}

/// How a run ended.
enum Ended {
    Answered,
    Failed(String),
    Stopped(Stop),
}

/// What the pool gives back once every unit has returned.
struct Collected {
    results: Vec<Option<ConfigResult>>,
    peaks: Vec<(String, u64)>,
    width: usize,
}

/// Runs every unit, as the module docstring says, and gives back their results, or how the run ended otherwise: a failure, a unit's once its [`STOP_GRACE`] ends included, yields to a stop taken by then ([`failed`]), whether or not the stop has reached `rx`.
fn run_pool(
    request: &Request,
    work: &Work,
    gate: &Gate,
    rx: &Receiver<Event>,
    tx: &Sender<Event>,
) -> Result<Collected, Ended> {
    let count = work.units.len();
    let width = request.jobs.min(count).max(1);
    let lifeline = UnitLifeline::open().map_err(|error| failed(gate, error))?;
    let program = match &request.unit_program {
        Some(program) => program.clone(),
        None => std::env::current_exe()
            .map_err(|error| failed(gate, format!("this executable: {error}")))?,
    };
    let pool = Arc::new(Pool {
        registry: Mutex::new(Registry {
            live: vec![None; count],
            killed: false,
        }),
        stopping: AtomicBool::new(false),
        program,
        relink_lock: request.relink_lock.clone(),
        lifeline: lifeline.path(),
    });
    let epoch = Instant::now();
    let seconds = |at: Instant| at.duration_since(epoch).as_secs_f64();
    let mut reports = request.report_seconds.map(|every| {
        let units: Vec<sweep_report::Unit> = work
            .units
            .iter()
            .map(|unit| {
                let config = &request.configs[unit.config];
                sweep_report::Unit {
                    config: config.name.clone(),
                    texts: unit.texts,
                    kind: match config.roster {
                        Roster::Overlay => Kind::Overlay,
                        Roster::Cosmetic => Kind::Cosmetic,
                        Roster::Settlement | Roster::Combined => Kind::Settlement,
                    },
                }
            })
            .collect();
        Reports::new(
            Progress::new(&units, width, 0.0, sweep_proc::day_and_time),
            every,
        )
    });
    let mut results: Vec<Option<ConfigResult>> = vec![None; count];
    let mut peaks: Vec<(String, u64)> = Vec::new();
    let mut spawned_at: Vec<Option<f64>> = vec![None; count];
    let mut shaped = vec![0u64; count];
    let mut next = 0usize;
    let mut running = 0usize;
    let mut finished_count = 0usize;
    let stop_all = |pool: &Pool, running: &mut usize| {
        pool.kill_all();
        while *running > 0 {
            match rx.recv() {
                Ok(Event::Finished { .. }) => *running -= 1,
                Ok(_) => {}
                Err(_) => break,
            }
        }
    };
    loop {
        while next < count && running < width {
            let slot = next;
            let job = Job {
                arguments: work.arguments[slot].clone(),
                listed: work.units[slot]
                    .listed
                    .zip(work.targeted.clone())
                    .map(|(slice, plan)| (plan, slice)),
            };
            let pool = Arc::clone(&pool);
            let tx = tx.clone();
            std::thread::spawn(move || {
                let end = unit_end(|| run_unit(&pool, slot, job, &tx));
                let _ = tx.send(Event::Finished { slot, end });
            });
            next += 1;
            running += 1;
        }
        if running == 0 {
            break;
        }
        let deadline = reports.as_ref().map(|reports| {
            let now = seconds(Instant::now());
            let wait = reports.due(now).clamp(0.0, SAMPLE_SECONDS);
            Instant::now() + Duration::from_secs_f64(wait)
        });
        let mut finished: Vec<(usize, UnitEnd)> = Vec::new();
        let mut handle = |event: Event, finished: &mut Vec<(usize, UnitEnd)>| -> Option<Stop> {
            match event {
                Event::Read(_) => {}
                Event::Spawned { slot, at } => spawned_at[slot] = Some(seconds(at)),
                Event::Counted { slot, done } => shaped[slot] = done,
                Event::Finished { slot, end } => finished.push((slot, end)),
                Event::Stop(stop) => return Some(stop),
            }
            None
        };
        loop {
            let event = match deadline {
                Some(deadline) => {
                    let left = deadline.saturating_duration_since(Instant::now());
                    match rx.recv_timeout(left) {
                        Ok(event) => event,
                        Err(RecvTimeoutError::Timeout) => break,
                        Err(RecvTimeoutError::Disconnected) => {
                            unreachable!("the run holds a sender")
                        }
                    }
                }
                None => rx.recv().expect("the run holds a sender"),
            };
            if let Some(stop) = handle(event, &mut finished) {
                running -= finished.len();
                stop_all(&pool, &mut running);
                return Err(Ended::Stopped(stop));
            }
            if !finished.is_empty() {
                while let Ok(event) = rx.try_recv() {
                    if let Some(stop) = handle(event, &mut finished) {
                        running -= finished.len();
                        stop_all(&pool, &mut running);
                        return Err(Ended::Stopped(stop));
                    }
                }
                break;
            }
        }
        let now = seconds(Instant::now());
        let wall = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0.0, |since| since.as_secs_f64());
        if let Some(reports) = reports.as_mut() {
            for slot in 0..count {
                if spawned_at[slot].is_some() {
                    reports
                        .progress
                        .observe(slot, shaped[slot], now, spawned_at[slot]);
                }
            }
        }
        let mut failure: Option<(usize, String)> = None;
        for (slot, end) in finished {
            running -= 1;
            match end {
                UnitEnd::Done(result, peak) => {
                    if let Some(peak) = peak {
                        let config = &request.configs[work.units[slot].config].name;
                        match peaks.iter_mut().find(|(name, _)| name == config) {
                            Some((_, highest)) => *highest = (*highest).max(peak),
                            None => peaks.push((config.clone(), peak)),
                        }
                    }
                    if let Some(reports) = reports.as_mut() {
                        reports
                            .progress
                            .finish(slot, now, result.sequences, spawned_at[slot]);
                    }
                    results[slot] = Some(result);
                    finished_count += 1;
                    say(&format!("[progress] {finished_count}/{count} units"));
                }
                UnitEnd::Failed(message) => {
                    failure.get_or_insert((slot, message));
                }
                UnitEnd::Cancelled => {
                    failure.get_or_insert((slot, "cancelled with no stop".to_owned()));
                }
            }
        }
        if let Some((slot, message)) = failure {
            let grace = Instant::now() + STOP_GRACE;
            loop {
                let left = grace.saturating_duration_since(Instant::now());
                match rx.recv_timeout(left) {
                    Ok(Event::Stop(stop)) => {
                        stop_all(&pool, &mut running);
                        return Err(Ended::Stopped(stop));
                    }
                    Ok(Event::Finished { .. }) => running -= 1,
                    Ok(_) => {}
                    Err(_) => break,
                }
            }
            let ended = failed(
                gate,
                format!("{}: {message}", describe(request, &work.units, slot)),
            );
            stop_all(&pool, &mut running);
            return Err(ended);
        }
        if let Some(reports) = reports.as_mut()
            && (next < count || running > 0)
            && reports.take_due(now)
        {
            let live: Vec<usize> = (0..count)
                .filter(|slot| spawned_at[*slot].is_some() && reports.progress.running(*slot))
                .collect();
            let footprints = pool.footprints(&live);
            for line in reports
                .progress
                .report(now, wall, &footprints, sweep_proc::swap_used())
            {
                say(&line);
            }
        }
    }
    drop(lifeline);
    peaks.sort_by_key(|(name, _)| {
        request
            .configs
            .iter()
            .position(|config| config.name == *name)
    });
    Ok(Collected {
        results,
        peaks,
        width,
    })
}

// ---------------------------------------------------------------- the run

/// Starts the threads that take the stops: the stop signals, blocked in this thread before it starts any, and the lifeline when there is one, each taking its stop through `gate` ([`Gate::take`]) and telling the main thread once it has.
fn watch(lifeline: Option<&str>, tx: &Sender<Event>, gate: &Arc<Gate>) -> Result<(), String> {
    let stops = crate::stop_signal::block()?;
    if let Some(path) = lifeline {
        let mut file =
            std::fs::File::open(path).map_err(|error| format!("--lifeline={path}: {error}"))?;
        let probe = file
            .try_clone()
            .map_err(|error| format!("--lifeline={path}: {error}"))?;
        let _ = gate.lifeline.set(probe);
        let tx = tx.clone();
        let gate = Arc::clone(gate);
        std::thread::spawn(move || {
            let mut buffer = [0u8; 64];
            while matches!(file.read(&mut buffer), Ok(read) if read > 0) {}
            if gate.take(Stop::Lifeline) {
                let _ = tx.send(Event::Stop(Stop::Lifeline));
            }
        });
    }
    let tx = tx.clone();
    let gate = Arc::clone(gate);
    std::thread::spawn(move || {
        let signal = match crate::stop_signal::wait(&stops) {
            "SIGINT" => libc::SIGINT,
            "SIGHUP" => libc::SIGHUP,
            _ => libc::SIGTERM,
        };
        if gate.take(Stop::Signal(signal)) {
            let _ = tx.send(Event::Stop(Stop::Signal(signal)));
        }
        loop {
            crate::stop_signal::wait(&stops);
        }
    });
    Ok(())
}

/// `sweep-run`, as the module docstring says: its exit status, its lines on stderr and its answer on stdout.
pub fn main(command: &Command<'_>) -> ExitCode {
    let ended = if command.plan {
        plan_only(command).map_or_else(Ended::Failed, |()| Ended::Answered)
    } else {
        execute(command)
    };
    match ended {
        Ended::Answered => ExitCode::SUCCESS,
        Ended::Failed(message) => {
            let mut stderr = std::io::stderr().lock();
            let mut text = String::new();
            for line in message.split('\n') {
                let _ = writeln!(text, "ams-sweep: {line}");
            }
            let _ = stderr.write_all(text.as_bytes());
            ExitCode::from(1)
        }
        Ended::Stopped(stop) => {
            let (status, cause) = stop_cause(&stop);
            say(&format!(
                "ams-sweep: sweep-run: {cause}, every unit's process killed — nothing written"
            ));
            ExitCode::from(u8::try_from(status).unwrap_or(1))
        }
    }
}

/// The status a stop ends the process with, 128 plus the signal's number or [`crate::lifeline::EXIT`], and what its last line says stopped it.
fn stop_cause(stop: &Stop) -> (i32, String) {
    match stop {
        Stop::Signal(signal) => (128 + signal, format!("stopped by signal {signal}")),
        Stop::Lifeline => (
            crate::lifeline::EXIT,
            "the lifeline closed, so the caller is gone".to_owned(),
        ),
    }
}

/// How a step that failed with `error` ends the run: as the stop it yields to ([`Gate::behind`]), or as its failure.
fn failed(gate: &Gate, error: String) -> Ended {
    gate.behind().map_or(Ended::Failed(error), Ended::Stopped)
}

/// The run.
fn execute(command: &Command<'_>) -> Ended {
    sweep_proc::default_child_signal();
    std::panic::set_hook(Box::new(|info| {
        let mut text = String::new();
        for line in info.to_string().lines() {
            let _ = writeln!(text, "ams-sweep: {line}");
        }
        let _ = std::io::stderr().lock().write_all(text.as_bytes());
    }));
    let (tx, rx) = mpsc::channel::<Event>();
    let gate = Arc::new(Gate::default());
    if let Err(error) = watch(command.lifeline, &tx, &gate) {
        return Ended::Failed(error);
    }
    let path = command.request.to_owned();
    let reader = tx.clone();
    std::thread::spawn(move || {
        let _ = reader.send(Event::Read(crate::read_input(&path)));
    });
    let read = loop {
        match rx.recv() {
            Ok(Event::Read(read)) => break read,
            Ok(Event::Stop(stop)) => return Ended::Stopped(stop),
            Ok(_) => {}
            Err(_) => unreachable!("the run holds a sender"),
        }
    };
    match run_request(read, &gate, &rx, &tx) {
        Ok(answer) => crate::write_out(&answer).map_or_else(Ended::Failed, |()| Ended::Answered),
        Err(ended) => ended,
    }
}

/// The run from its request as it was `read`, or the error that kept it from being read, to the answer's line, its summary written; or how it ends instead, each step that fails yielding to a stop ([`failed`]).
fn run_request(
    read: Result<String, String>,
    gate: &Gate,
    rx: &Receiver<Event>,
    tx: &Sender<Event>,
) -> Result<String, Ended> {
    let (request, work) = cut_request(read, gate)?;
    if let Some(stop) = gate.taken() {
        return Err(Ended::Stopped(stop));
    }
    let collected = run_pool(&request, &work, gate, rx, tx)?;
    finish(&request, &work, &collected, gate, &|_| {})
}

/// The request as it was `read` and the units it is cut into, for a run and for a plan alike, or how either ends instead: a request that was not read, does not parse or cannot be cut fails, which yields to a stop ([`failed`]).
fn cut_request(read: Result<String, String>, gate: &Gate) -> Result<(Request, Work), Ended> {
    read.and_then(|text| parse_request(&text))
        .and_then(|request| cut(&request, &gate.stopped).map(|work| (request, work)))
        .map_err(|error| failed(gate, error))
}

/// The two sides of the run's publication, where [`finish`] calls its hook: just before the summary is written, and just after.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Boundary {
    BeforeSummary,
    AfterSummary,
}

/// Merges, checks the counts and writes the summary, as the module docstring says, and gives back the answer's line; or how the run ends instead: a failure, which yields to a stop ([`failed`]), or a stop taken before the summary is written, which writes nothing ([`Gate::publish`]). `hook` is called on each side of the summary's write ([`Boundary`]), where a test takes a stop.
fn finish(
    request: &Request,
    work: &Work,
    collected: &Collected,
    gate: &Gate,
    hook: &dyn Fn(Boundary),
) -> Result<String, Ended> {
    let (text, answer) =
        summarize(request, work, collected).map_err(|error| failed(gate, error))?;
    hook(Boundary::BeforeSummary);
    gate.publish(|| write_keep_if_equal(&request.summary, &text))
        .map_err(Ended::Stopped)?
        .map_err(Ended::Failed)?;
    hook(Boundary::AfterSummary);
    Ok(answer)
}

/// Merges and checks the counts, as the module docstring says, and gives back the summary file's text and the answer's line.
fn summarize(
    request: &Request,
    work: &Work,
    collected: &Collected,
) -> Result<(String, String), String> {
    let label = request.driver.label();
    let mut merged: Vec<ConfigResult> = Vec::new();
    let expected = match &request.texts {
        Texts::Exhaustive {
            max_length,
            triggers,
        } => Some(config_texts(
            request,
            &work.alphabet,
            *max_length,
            triggers,
        )?),
        Texts::Targeted { .. } => None,
    };
    for (at, config) in request.configs.iter().enumerate() {
        let planned = work
            .targeted
            .iter()
            .flat_map(|plan| &plan.configs)
            .find(|texts| texts.config == config.name);
        if expected.is_none() && planned.is_none() {
            continue;
        }
        let units: Vec<(String, &ConfigResult)> = work
            .units
            .iter()
            .zip(&collected.results)
            .enumerate()
            .filter(|(_, (unit, _))| unit.config == at)
            .map(|(slot, (_, result))| {
                let unit = describe(request, &work.units, slot);
                result
                    .as_ref()
                    .map(|result| (unit.clone(), result))
                    .ok_or_else(|| format!("{unit} returned no result"))
            })
            .collect::<Result<_, String>>()?;
        let result = merge_unit_results(&config.name, &units)?;
        match (&expected, planned) {
            (Some(expected), _) => {
                if result.sequences != expected[at] {
                    let groups = match &request.texts {
                        Texts::Exhaustive { triggers, .. } => triggers_of(triggers, at),
                        Texts::Targeted { .. } => &[],
                    };
                    let clause = match groups.len() {
                        0 => "",
                        1 => " that contain one of its trigger letters",
                        _ => " that contain a letter of each of its trigger groups",
                    };
                    return Err(format!(
                        "{label}[{}]: its units shaped {} texts, not the {} of every length it sweeps{clause}",
                        config.name, result.sequences, expected[at]
                    ));
                }
            }
            (None, Some(texts)) => {
                let planned = texts.texts;
                if result.sequences != planned {
                    return Err(format!(
                        "{label}[{}]: its targeted units shaped {} texts, not the {planned} planned for it",
                        config.name, result.sequences
                    ));
                }
            }
            (None, None) => unreachable!("a targeted run has its plan"),
        }
        merged.push(result);
    }
    let mut report = merge_conformance_results(&request.font, &merged)?;
    if work.targeted.is_some() {
        report.sequences = merged.iter().try_fold(0u64, |total, result| {
            summed(
                total,
                result.sequences,
                &format!("{}'s merged result", result.config),
                "sequences",
            )
        })?;
    }
    let text = report.file_text()?;
    let answer = answer_text(&report, &merged, collected, work)?;
    Ok((text, answer))
}

fn push_string(out: &mut String, text: &str) {
    out.push_str(&json_string(text));
}

fn push_strings(out: &mut String, items: &[String]) {
    out.push('[');
    for (at, item) in items.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_string(out, item);
    }
    out.push(']');
}

/// One merged result in the answer, `ConformanceConfigResult`'s fields.
fn push_result(out: &mut String, result: &ConfigResult) {
    out.push_str("{\"config\":");
    push_string(out, &result.config);
    let _ = write!(
        out,
        ",\"sequences\":{},\"shaping_runs\":{},\"divergences_by_kind\":{{",
        result.sequences, result.shaping_runs
    );
    for (at, (kind, count)) in result.by_kind.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_string(out, kind);
        let _ = write!(out, ":{count}");
    }
    out.push_str("},\"first_seen\":{");
    for (at, (kind, (length, rank, within))) in result.first_seen.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_string(out, kind);
        let _ = write!(out, ":[{length},{rank},{within}]");
    }
    out.push_str("},\"exemplars\":[");
    for (at, exemplar) in result.exemplars.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        out.push_str("{\"text\":");
        push_string(out, &exemplar.text);
        let _ = write!(out, ",\"position\":{},\"expected\":", exemplar.position);
        push_string(out, &exemplar.expected);
        out.push_str(",\"got\":");
        push_string(out, &exemplar.got);
        out.push_str(",\"kind\":");
        push_string(out, &exemplar.kind);
        let _ = write!(
            out,
            ",\"length\":{},\"rank\":{}}}",
            exemplar.length, exemplar.rank
        );
    }
    out.push_str("],\"notes\":");
    push_strings(out, &result.notes);
    out.push_str(",\"modes\":");
    push_strings(out, &result.modes);
    out.push('}');
}

/// The answer's line, as the module docstring says.
fn answer_text(
    report: &Report,
    merged: &[ConfigResult],
    collected: &Collected,
    work: &Work,
) -> Result<String, String> {
    let mut out = String::new();
    out.push_str("{\"format\":");
    push_string(&mut out, ANSWER_FORMAT);
    let divergences = report.divergences()?;
    let _ = write!(
        out,
        ",\"summary\":{{\"sequences\":{},\"shaping_runs\":{},\"divergences\":{divergences},\"pass\":{},\"notes\":",
        report.sequences,
        report.shaping_runs,
        divergences == 0
    );
    push_strings(&mut out, &report.notes);
    let lines = report.exemplar_lines();
    if !lines.is_empty() {
        out.push_str(",\"divergence_exemplars\":");
        push_strings(&mut out, &lines);
    }
    out.push_str("},\"sequences_by_config\":{");
    for (at, result) in merged.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_string(&mut out, &result.config);
        let _ = write!(out, ":{}", result.sequences);
    }
    out.push_str("},\"results\":[");
    for (at, result) in merged.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_result(&mut out, result);
    }
    out.push_str("],\"peaks\":{");
    for (at, (config, peak)) in collected.peaks.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        push_string(&mut out, config);
        let _ = write!(out, ":{peak}");
    }
    let _ = write!(
        out,
        "}},\"driver_peak\":{{\"footprint\":{},\"resident\":{}}},\"units\":{},\"width\":{},\"targeted\":",
        crate::peak::footprint_bytes(),
        crate::peak::resident_peak_bytes(),
        work.units.len(),
        collected.width
    );
    match &work.targeted {
        None => out.push_str("null"),
        Some(plan) => {
            out.push('{');
            for (at, texts) in plan.configs.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                push_string(&mut out, &texts.config);
                let _ = write!(
                    out,
                    ":{{\"rules\":{},\"guards\":{},\"texts\":{}}}",
                    texts.rules, texts.guards, texts.texts
                );
            }
            out.push('}');
        }
    }
    out.push_str("}\n");
    Ok(out)
}

/// `--plan`: the plan's answer ([`plan_text`]). The stops are taken as a run takes them ([`watch`]), from before the request is read, and the first ends the process at once with a run's status ([`stop_cause`]), since a plan starts no unit and writes nothing. The answer is published as a run's summary is ([`Gate::publish`]): a stop taken before it is written ends the plan with nothing written, and once its write begins no stop is taken and the plan ends as that write ends it. A plan that fails yields to the stop a run's failure yields to ([`Gate::behind`]), so a stopped plan always ends with the stop's status, never with the failure the stop caused.
fn plan_only(command: &Command<'_>) -> Result<(), String> {
    let (tx, rx) = mpsc::channel::<Event>();
    let gate = Arc::new(Gate::default());
    watch(command.lifeline, &tx, &gate)?;
    drop(tx);
    std::thread::spawn(move || {
        if let Some(stop) = rx.iter().find_map(|event| match event {
            Event::Stop(stop) => Some(stop),
            _ => None,
        }) {
            let (status, cause) = stop_cause(&stop);
            say(&format!(
                "ams-sweep: sweep-run --plan: {cause} — nothing planned"
            ));
            std::process::exit(status);
        }
    });
    match plan_text(crate::read_input(command.request), &gate) {
        Ok(text) => gate
            .publish(|| crate::write_out(&text))
            .unwrap_or_else(|_| ended_by_the_stop()),
        Err(Ended::Failed(error)) => Err(error),
        Err(Ended::Stopped(_) | Ended::Answered) => ended_by_the_stop(),
    }
}

/// Parks a plan's main thread for good once a stop has been taken, or its lifeline has hung up and its watcher is about to take that stop: the plan's stop thread ends the process with the stop's status once the stop reaches it, which each watcher sends once it has taken it.
fn ended_by_the_stop() -> ! {
    loop {
        std::thread::park();
    }
}

/// The plan's answer's line, as the module docstring says, from its request as it was `read`; or how the plan ends instead ([`cut_request`]), a stop that is taken cutting its work short.
fn plan_text(read: Result<String, String>, gate: &Gate) -> Result<String, Ended> {
    let (request, work) = cut_request(read, gate)?;
    plan_line(&request, &work).map_err(|error| failed(gate, error))
}

/// The plan's answer's line for a request cut into `work`.
fn plan_line(request: &Request, work: &Work) -> Result<String, String> {
    let width = request.jobs.min(work.units.len()).max(1);
    let mut out = String::new();
    out.push_str("{\"format\":");
    push_string(&mut out, PLAN_FORMAT);
    let _ = write!(out, ",\"width\":{width},\"units\":[");
    for (slot, unit) in work.units.iter().enumerate() {
        if slot > 0 {
            out.push(',');
        }
        out.push_str("{\"config\":");
        push_string(&mut out, &request.configs[unit.config].name);
        match unit.last {
            Some(last) => {
                let _ = write!(out, ",\"last\":{last}");
            }
            None => out.push_str(",\"last\":null"),
        }
        let triggers: Vec<String> = unit
            .triggers
            .iter()
            .map(|group| {
                let points: Vec<String> = group.iter().map(u32::to_string).collect();
                format!("[{}]", points.join(","))
            })
            .collect();
        let _ = write!(
            out,
            ",\"texts\":{},\"triggers\":[{}],\"arguments\":",
            unit.texts,
            triggers.join(",")
        );
        push_strings(&mut out, &work.arguments[slot]);
        out.push_str(",\"digest\":");
        match (unit.listed, &work.targeted) {
            (Some(slice), Some(plan)) => {
                push_string(
                    &mut out,
                    &crate::pyform::sha256_hex(&plan.texts_input(&slice)),
                );
            }
            _ => out.push_str("null"),
        }
        out.push('}');
    }
    out.push_str("],\"config_texts\":{");
    match &request.texts {
        Texts::Exhaustive {
            max_length,
            triggers,
        } => {
            let counts = config_texts(request, &work.alphabet, *max_length, triggers)?;
            for (at, (config, texts)) in request.configs.iter().zip(counts).enumerate() {
                if at > 0 {
                    out.push(',');
                }
                push_string(&mut out, &config.name);
                let _ = write!(out, ":{texts}");
            }
            out.push_str("},\"targeted\":null}\n");
        }
        Texts::Targeted { .. } => {
            let plan = work.targeted.as_ref().ok_or("a targeted plan")?;
            for (at, texts) in plan.configs.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                push_string(&mut out, &texts.config);
                let _ = write!(out, ":{}", texts.texts);
            }
            out.push_str("},\"targeted\":{");
            for (at, texts) in plan.configs.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                push_string(&mut out, &texts.config);
                let _ = write!(
                    out,
                    ":{{\"rules\":{},\"guards\":{},\"texts\":{}}}",
                    texts.rules, texts.guards, texts.texts
                );
            }
            out.push_str("}}\n");
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A failed step yields to a stop the moment a watcher has taken it, before it has sent the main thread anything; the first stop taken is the only one; a hung-up lifeline its watcher has not yet read is a stop to yield to, an open one is none; and with no stop the failure stands.
    #[test]
    fn a_failure_yields_to_a_stop_taken_before_it_is_sent() {
        let gate = Gate::default();
        assert_eq!(gate.behind(), None);
        assert!(
            matches!(failed(&gate, "boom".to_owned()), Ended::Failed(error) if error == "boom")
        );
        assert!(gate.take(Stop::Signal(libc::SIGTERM)));
        assert!(gate.stopped.load(Ordering::SeqCst));
        assert!(!gate.take(Stop::Lifeline), "only the first stop is taken");
        assert_eq!(gate.behind(), Some(Stop::Signal(libc::SIGTERM)));
        assert!(matches!(
            failed(&gate, "boom".to_owned()),
            Ended::Stopped(Stop::Signal(libc::SIGTERM))
        ));
        // No other test spawns a child from the pipe's making to its hang-up, since a child may be given the write end and hold it open ([`SPAWN`]).
        let _spawning = SPAWN.lock().unwrap_or_else(PoisonError::into_inner);
        let (reader, writer) = std::io::pipe().expect("a pipe");
        let lifeline = Gate::default();
        let _ = lifeline
            .lifeline
            .set(File::from(std::os::fd::OwnedFd::from(reader)));
        assert_eq!(lifeline.behind(), None, "an open lifeline is no stop");
        drop(writer);
        assert_eq!(lifeline.behind(), Some(Stop::Lifeline));
        assert_eq!(lifeline.taken(), None, "yielding to it takes nothing");
    }

    /// A gate whose lifeline has hung up with no watcher to take that stop.
    fn hung_up_gate() -> Gate {
        // As in `a_failure_yields_to_a_stop_taken_before_it_is_sent`, no other test's child is given the write end.
        let _spawning = SPAWN.lock().unwrap_or_else(PoisonError::into_inner);
        let (reader, writer) = std::io::pipe().expect("a pipe");
        let gate = Gate::default();
        let _ = gate
            .lifeline
            .set(File::from(std::os::fd::OwnedFd::from(reader)));
        drop(writer);
        gate
    }

    /// A run and a plan whose request was cut short, or not read at all, by a caller that has closed its lifeline end as the lifeline's stop, though no watcher has taken it; with no stop they end as the request's failure.
    #[test]
    fn a_run_and_a_plan_whose_request_does_not_read_yield_to_the_hung_up_lifeline() {
        let (tx, rx) = mpsc::channel::<Event>();
        let cut_short = || Ok("{\"format\": \"ams-sweep-run-request/1\", ".to_owned());
        let unread = || Err("-: it does not read".to_owned());
        for read in [cut_short, unread] {
            let gate = hung_up_gate();
            assert!(matches!(
                run_request(read(), &gate, &rx, &tx),
                Err(Ended::Stopped(Stop::Lifeline))
            ));
            assert!(matches!(
                plan_text(read(), &gate),
                Err(Ended::Stopped(Stop::Lifeline))
            ));
            let open = Gate::default();
            assert!(matches!(
                run_request(read(), &open, &rx, &tx),
                Err(Ended::Failed(_))
            ));
            assert!(matches!(plan_text(read(), &open), Err(Ended::Failed(_))));
        }
    }

    /// A unit that fails ends the run as its failure, or, when a stop was taken and has not reached the main thread by the end of the grace, as that stop.
    #[test]
    fn a_units_failure_yields_to_a_stop_taken_and_not_yet_sent() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/sweep-run-unit/failure");
        let _ = std::fs::remove_dir_all(&directory);
        let (mut request, work, _) = published_run(&directory);
        request.unit_program = Some(directory.join("no-such-program"));
        request.relink_lock = directory.join("relink.lock");
        let (tx, rx) = mpsc::channel::<Event>();
        let ended = run_pool(&request, &work, &Gate::default(), &rx, &tx);
        assert!(
            matches!(ended, Err(Ended::Failed(error)) if error.contains("no-such-program")),
            "the unit's failure stands"
        );
        let gate = Gate::default();
        assert!(gate.take(Stop::Signal(libc::SIGTERM)));
        let ended = run_pool(&request, &work, &gate, &rx, &tx);
        assert!(matches!(
            ended,
            Err(Ended::Stopped(Stop::Signal(libc::SIGTERM)))
        ));
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// A stop taken before the publication keeps the write from running and is given back; once the publication has begun no stop is taken, and none is given back after it.
    #[test]
    fn a_stop_taken_before_the_publication_keeps_it_from_running_and_none_is_taken_after() {
        let gate = Gate::default();
        assert!(gate.take(Stop::Lifeline));
        let mut ran = false;
        assert_eq!(gate.publish(|| ran = true), Err(Stop::Lifeline));
        assert!(!ran, "nothing is written once a stop was taken");
        let gate = Gate::default();
        assert_eq!(gate.publish(|| 7), Ok(7));
        assert!(!gate.take(Stop::Signal(libc::SIGINT)));
        assert_eq!(gate.taken(), None);
        assert!(!gate.stopped.load(Ordering::SeqCst));
    }

    /// A conform request over the toy alphabet at maximum length 1, its facts and summary in `directory`, with every unit cut and a result for each that shaped every text it was given.
    fn published_run(directory: &Path) -> (Request, Work, Collected) {
        std::fs::create_dir_all(directory).expect("the scratch directory is makeable");
        let facts = directory.join("facts.json");
        let alphabet: Vec<String> = TOY.iter().map(u32::to_string).collect();
        std::fs::write(
            &facts,
            format!(
                "{{\"format\": \"ams-sweep-facts/2\", \"alphabet\": [{}]}}",
                alphabet.join(", ")
            ),
        )
        .expect("the facts are writable");
        let text = format!(
            r#"{{"format": "ams-sweep-run-request/2", "driver": "conform", "spec": "spec.json", "facts": {:?}, "font": "/b/Senior-Regular.otf", "summary": {:?}, "jobs": 1, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": "/r/.ams-sweep-relink.lock", "unit_program": null, "configs": {CONFIGS}, "overlay_max_length": 1, "cosmetic_max_length": 1, "combined_max_length": 5, "texts": {}}}"#,
            facts.to_string_lossy(),
            directory.join("summary.json").to_string_lossy(),
            exhaustive(1, "{}")
        );
        let request = parse_request(&text).expect("a whole request");
        let work = cut(&request, &AtomicBool::new(false)).expect("cut");
        let results = work
            .units
            .iter()
            .map(|unit| {
                Some(ConfigResult {
                    config: request.configs[unit.config].name.clone(),
                    sequences: unit.texts,
                    shaping_runs: unit.texts,
                    ..ConfigResult::default()
                })
            })
            .collect();
        let collected = Collected {
            results,
            peaks: Vec::new(),
            width: 1,
        };
        (request, work, collected)
    }

    /// The publication's two sides, with the stop taken by a hook at the boundary and not by timing: a stop a watcher takes just before the summary's write, and has not yet sent to the main thread, ends the run as that stop with no summary written; one taken just after the write is not taken, and the run answers with its summary in place.
    #[test]
    fn a_stop_before_the_summary_wins_and_one_after_it_is_not_taken() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/sweep-run-unit/boundary");
        let _ = std::fs::remove_dir_all(&directory);
        let (request, work, collected) = published_run(&directory);
        let gate = Gate::default();
        let before = |at: Boundary| {
            if at == Boundary::BeforeSummary {
                assert!(gate.take(Stop::Signal(libc::SIGTERM)));
            }
        };
        let ended = finish(&request, &work, &collected, &gate, &before);
        assert!(matches!(
            ended,
            Err(Ended::Stopped(Stop::Signal(libc::SIGTERM)))
        ));
        assert!(
            !request.summary.exists(),
            "a stop before the summary writes none"
        );
        let gate = Gate::default();
        let tried = std::cell::Cell::new(false);
        let after = |at: Boundary| {
            if at == Boundary::AfterSummary {
                tried.set(true);
                assert!(
                    !gate.take(Stop::Signal(libc::SIGTERM)),
                    "a stop after the summary is not taken"
                );
            }
        };
        let answer = finish(&request, &work, &collected, &gate, &after);
        assert!(matches!(&answer, Ok(line) if line.starts_with("{\"format\":\"ams-sweep-run/1\"")));
        assert!(tried.get(), "a stop was tried after the summary");
        assert!(request.summary.is_file(), "the summary is in place");
        assert_eq!(gate.taken(), None);
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// The acceptance configurations in `conform.ACCEPTANCE_CONFIGS` order, as `sweep_run_exec.config_entries` lists them for a spec whose sets all settle but ss06's.
    const CONFIGS: &str = r#"[
        {"name": "default", "roster": "settlement", "features": [], "settle_features": [], "cosmetic": false, "overlay": false},
        {"name": "ss03", "roster": "settlement", "features": ["ss03"], "settle_features": ["ss03"], "cosmetic": false, "overlay": false},
        {"name": "ss04", "roster": "settlement", "features": ["ss04"], "settle_features": ["ss04"], "cosmetic": false, "overlay": false},
        {"name": "ss05", "roster": "settlement", "features": ["ss05"], "settle_features": ["ss05"], "cosmetic": false, "overlay": false},
        {"name": "ss03+ss05", "roster": "settlement", "features": ["ss03", "ss05"], "settle_features": ["ss03", "ss05"], "cosmetic": false, "overlay": false},
        {"name": "ss07", "roster": "settlement", "features": ["ss07"], "settle_features": ["ss07"], "cosmetic": false, "overlay": false},
        {"name": "ss10", "roster": "overlay", "features": ["ss10"], "settle_features": ["ss10"], "cosmetic": false, "overlay": true},
        {"name": "ss06", "roster": "cosmetic", "features": ["ss06"], "settle_features": [], "cosmetic": true, "overlay": false},
        {"name": "ss06+ss07", "roster": "cosmetic", "features": ["ss06", "ss07"], "settle_features": ["ss07"], "cosmetic": true, "overlay": false}
    ]"#;

    /// A three-symbol alphabet, as code points.
    const TOY: [u32; 3] = [0x61, 0x62, 0x63];

    fn request_text(texts: &str, extra: &str) -> String {
        format!(
            r#"{{"format": "ams-sweep-run-request/2", "driver": "deep", "spec": "spec.json", "facts": "facts.json", "font": "/b/Senior-Regular.otf", "summary": "/b/deep_sweep_summary.json", "jobs": 4, "memo_windows": 7, "settlement_flags": ["--candidacy-prospect"], "report_seconds": 1200.0, "relink_lock": "/r/.ams-sweep-relink.lock", "unit_program": null, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "combined_max_length": 5, "texts": {texts}{extra}}}"#
        )
    }

    fn request(texts: &str) -> Request {
        parse_request(&request_text(texts, "")).expect("a whole request")
    }

    fn exhaustive(max_length: usize, triggers: &str) -> String {
        format!(r#"{{"kind": "exhaustive", "max_length": {max_length}, "triggers": {triggers}}}"#)
    }

    fn summary(units: &[Unit], request: &Request) -> Vec<(String, Option<char>, u64)> {
        units
            .iter()
            .map(|unit| {
                (
                    request.configs[unit.config].name.clone(),
                    unit.last.and_then(char::from_u32),
                    unit.texts,
                )
            })
            .collect()
    }

    /// `test_the_units_are_the_overlay_whole_then_each_settlement_configuration_by_last_symbol`: the overlay whole, then each cosmetic configuration whole, then each settlement configuration once per symbol in the alphabet's order, an overlay unit shaping its two lengths, a cosmetic one its three and a settlement unit one text in every alphabet's worth of each length.
    #[test]
    fn the_units_are_the_overlay_and_cosmetic_configurations_whole_then_each_settlement_unit() {
        let request = request(&exhaustive(4, "{}"));
        let Texts::Exhaustive {
            max_length,
            triggers,
        } = &request.texts
        else {
            unreachable!("exhaustive")
        };
        let units = sweep_units(&request, &TOY, *max_length, triggers).expect("units");
        let mut expected = vec![
            ("ss10".to_owned(), None, 3 + 9),
            ("ss06".to_owned(), None, 3 + 9 + 27),
            ("ss06+ss07".to_owned(), None, 3 + 9 + 27),
        ];
        for config in ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"] {
            for symbol in ['a', 'b', 'c'] {
                expected.push((config.to_owned(), Some(symbol), 1 + 3 + 9 + 27));
            }
        }
        assert_eq!(summary(&units, &request), expected);
        assert_eq!(
            config_texts(&request, &TOY, 4, triggers).expect("counts"),
            [120, 120, 120, 120, 120, 120, 12, 39, 39]
        );
    }

    /// `test_settlement_units_go_largest_first_and_units_of_one_size_keep_their_order` and `test_a_unit_with_trigger_letters_counts_the_texts_that_contain_one`: ss03's ·a unit and every unit of a configuration without trigger letters shape all 40 texts that end in their symbol, ss04's ·a unit the 36 that hold ·b or ·c, ss03's ·b and ·c units the 25 that hold ·a, largest first, and each configuration's units sum to its count, every text that holds one of its letters.
    #[test]
    fn units_with_trigger_letters_count_the_texts_that_hold_one_and_go_largest_first() {
        let request = request(&exhaustive(4, r#"{"ss03": [[97]], "ss04": [[99, 98]]}"#));
        let Texts::Exhaustive { triggers, .. } = &request.texts else {
            unreachable!("exhaustive")
        };
        assert_eq!(triggers, &[(1, vec![vec![97]]), (2, vec![vec![98, 99]])]);
        let units = sweep_units(&request, &TOY, 4, triggers).expect("units");
        let found = summary(&units, &request);
        assert_eq!(
            found[..3].iter().map(|unit| unit.2).collect::<Vec<_>>(),
            [12, 39, 39]
        );
        let settlement = &found[3..];
        assert!(settlement.windows(2).all(|pair| pair[0].2 >= pair[1].2));
        assert_eq!(
            settlement[settlement.len() - 3..],
            [
                ("ss04".to_owned(), Some('a'), 36),
                ("ss03".to_owned(), Some('b'), 25),
                ("ss03".to_owned(), Some('c'), 25),
            ]
        );
        assert_eq!(settlement.iter().filter(|unit| unit.2 == 40).count(), 15);
        let ss03_unit = units
            .iter()
            .find(|unit| unit.config == 1 && unit.last == Some(98))
            .expect("ss03's ·b unit");
        assert_eq!(ss03_unit.triggers, [[97]]);
        assert_eq!(
            config_texts(&request, &TOY, 4, triggers).expect("counts"),
            [120, 90, 116, 120, 120, 120, 12, 39, 39]
        );
        assert_eq!(
            unit_arguments(&request, ss03_unit).expect("arguments"),
            [
                "sweep-font",
                "spec.json",
                "facts.json",
                "/b/Senior-Regular.otf",
                "--max-length=4",
                "--config=ss03",
                "--last=U+0062",
                "--features=ss03",
                "--settle-features=ss03",
                "--triggers=U+0061",
                "--memo-windows=7",
                "--candidacy-prospect",
                "--progress",
            ]
        );
        assert_eq!(
            unit_arguments(&request, &units[0]).expect("the overlay's arguments"),
            [
                "sweep-font",
                "spec.json",
                "facts.json",
                "/b/Senior-Regular.otf",
                "--max-length=2",
                "--config=ss10",
                "--features=ss10",
                "--candidacy-prospect",
                "--progress",
            ]
        );
        assert_eq!(
            unit_arguments(&request, &units[2]).expect("a cosmetic configuration's arguments"),
            [
                "sweep-font",
                "spec.json",
                "facts.json",
                "/b/Senior-Regular.otf",
                "--max-length=3",
                "--config=ss06+ss07",
                "--features=ss06,ss07",
                "--settle-features=ss07",
                "--memo-windows=7",
                "--candidacy-prospect",
                "--progress",
            ]
        );
    }

    /// [`request_text`]'s request for `driver`, with ss03+ss04 and ss03+ss04+ss07 listed as combined configurations after the acceptance configurations and `combined_max_length` at `longest`.
    fn combined_request(driver: &str, texts: &str, longest: usize) -> Result<Request, String> {
        let combined = r#""cosmetic": true, "overlay": false},
        {"name": "ss03+ss04", "roster": "combined", "features": ["ss03", "ss04"], "settle_features": ["ss03", "ss04"], "cosmetic": false, "overlay": false},
        {"name": "ss03+ss04+ss07", "roster": "combined", "features": ["ss03", "ss04", "ss07"], "settle_features": ["ss03", "ss04", "ss07"], "cosmetic": false, "overlay": false}
    ]"#;
        let mut text = request_text(texts, "")
            .replace("\"cosmetic\": true, \"overlay\": false}\n    ]", combined)
            .replace(
                "\"combined_max_length\": 5",
                &format!("\"combined_max_length\": {longest}"),
            );
        if driver == "conform" {
            text = text
                .replace("\"driver\": \"deep\"", "\"driver\": \"conform\"")
                .replace("\"memo_windows\": 7", "\"memo_windows\": null")
                .replace("\"report_seconds\": 1200.0", "\"report_seconds\": null");
        }
        parse_request(&text)
    }

    /// How many texts of `lengths` over `alphabet` hold a letter of each of `groups` and, with `last`, end in it, counted by spelling every text.
    fn brute_force_over(
        alphabet: &[u32],
        groups: &[&[u32]],
        last: Option<u32>,
        lengths: std::ops::RangeInclusive<usize>,
    ) -> u64 {
        let mut texts: Vec<Vec<u32>> = vec![Vec::new()];
        let mut held = 0;
        for length in 1..=*lengths.end() {
            texts = texts
                .iter()
                .flat_map(|text| {
                    alphabet.iter().map(move |symbol| {
                        let mut longer = text.clone();
                        longer.push(*symbol);
                        longer
                    })
                })
                .collect();
            if lengths.contains(&length) {
                held += texts
                    .iter()
                    .filter(|text| {
                        last.is_none_or(|last| text.last() == Some(&last))
                            && groups
                                .iter()
                                .all(|group| text.iter().any(|symbol| group.contains(symbol)))
                    })
                    .count() as u64;
            }
        }
        held
    }

    /// [`brute_force_over`] the [`TOY`] alphabet.
    fn brute_force(
        groups: &[&[u32]],
        last: Option<u32>,
        lengths: std::ops::RangeInclusive<usize>,
    ) -> u64 {
        brute_force_over(&TOY, groups, last, lengths)
    }

    /// The combined units take their places among the settlement units by their texts. Over four letters at maximum length 3 a combined unit shapes fewer texts than a unit of a settlement configuration without triggers and more than any of ss05's, given both groups too, so it stands after the first and before the second, though the request lists the combined configurations last.
    #[test]
    fn a_combined_unit_stands_among_the_settlement_units_by_its_texts() {
        let alphabet = [0x61, 0x62, 0x63, 0x64];
        let texts = exhaustive(
            3,
            r#"{"ss05": [[97], [98]], "ss03+ss04": [[97], [98]], "ss03+ss04+ss07": [[97], [98]]}"#,
        );
        let request = combined_request("deep", &texts, 5).expect("a deep request");
        let Texts::Exhaustive { triggers, .. } = &request.texts else {
            unreachable!("exhaustive")
        };
        let units = sweep_units(&request, &alphabet, 3, triggers).expect("units");
        let own = brute_force_over(&alphabet, &[&[97], &[98]], None, 1..=3);
        let order: Vec<(usize, u64)> = units[3..]
            .iter()
            .map(|unit| (unit.config, unit.texts))
            .collect();
        let (before, rest) = order.split_at(5 * 4);
        assert!(
            before
                .iter()
                .all(|(at, texts)| ![3, 9, 10].contains(at) && *texts > own)
        );
        assert_eq!(rest[..2], [(9, own), (10, own)]);
        assert_eq!(rest.len(), 2 + 4);
        assert!(rest[2..].iter().all(|(at, texts)| *at == 3 && *texts < own));
    }

    /// Each combined configuration is one unit, of the texts that hold a letter of each of its groups; every count, a settlement configuration's with several groups among them, is the one spelling every text gives, and the unit is given one `--triggers=` a group. Both drivers take a combined configuration's groups.
    #[test]
    fn a_combined_configuration_is_one_unit_of_the_texts_that_hold_a_letter_of_each_group() {
        let texts = exhaustive(
            4,
            r#"{"ss05": [[97], [98]], "ss03+ss04": [[98], [97]], "ss03+ss04+ss07": [[97], [98], [99, 97]]}"#,
        );
        let request = combined_request("deep", &texts, 5).expect("a deep request");
        let Texts::Exhaustive { triggers, .. } = &request.texts else {
            unreachable!("exhaustive")
        };
        let units = sweep_units(&request, &TOY, 4, triggers).expect("units");
        assert_eq!(units.len(), 3 + 6 * 3 + 2);
        let groups: [&[u32]; 3] = [&[97], &[98], &[97, 99]];
        for (at, kept) in [(3, &groups[..2]), (9, &groups[..2]), (10, &groups[..])] {
            let own: Vec<&Unit> = units.iter().filter(|unit| unit.config == at).collect();
            for unit in &own {
                assert_eq!(unit.texts, brute_force(kept, unit.last, 1..=4), "{unit:?}");
            }
            let counted = config_texts(&request, &TOY, 4, triggers).expect("counts")[at];
            assert_eq!(counted, brute_force(kept, None, 1..=4));
            assert_eq!(own.iter().map(|unit| unit.texts).sum::<u64>(), counted);
            assert_eq!(own.len(), if at == 3 { 3 } else { 1 });
        }
        let slot = units
            .iter()
            .position(|unit| unit.config == 10)
            .expect("ss03+ss04+ss07's unit");
        assert_eq!(
            unit_arguments(&request, &units[slot]).expect("arguments"),
            [
                "sweep-font",
                "spec.json",
                "facts.json",
                "/b/Senior-Regular.otf",
                "--max-length=4",
                "--config=ss03+ss04+ss07",
                "--features=ss03,ss04,ss07",
                "--settle-features=ss03,ss04,ss07",
                "--triggers=U+0061",
                "--triggers=U+0062",
                "--triggers=U+0061,U+0063",
                "--memo-windows=7",
                "--candidacy-prospect",
                "--progress",
            ]
        );
        assert_eq!(
            describe(&request, &units, slot),
            format!(
                "unit {} of 23 (ss03+ss04+ss07, the texts that hold a letter of each of its trigger groups)",
                slot + 1
            )
        );
        assert_eq!(
            combined_request("conform", &texts, 5).err().as_deref(),
            Some(
                "the conform driver sweeps every text of a settlement configuration, with no triggers, window ceiling or report"
            )
        );
        let texts = exhaustive(4, r#"{"ss03+ss04": [[98], [97]]}"#);
        let conform = combined_request("conform", &texts, 5).expect("a conform request");
        let Texts::Exhaustive { triggers, .. } = &conform.texts else {
            unreachable!("exhaustive")
        };
        assert_eq!(
            config_texts(&conform, &TOY, 4, triggers).expect("counts")[9..],
            [
                brute_force(&groups[..2], None, 1..=4),
                brute_force(&[], None, 1..=4)
            ],
            "a combined configuration with no group shapes every text"
        );
    }

    /// A combined configuration stops at `combined_max_length` however deep the sweep goes, and at the sweep's own maximum length where that is shorter, in its count and in its unit's `--max-length=`.
    #[test]
    fn a_combined_configuration_goes_no_deeper_than_its_own_maximum_length() {
        let texts = exhaustive(4, r#"{"ss03+ss04": [[97], [98]]}"#);
        for (own, longest) in [(3, 3), (4, 4), (5, 4)] {
            let request = combined_request("deep", &texts, own).expect("a deep request");
            let Texts::Exhaustive { triggers, .. } = &request.texts else {
                unreachable!("exhaustive")
            };
            let units = sweep_units(&request, &TOY, 4, triggers).expect("units");
            let unit = units
                .iter()
                .find(|unit| unit.config == 9)
                .expect("ss03+ss04's unit");
            let count = brute_force(&[&[97], &[98]], None, 1..=longest);
            assert_eq!(unit.texts, count);
            let counts = config_texts(&request, &TOY, 4, triggers).expect("counts");
            assert_eq!((counts[0], counts[9]), (120, count));
            assert!(
                unit_arguments(&request, unit)
                    .expect("arguments")
                    .contains(&format!("--max-length={longest}"))
            );
        }
    }

    /// A request out of the shape the module docstring gives, or one asking a configuration for what its sweep cannot take, is refused in words that name what is wrong.
    #[test]
    fn a_request_out_of_shape_is_refused() {
        let good = request_text(&exhaustive(3, "{}"), "");
        assert!(parse_request(&good).is_ok());
        for (from, to, message) in [
            (
                "ams-sweep-run-request/2",
                "ams-sweep-run-request/1",
                "the request is not an ams-sweep-run-request/2 request",
            ),
            (
                "\"jobs\": 4",
                "\"jobs\": 0",
                "jobs is not a count of at least one",
            ),
            (
                "\"jobs\": 4",
                "\"jobs\": 4, \"extra\": 1",
                "the request holds the field \"extra\", which it does not take",
            ),
            (
                "\"memo_windows\": 7",
                "\"memo_windows\": 0",
                "memo_windows is not a count of at least one",
            ),
            (
                "[\"--candidacy-prospect\"]",
                "[\"--no-kern\"]",
                "settlement_flags holds \"--no-kern\", which is no settlement flag",
            ),
            (
                "[\"--candidacy-prospect\"]",
                "[\"--candidacy-prospect\", \"--candidacy-prospect\"]",
                "settlement_flags holds a flag twice",
            ),
            (
                "\"report_seconds\": 1200.0",
                "\"report_seconds\": -1",
                "report_seconds is not a positive number of seconds",
            ),
            (
                "\"features\": [\"ss03\", \"ss05\"], \"settle",
                "\"features\": [\"ss05\", \"ss03\"], \"settle",
                "configs[4].features is not sorted and distinct",
            ),
            (
                "{\"name\": \"ss07\", \"roster\": \"settlement\"",
                "{\"name\": \"ss07\", \"roster\": \"cosmetic\"",
                "configs lists ss10 after a configuration of a later roster",
            ),
            (
                "{\"name\": \"ss04\",",
                "{\"name\": \"ss03\",",
                "configs lists ss03 twice",
            ),
            (
                "\"triggers\": {}",
                "\"triggers\": {\"ss10\": [[97]]}",
                "texts.triggers names ss10, which is no settlement or combined configuration",
            ),
            (
                "\"triggers\": {}",
                "\"triggers\": {\"ss03\": [[55296]]}",
                "texts.triggers.ss03 holds 55296, which is no code point",
            ),
            (
                "\"triggers\": {}",
                "\"triggers\": {\"ss03\": [97]}",
                "texts.triggers.ss03 holds 97, which is no list of letters",
            ),
            (
                "\"triggers\": {}",
                "\"triggers\": {\"ss03\": [[97], []]}",
                "texts.triggers.ss03 holds [], which is no list of letters",
            ),
            (
                "\"triggers\": {}",
                "\"triggers\": {\"ss03\": []}",
                "texts.triggers.ss03 holds 0 groups, not 1 to 64",
            ),
            (
                "\"kind\": \"exhaustive\"",
                "\"kind\": \"every\"",
                "texts is neither an exhaustive nor a targeted mode",
            ),
            (
                "\"driver\": \"deep\"",
                "\"driver\": \"conform\"",
                "the conform driver sweeps every text of a settlement configuration, with no triggers, window ceiling or report",
            ),
        ] {
            assert!(good.contains(from), "{from}");
            assert_eq!(
                parse_request(&good.replacen(from, to, 1)).err().as_deref(),
                Some(message),
                "{to}"
            );
        }
        let targeted = request_text(
            r#"{"kind": "targeted", "build": "/b", "unit_texts": 65536}"#,
            "",
        );
        assert!(matches!(
            parse_request(&targeted).expect("a targeted request").texts,
            Texts::Targeted {
                every_set: false,
                unit_texts: 65_536,
                ..
            }
        ));
        let asked = |value: &str| {
            parse_request(&request_text(
                &format!(
                    r#"{{"kind": "targeted", "build": "/b", "unit_texts": 65536, "every_set": {value}}}"#
                ),
                "",
            ))
        };
        assert!(matches!(
            asked("true").expect("a targeted request").texts,
            Texts::Targeted {
                every_set: true,
                ..
            }
        ));
        assert_eq!(
            asked("false").err().as_deref(),
            Some("texts.every_set is there and is not true")
        );
        let mut cosmetic = request(&exhaustive(3, r#"{"ss03": [[97]]}"#));
        cosmetic.configs[1].cosmetic = true;
        let unit = Unit {
            config: 1,
            last: Some(97),
            texts: 13,
            triggers: vec![vec![97]],
            listed: None,
        };
        assert_eq!(
            unit_arguments(&cosmetic, &unit).err().as_deref(),
            Some(
                "ss03 is a cosmetic configuration, swept whole to its own maximum length: give it no texts, last or triggers"
            )
        );
        cosmetic.configs[1].cosmetic = false;
        cosmetic.configs[1].overlay = true;
        assert_eq!(
            unit_arguments(&cosmetic, &unit).err().as_deref(),
            Some(
                "ss03 is an overlay configuration, which sweeps every text to its own maximum length: give it no texts or triggers"
            )
        );
    }

    fn exemplar(text: &str, kind: &str, rank: u128) -> Exemplar {
        Exemplar {
            text: text.to_owned(),
            position: 0,
            expected: "want".to_owned(),
            got: "got".to_owned(),
            kind: kind.to_owned(),
            length: text.chars().count() as u64,
            rank,
        }
    }

    fn unit_result(
        config: &str,
        texts: &[&str],
        kinds: &[(&str, u64, (u64, u128, u64))],
        modes: &[&str],
    ) -> ConfigResult {
        ConfigResult {
            config: config.to_owned(),
            sequences: texts.len() as u64,
            shaping_runs: texts.len() as u64 * 2,
            by_kind: kinds
                .iter()
                .map(|(kind, count, _)| ((*kind).to_owned(), *count))
                .collect(),
            first_seen: kinds
                .iter()
                .map(|(kind, _, seen)| ((*kind).to_owned(), *seen))
                .collect(),
            exemplars: texts
                .iter()
                .enumerate()
                .map(|(at, text)| {
                    exemplar(
                        text,
                        kinds
                            .get(at % kinds.len().max(1))
                            .map_or("gap", |kind| kind.0),
                        (at as u128) * 7 + u128::from(text.chars().count() as u32),
                    )
                })
                .collect(),
            notes: Vec::new(),
            modes: modes.iter().map(|mode| (*mode).to_owned()).collect(),
        }
    }

    /// The units are collected into their slots whatever order they finish in and merged in slot order, so every finishing order gives one merge: counts summed by kind in the order of each kind's earliest first appearance, the exemplars by length and rank, stably, the first 20 kept, the modes merged and sorted. The configurations then merge into the report in the order given.
    #[test]
    fn every_finishing_order_merges_to_one_result() {
        let units = [
            unit_result(
                "default",
                &["ab", "b"],
                &[("name", 2, (2, 1, 0)), ("gap", 1, (1, 1, 0))],
                &["zwnj"],
            ),
            unit_result("default", &["a"], &[("gap", 4, (1, 0, 1))], &[]),
            unit_result("default", &[], &[], &["alpha"]),
            unit_result(
                "default",
                &["ca", "bb", "ccc"],
                &[("kern", 3, (2, 6, 0)), ("name", 1, (2, 0, 0))],
                &["zwnj"],
            ),
        ];
        let orders: Vec<Vec<usize>> = {
            let mut all = Vec::new();
            for a in 0..4 {
                for b in 0..4 {
                    for c in 0..4 {
                        for d in 0..4 {
                            let order = vec![a, b, c, d];
                            let mut seen = order.clone();
                            seen.sort_unstable();
                            seen.dedup();
                            if seen.len() == 4 {
                                all.push(order);
                            }
                        }
                    }
                }
            }
            all
        };
        assert_eq!(orders.len(), 24);
        let mut merged = Vec::new();
        for order in &orders {
            let mut slots: Vec<Option<ConfigResult>> = vec![None; units.len()];
            for slot in order {
                slots[*slot] = Some(units[*slot].clone());
            }
            let collected: Vec<(String, &ConfigResult)> = slots
                .iter()
                .enumerate()
                .map(|(at, slot)| {
                    (
                        format!("unit {}", at + 1),
                        slot.as_ref().expect("every unit returned"),
                    )
                })
                .collect();
            merged.push(merge_unit_results("default", &collected).expect("one configuration"));
        }
        assert!(merged.windows(2).all(|pair| pair[0] == pair[1]));
        let result = &merged[0];
        assert_eq!((result.sequences, result.shaping_runs), (6, 12));
        assert_eq!(
            result.by_kind,
            [
                ("gap".to_owned(), 5),
                ("name".to_owned(), 3),
                ("kern".to_owned(), 3)
            ]
        );
        assert_eq!(
            result.first_seen,
            [
                ("gap".to_owned(), (1, 0, 1)),
                ("name".to_owned(), (2, 0, 0)),
                ("kern".to_owned(), (2, 6, 0))
            ]
        );
        let texts: Vec<&str> = result
            .exemplars
            .iter()
            .map(|exemplar| exemplar.text.as_str())
            .collect();
        assert_eq!(texts, ["a", "b", "ab", "ca", "bb", "ccc"]);
        assert_eq!(result.modes, ["alpha", "zwnj"]);
        assert_eq!(
            merge_unit_results("ss03", &[("unit 1".to_owned(), &units[0])])
                .err()
                .as_deref(),
            Some("unit 1 answered for default")
        );
        let other = unit_result("ss03", &["c"], &[("name", 1, (1, 2, 0))], &["beta"]);
        let report = merge_conformance_results("/b/Senior-Regular.otf", &[result.clone(), other])
            .expect("one report");
        assert_eq!(report.sequences, 6);
        assert_eq!(report.shaping_runs, 14);
        assert_eq!(
            report.by_kind,
            [
                ("gap".to_owned(), 5),
                ("name".to_owned(), 4),
                ("kern".to_owned(), 3)
            ]
        );
        assert_eq!(report.notes, ["alpha", "beta", "zwnj"]);
        assert_eq!(report.exemplars.len(), 7);
        assert_eq!(
            report.exemplar_lines()[6],
            "ss03 0063 position 0 [name] expected want got got"
        );
    }

    /// A merge keeps the first 20 exemplars of its units' in sweep order, each unit having kept its own first 20.
    #[test]
    fn a_merge_keeps_the_first_twenty_exemplars_in_sweep_order() {
        let texts: Vec<String> = (0..30)
            .map(|at| format!("{}", char::from(b'a' + at % 26)).repeat(1 + usize::from(at / 26)))
            .collect();
        let mut late = ConfigResult {
            config: "default".to_owned(),
            ..ConfigResult::default()
        };
        let mut early = late.clone();
        for (at, text) in texts.iter().enumerate() {
            let target = if at % 2 == 0 { &mut late } else { &mut early };
            target.exemplars.push(exemplar(text, "gap", at as u128));
        }
        let merged = merge_unit_results(
            "default",
            &[("unit 1".to_owned(), &late), ("unit 2".to_owned(), &early)],
        )
        .expect("merged");
        let ranks: Vec<u128> = merged
            .exemplars
            .iter()
            .map(|exemplar| exemplar.rank)
            .collect();
        assert_eq!(ranks, (0..20).collect::<Vec<u128>>());
    }

    /// The report keeps the first 20 exemplars of the configurations' concatenated in the order given, each configuration having kept its own first 20, while its counts cover every divergence; with no configuration it is an empty pass.
    #[test]
    fn a_report_keeps_the_first_twenty_exemplars_of_the_configurations_in_their_order() {
        let texts: Vec<String> = (0..40)
            .map(|at| format!("{}", char::from(b'a' + at % 26)).repeat(1 + usize::from(at / 26)))
            .collect();
        let configs: Vec<ConfigResult> = [("default", 7_usize), ("ss03", 25), ("ss04", 4)]
            .iter()
            .scan(0, |start, (config, count)| {
                let mut result = ConfigResult {
                    config: (*config).to_owned(),
                    by_kind: vec![("gap".to_owned(), *count as u64)],
                    ..ConfigResult::default()
                };
                result.exemplars = texts[*start..*start + count]
                    .iter()
                    .take(EXEMPLAR_LIMIT)
                    .map(|text| exemplar(text, "gap", 0))
                    .collect();
                *start += count;
                Some(result)
            })
            .collect();
        let report =
            merge_conformance_results("/b/Senior-Regular.otf", &configs).expect("one report");
        let kept: Vec<(String, String)> = report
            .exemplars
            .iter()
            .map(|(config, exemplar)| (config.clone(), exemplar.text.clone()))
            .collect();
        let expected: Vec<(String, String)> = texts[..20]
            .iter()
            .enumerate()
            .map(|(at, text)| {
                (
                    (if at < 7 { "default" } else { "ss03" }).to_owned(),
                    text.clone(),
                )
            })
            .collect();
        assert_eq!(kept, expected);
        assert_eq!(report.by_kind, [("gap".to_owned(), 36)]);
        assert_eq!(report.divergences(), Ok(36));
        let empty =
            merge_conformance_results("/b/Senior-Regular.otf", &[]).expect("an empty report");
        assert_eq!(
            (empty.sequences, empty.shaping_runs, empty.divergences()),
            (0, 0, Ok(0))
        );
        assert!(empty.exemplars.is_empty() && empty.notes.is_empty());
    }

    /// The counts file's variable is the one the review corpus's copies count on, which the engine suite ties to `output_sink`'s.
    #[test]
    fn the_summary_is_counted_on_the_review_corpuss_counts_file() {
        assert_eq!(OUTPUT_COUNTS_ENV, crate::review_corpus::OUTPUT_COUNTS_ENV);
    }

    /// The summary file is `json.dumps(indent=2)` and a newline, its strings ASCII with `\u` escapes, an empty mapping or list written `{}` or `[]`.
    #[test]
    fn the_summary_file_is_written_in_jsons_indented_form() {
        let report = Report {
            font: "/b/Sénior Regular.otf".to_owned(),
            sequences: 10,
            shaping_runs: 25,
            by_kind: vec![("split-length".to_owned(), 2), ("gap".to_owned(), 1)],
            exemplars: Vec::new(),
            notes: vec![
                "settlement omits ZWNJ slots; comparing with ZWNJ slots dropped".to_owned(),
            ],
        };
        assert_eq!(
            report.file_text().expect("a summary"),
            "{\n  \"font\": \"/b/S\\u00e9nior Regular.otf\",\n  \"sequences\": 10,\n  \"shaping_runs\": 25,\n  \"divergences\": 3,\n  \"divergences_by_kind\": {\n    \"split-length\": 2,\n    \"gap\": 1\n  },\n  \"pass\": false,\n  \"notes\": [\n    \"settlement omits ZWNJ slots; comparing with ZWNJ slots dropped\"\n  ]\n}\n"
        );
        let clean = Report {
            font: "/b/Senior-Regular.otf".to_owned(),
            ..Report::default()
        };
        assert_eq!(
            clean.file_text().expect("a summary"),
            "{\n  \"font\": \"/b/Senior-Regular.otf\",\n  \"sequences\": 0,\n  \"shaping_runs\": 0,\n  \"divergences\": 0,\n  \"divergences_by_kind\": {},\n  \"pass\": true,\n  \"notes\": []\n}\n"
        );
    }

    /// A unit's answer is read with its counts by kind and its first appearances in the order the unit gives them, and a rank past a `u64`.
    #[test]
    fn a_units_answer_keeps_its_kinds_order_and_its_large_ranks() {
        let answer = br#"{"config":"ss03","sequences":3,"shaping_runs":4,"divergences_by_kind":{"split":1,"gap":2},"first_seen":{"split":[2,5,0],"gap":[13,123456789012345678901234,1]},"exemplars":[{"text":"\u00b7\ue650","position":-1,"expected":"e","got":"g","kind":"split","length":2,"rank":5}],"modes":["m"]}"#;
        let result = decode_result(answer).expect("an answer");
        assert_eq!(
            result.by_kind,
            [("split".to_owned(), 1), ("gap".to_owned(), 2)]
        );
        assert_eq!(
            result.first_seen[1].1,
            (13, 123_456_789_012_345_678_901_234, 1)
        );
        assert_eq!(result.exemplars[0].text, "\u{b7}\u{e650}");
        assert_eq!(result.exemplars[0].position, -1);
        assert!(decode_result(b"{\"config\":\"x\"}").is_err());
    }

    /// The command line takes one request, at most one lifeline and `--plan`.
    #[test]
    fn the_command_line_takes_a_request_a_lifeline_and_plan() {
        let words =
            |line: &[&str]| -> Vec<String> { line.iter().map(|word| (*word).to_owned()).collect() };
        let line = words(&["-", "--lifeline=/dev/fd/5", "--plan"]);
        let command = plan_command(&line).expect("a whole line");
        assert_eq!(
            (command.request, command.lifeline, command.plan),
            ("-", Some("/dev/fd/5"), true)
        );
        for refused in [
            vec![],
            vec!["a", "b"],
            vec!["a", "--lifeline="],
            vec!["a", "--plan", "--plan"],
            vec!["a", "--jobs=4"],
        ] {
            assert!(plan_command(&words(&refused)).is_none(), "{refused:?}");
        }
    }

    /// A count from a unit is summed with `checked_add`: two units of one configuration whose counts of a kind, or whose shaping runs, pass what a count holds between them fail the run naming the second unit and the field, and a count the summary cannot write, past `i64::MAX`, is refused, never clamped.
    #[test]
    fn counts_past_what_a_count_holds_fail_the_run() {
        let huge = 1u64 << 63;
        let mut one = unit_result("default", &[], &[("k", huge, (1, 0, 0))], &[]);
        let two = one.clone();
        assert_eq!(
            merge_unit_results(
                "default",
                &[
                    (
                        "unit 4 of 21 (default, the texts that end in U+E650)".to_owned(),
                        &one
                    ),
                    (
                        "unit 5 of 21 (default, the texts that end in U+E651)".to_owned(),
                        &two
                    )
                ]
            )
            .err()
            .as_deref(),
            Some(
                "unit 5 of 21 (default, the texts that end in U+E651): its \"k\" count, 9223372036854775808, summed with what came before it, passes what a count holds"
            )
        );
        one.by_kind.clear();
        one.first_seen.clear();
        one.shaping_runs = u64::MAX;
        let runs = ConfigResult {
            shaping_runs: 1,
            ..one.clone()
        };
        assert_eq!(
            merge_unit_results(
                "default",
                &[("unit 1".to_owned(), &one), ("unit 2".to_owned(), &runs)]
            )
            .err()
            .as_deref(),
            Some(
                "unit 2: its shaping_runs, 1, summed with what came before it, passes what a count holds"
            )
        );
        let single =
            merge_unit_results("default", &[("unit 1".to_owned(), &two)]).expect("one unit");
        let report =
            merge_conformance_results("/b/Senior-Regular.otf", std::slice::from_ref(&single))
                .expect("a report");
        assert_eq!(report.divergences(), Ok(huge));
        assert_eq!(
            report.file_text().err().as_deref(),
            Some("the summary's \"k\" count, 9223372036854775808, is more than it writes")
        );
        assert_eq!(
            merge_conformance_results(
                "/b/Senior-Regular.otf",
                &[
                    single.clone(),
                    ConfigResult {
                        config: "ss03".to_owned(),
                        ..single
                    }
                ]
            )
            .err()
            .as_deref(),
            Some(
                "ss03's merged result: its \"k\" count, 9223372036854775808, summed with what came before it, passes what a count holds"
            )
        );
    }

    /// A panic on a unit's thread ends that unit as a failure carrying the panic's message, which the main loop handles as any unit's failure: every unit killed and the run ended 1.
    #[test]
    fn a_panic_on_a_units_thread_is_that_unit_failing() {
        let hook = std::panic::take_hook();
        std::panic::set_hook(Box::new(|_| {}));
        let ended = unit_end(|| panic!("the walk fell over"));
        let formatted = unit_end(|| panic!("{} units", 3));
        std::panic::set_hook(hook);
        assert!(
            matches!(ended, UnitEnd::Failed(message) if message == "the unit's thread panicked: the walk fell over")
        );
        assert!(
            matches!(formatted, UnitEnd::Failed(message) if message == "the unit's thread panicked: 3 units")
        );
        assert!(matches!(
            unit_end(|| UnitEnd::Cancelled),
            UnitEnd::Cancelled
        ));
    }

    /// A unit's stderr is read a line at a time, a line past the ceiling cut there with what was cut counted, and a last line without a newline read too; its failure keeps the first and the last lines and counts those between.
    #[test]
    fn a_units_stderr_is_kept_to_its_first_and_last_lines() {
        let mut lines = Vec::new();
        read_lines(&b"[p] shaped 3\nabcdefgh\n\nlast"[..], 5, |line| {
            lines.push(line)
        });
        assert_eq!(
            lines,
            [
                "[p] s [… 7 bytes left out]",
                "abcde [… 3 bytes left out]",
                "",
                "last"
            ]
        );
        let mut errors = ErrorLines::default();
        assert!(errors.is_empty());
        for at in 0..(2 * ERROR_LINES_KEPT + 10) {
            errors.push(format!("line {at}"));
        }
        let joined = errors.joined();
        let kept: Vec<&str> = joined.lines().collect();
        assert_eq!(kept.len(), 2 * ERROR_LINES_KEPT + 1);
        assert_eq!(kept[0], "line 0");
        assert_eq!(kept[ERROR_LINES_KEPT], "[… 10 lines left out …]");
        assert_eq!(
            kept.last(),
            Some(&format!("line {}", 2 * ERROR_LINES_KEPT + 9).as_str())
        );
    }

    /// A unit's answer is kept to the ceiling and read to its end beyond it, saying that more came.
    #[test]
    fn a_units_answer_is_kept_to_its_ceiling() {
        assert_eq!(read_answer(&mut &b"{}\n"[..], 8), (b"{}\n".to_vec(), false));
        assert_eq!(
            read_answer(&mut &b"0123456789"[..], 8),
            (b"01234567".to_vec(), true)
        );
        let long = vec![b'a'; 300_000];
        let (kept, past) = read_answer(&mut &long[..], 100_000);
        assert_eq!((kept.len(), past), (100_000, true));
    }
}
