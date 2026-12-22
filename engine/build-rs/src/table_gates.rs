//! `ams-build table-gates`: the checks a build makes of its tables alone, beside the glyph chain: the string replay (`ams-kernel replay-strings`), then the rule witnesses (`ams-kernel witness-rules`), and beside both the walks of the shipped settlement order (`ams-kernel replay-emitted`, one process a configuration). Each stage writes its summary beside the tables. A whole build makes them inside its own process ([`crate::run_build`]).
//!
//! # The request
//!
//! `ams-build table-gates <request> [--timings]` reads one JSON object, [`request::FORMAT`], at a path that may be a pipe the caller hands the binary (`/dev/fd/<number>`), holding exactly these fields, no object in it holding a key twice:
//!
//! - `kernel`, `relink_lock` and `spec`: as in a table build's request ([`crate::table_build`]). The dump goes to each kernel through a pipe.
//! - `directory`: where the build's tables are and the summaries go.
//! - `configs`: the configurations, in the order the summaries list them; `settlement_configs`: every settlement configuration, which `configs` must name too, since the replay's record is read back as a full replay's base for all of them.
//! - `every_set`, the one field a request may leave out: true for gates that check the table `every-set` as well, which covers every combination of the stylistic sets and is no configuration, after the configurations' wherever tables are listed.
//! - `inputs`: the stamp every windows head must carry.
//! - `structure`: the replay's structure stamp (`run_build.replay_structure_stamp`), and `runes`, each rune's digest (`fingerprint.rune_digests`), in the order the record lists them. Every rune of the spec must have one.
//! - `max_length`: how long a text the replay walks (`run_build_exec.REPLAY_MAX_LENGTH`).
//! - `shipped`: the shipped order in the form `after-tables` writes it ([`crate::after_tables::Shipped`]), a file or a pipe, or null for a chain that stopped before its emission made one, which walks nothing and is answered as a stage that did not run. It must hold a context for each of the tables and no other: a context no walk covers is one nothing has checked.
//! - `threads`: `{"replay", "witnesses", "walks"}`, how many configurations each stage checks at once, and `modes`, the settlement flags. The widths are the caller's to derive.
//! - `seconds`: `{"replay", "witnesses", "walk", "relink", "grace"}`, how long each stage's kernel and each other wait lasts at most ([`crate::table_build::request::Limits`]).
//!
//! No summary may be a file the run reads, its staging name may be none either, no two of the files it writes may be one, however either is spelled, and what stands at a summary's path must be a regular file, no link ([`own_outputs`]). That is checked before anything is written.
//!
//! # The run
//!
//! Every configuration's head and head file are read first and held to their form, the stamp and each other ([`crate::tables::read_gate_table`]); a table the build never committed fails the run there. The kernels read the rules from the settlement tables (`settlement-<config>.tsv`), and each is told the hash of the ones its head lines hold (`--settlement-sha256=`), so that one refuses a table of any other bytes before it checks anything, and the message says which table was written over since its build ([`Gates::written_over`]): only the replay holds the rules' outcomes to anything, and a run whose replay has no text to walk would otherwise pass one edited there. Two sequences run at once:
//!
//! 1. **The replay**, over the texts [`narrow::families`] picks from the record the last replay left, none of them when nothing moved since. A window the rules and the engine settle differently, or one the engine refuses, is a finding. The record, `replay_summary.json`, is written either way, always whole and new, so its modification time says when the replay ran. With `every_set`, a second kernel then replays the combinations of the sets that no configuration is (`--rules=every-set`): it settles each one's texts by the dump, with the sets on, and holds them to the one table, over the texts that name a letter each of its sets changes, since a smaller combination answers for the rest. A combination with no such text is an error on a walk of every text, which would check nothing of it, and is answered for by the last full walk on one narrowed to some families. A rule that only a combination needs may be reached by no text of `max_length`, so the table's own walk of its rows (**The walks**) is a part of its check and not a repeat of this one. That walk holds the shipped order to the table, and not the table to the rune files, so a mistake in deriving the table's spec that shows only under a combination, in a text longer than `max_length`, is outside these gates: `ams-build check-sets`, which every build runs over the derived spec before its tables ([`crate::set_projection`]), and the deep sweep at length 5, when it covers the combinations, answer for it. The record names those combinations, and one that names others is no base for a narrowed walk. **The witnesses** follow a replay that found nothing, that table's certificates among them: each rule must fire on its certificate, and each one that does not is a failure in `witness_summary.json`.
//! 2. **The walks**, one a table, once the caller has the shipped order, up to `threads.walks` at once, taken up in the order of the tables. The first in that order whose rows the shipped order answers differently is the finding, and `emitted_order_summary.json` lists the ones before it. No walk is taken up once an earlier one has ended without passing; one that is under way by then runs to its end, and only its lines tell of it, and in a whole build its kernel's peaks ([`crate::run_build`]).
//!
//! The last two summaries are left in place when the file there already holds the same bytes, and counted ([`crate::kern_inventory::replace_output`]). A stage whose kernel fails or answers what it was not asked writes no summary: only a check that ran is recorded. An answer passes only when its counts are the ones the request implies ([`Gates::counted_texts`], [`witnessed`], [`walked`]).
//!
//! # The lines
//!
//! With `--timings`, on stderr as they happen: `[phase]` for each stage as it starts, the kernels' own `[t]` lines, `[t] replay_strings` with the replay's scope, `[t] rule_witnesses` with its counts, `[t] emitted_order[<config>]` with each walk's, and `[t] emitted_order`.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-table-gates/1", …}` ([`ANSWER_FORMAT`]):
//!
//! - `refused`: null when every check passed, else the first finding in the order replay, witnesses, shipped order, as `{"class", "message"}`: the exception `run_build` raises for it and its message;
//! - `stages`: `{"replay", "witnesses", "shipped_order"}`, each `"passed"`, `"refused"` for a finding, `"failed"` or `"not run"` ([`Stage`]): the tables passed every check only when all three say `"passed"`. A `shipped` that is null leaves the shipped order not run with `refused` null, a replay that found something leaves the witnesses not run, and a stage that did not run leaves in place whatever summary an earlier run wrote. A replay with no text to walk passes on the record it is narrowed by;
//! - `lines`: the `[t]` lines;
//! - `replay`: null when it walked nothing or found something, else `{"walks", "resident", "footprint"}`, how many configurations it walked at once and its kernel's peaks in bytes; `combinations`: the same of the combinations' replay, there only when it ran and found nothing; `witnesses`: null or that kernel's peaks; `driver`: this process's.
//!
//! `ams-build table-gates --plan <request>` runs no kernel and writes nothing but its answer, `{"format": "ams-table-gates-plan/1", "imports", "families", "closure"}`: the tables' imports digest, the families a replay would walk (null for every text), and each rune with the runes its records read.
//!
//! # Errors
//!
//! A finding exits 0, with `refused` in the answer. A usage mistake exits 2 with the usage. Everything else exits 1 with `ams-build: ` and a message on stderr and nothing on stdout, the first failure in the same order as the findings; a finding of an earlier check comes before the failure of a later one. A stop signal kills and reaps every kernel and exits with 128 and the signal's number, whatever failed after it ([`Watch::verdict`]). The one thing an exit other than 0 may leave on stdout is the beginning of an answer whose reader stopped taking it, with no newline at its end, since what a pipe has taken cannot be taken back: the exit status says whether there is an answer.

pub mod narrow;
pub mod request;

use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};

use ams_kernel::every_set;
use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::after_tables::{self, Reached, Shipped, Untold};
use crate::kern_inventory::{self, OUTPUT_COUNTS_ENV, STAGING_SUFFIX};
use crate::kernel_proc;
use crate::markers::EVERY_SET;
use crate::pyjson::{self, Json};
use crate::table_build::ask::{self, Input, Question, Reply};
use crate::table_build::watch::{self, Failure, Watch};
use crate::table_build::{self, Lines, Peaks, REQUEST_LIMIT};
use crate::tables::{self, GateTable, TablePaths};
use crate::windows_parts::{self, INPUTS_STAMP};
use request::Request;

pub const ANSWER_FORMAT: &str = "ams-table-gates/1";
pub const PLAN_FORMAT: &str = "ams-table-gates-plan/1";
/// The replay's record (`run_build.REPLAY_SUMMARY`), the witness stage's summary and the shipped-order walks'.
pub const REPLAY_SUMMARY: &str = "replay_summary.json";
pub const WITNESS_SUMMARY: &str = "witness_summary.json";
pub const EMITTED_SUMMARY: &str = "emitted_order_summary.json";
/// How many failures `witness_summary.json` lists across configurations.
const LISTED_FAILURES: usize = 50;

/// What the command line asks for.
#[derive(Debug, PartialEq, Eq)]
struct Asked<'a> {
    request: &'a str,
    timings: bool,
    plan: bool,
}

/// Reads the arguments, or returns the line that names the mistake, if one does.
fn asked(rest: &[String]) -> Result<Asked<'_>, Option<String>> {
    let (mut timings, mut plan) = (false, false);
    let mut positionals = Vec::new();
    for argument in rest {
        match argument.as_str() {
            "--timings" => timings = true,
            "--plan" => plan = true,
            flag if flag.starts_with('-') => return Err(Some(format!("unknown flag {flag}"))),
            request => positionals.push(request),
        }
    }
    match positionals.as_slice() {
        [request] if !(plan && timings) => Ok(Asked {
            request,
            timings,
            plan,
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
    let request = request::parse(&text).map_err(|error| format!("{}: {error}", asked.request))?;
    let grace = request.seconds.grace;
    watch.set_grace(grace);
    let (spec, _) = watch::read_input("the spec dump", &request.spec, grace)?;
    let log = Log::new(asked.timings, grace);
    if asked.plan {
        let gates = Gates::new(&request, &spec, watch, &log)?;
        return table_build::write_answer(&gates.plan(), grace);
    }
    let shipped = match &request.shipped {
        None => None,
        Some(path) => {
            let (bytes, _) = watch::read_input("the shipped order", path, grace)?;
            Some(request::parse_shipped(&bytes).map_err(|error| format!("{path}: {error}"))?)
        }
    };
    own_outputs(asked.request, &request)?;
    let gates = Gates::new(&request, &spec, watch, &log)?;
    watch.begin()?;
    let mut ended = gates.run(move || shipped);
    let refused = decided(&mut ended, watch)?;
    table_build::write_answer(&ended.json(refused, &log.kept()), grace)
}

/// The answer's `refused` for gates that ended as `ended`, once no stop can undo it, or the failure the run ends by.
fn decided(ended: &mut Ended, watch: &Watch) -> Result<Json, Failure> {
    watch.proceed(true)?;
    match ended.first_red() {
        None => Ok(Json::Null),
        Some(Red::Failed(failure)) => Err(failure),
        Some(Red::Found { class, message }) => Ok(Json::Object(vec![
            ("class".to_owned(), Json::str(class)),
            ("message".to_owned(), Json::str(&message)),
        ])),
    }
}

/// Is called with a summary's name once it holds what this run's check came to, written or left in place, on the thread that put it there, before that thread does anything more.
pub type Placed<'a> = &'a (dyn Fn(&'static str) + Sync);

/// The run's lines, written whole one after another whichever thread writes them, and the `[t]` lines kept for the answer.
pub struct Log {
    lines: Lines,
    kept: Mutex<Vec<String>>,
}

impl Log {
    pub fn new(timings: bool, limit: Duration) -> Self {
        Self {
            lines: Lines { timings, limit },
            kept: Mutex::new(Vec::new()),
        }
    }

    fn say(&self, line: &str) -> Result<(), String> {
        let _held = self.kept.lock().unwrap_or_else(PoisonError::into_inner);
        if self.lines.timings {
            self.lines.write(line)?;
        }
        Ok(())
    }

    pub fn phase(&self, name: &str) -> Result<(), String> {
        self.say(&format!("[phase] {name}"))
    }

    pub fn timing(&self, label: &str, took: Duration, tail: &str) -> Result<(), String> {
        let mut kept = self.kept.lock().unwrap_or_else(PoisonError::into_inner);
        let line = self.lines.timing(label, took, tail)?;
        kept.push(line);
        Ok(())
    }

    /// Writes a kernel's `[t]` lines.
    fn forward(&self, lines: &[String]) -> Result<(), String> {
        let mut kept = self.kept.lock().unwrap_or_else(PoisonError::into_inner);
        if self.lines.timings && !lines.is_empty() {
            self.lines.write(&lines.join("\n"))?;
        }
        kept.extend_from_slice(lines);
        Ok(())
    }

    /// The `[t]` lines so far.
    pub fn kept(&self) -> Vec<String> {
        self.kept
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }
}

/// The paths of one configuration's tables the gates read, but for its windows parts.
pub fn table_paths(directory: &Path, config: &str) -> TablePaths {
    let at = |name: String| directory.join(name).to_string_lossy().into_owned();
    TablePaths {
        config: config.to_owned(),
        head: at(windows_parts::head_name(&windows_parts::windows_output(
            config,
        ))),
        head_file: at(format!("windows-{config}.head.json.gz")),
        joins: at(format!("joins-{config}.tsv")),
    }
}

/// The settlement table of one configuration.
fn settlement_table(directory: &Path, config: &str) -> PathBuf {
    directory.join(format!("settlement-{config}.tsv"))
}

/// Holds the run to the rule of the module docstring's **The request**, over the request at `request_name`.
pub fn own_outputs(request_name: &str, request: &Request) -> Result<(), String> {
    let directory = Path::new(&request.directory);
    let mut reads: Vec<(String, PathBuf)> = vec![
        ("the request".to_owned(), request_name.into()),
        ("spec".to_owned(), (&request.spec).into()),
        ("kernel".to_owned(), (&request.kernel).into()),
        ("relink_lock".to_owned(), (&request.relink_lock).into()),
    ];
    reads.extend(
        request
            .shipped
            .iter()
            .map(|path| ("shipped".to_owned(), path.into())),
    );
    for config in &request.tables {
        let paths = table_paths(directory, config);
        let mut files = vec![
            PathBuf::from(paths.head),
            paths.head_file.into(),
            settlement_table(directory, config),
        ];
        let output = windows_parts::windows_output(config);
        // A head that does not read fails the run once the tables are read.
        if let Ok(Some(head)) = windows_parts::read_head(directory, &output) {
            files.extend(head.parts().map(|part| directory.join(&part.name)));
        }
        reads.extend(
            files
                .into_iter()
                .map(|file| (format!("{config}'s tables"), file)),
        );
    }
    let dangling = |what: &str, path: &Path| {
        format!(
            "{what} names {}, a symbolic link to no file, which could become a link to one the run writes",
            path.display()
        )
    };
    let mut known: Vec<(Reached, String)> = Vec::new();
    for (what, path) in reads {
        match after_tables::reached(&path) {
            Ok(Some(found)) => known.push((found, format!("{what} ({})", path.display()))),
            // One that is not there or cannot be told is left to its reader.
            Ok(None) | Err(Untold::Error(_)) => {}
            Err(Untold::Dangling) => {
                return Err(dangling(&what, &path));
            }
        }
    }
    for (name, inode) in after_tables::own_streams() {
        let stream = Reached {
            inode: Some(inode),
            places: Vec::new(),
        };
        known.push((stream, format!("the run's own {name}")));
    }
    let mut own = |found: Reached, path: &Path| {
        if let Some((_, other)) = known.iter().find(|(held, _)| held.is(&found)) {
            return Err(format!(
                "{} is written, and it and {other} are one file",
                path.display()
            ));
        }
        known.push((found, path.display().to_string()));
        Ok(())
    };
    if let Some(counts) = std::env::var_os(OUTPUT_COUNTS_ENV).filter(|path| !path.is_empty()) {
        let path = Path::new(&counts);
        match after_tables::reached(path) {
            Ok(Some(found)) => own(found, path)?,
            // Nothing is appended to a counts file that is not there.
            Ok(None) | Err(Untold::Error(_)) => {}
            Err(Untold::Dangling) => return Err(dangling(OUTPUT_COUNTS_ENV, path)),
        }
    }
    for name in [REPLAY_SUMMARY, WITNESS_SUMMARY, EMITTED_SUMMARY] {
        let path = directory.join(name);
        let staging = directory.join(format!("{name}{STAGING_SUFFIX}"));
        match std::fs::symlink_metadata(&path) {
            Ok(meta) if !meta.is_file() => {
                return Err(format!(
                    "{} is not a regular file, where the run writes a file of its own",
                    path.display()
                ));
            }
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
                return Err(format!("{}: {error}", path.display()));
            }
            _ => {}
        }
        for path in [path, staging] {
            let found = after_tables::staging_entry(&path)
                .map_err(|error| format!("{}: {error}", path.display()))?;
            own(found, &path)?;
        }
    }
    Ok(())
}

/// How a stage ends that does not pass.
#[derive(Debug, PartialEq, Eq)]
pub enum Red {
    /// A finding, as the exception `run_build` raises for it.
    Found {
        class: &'static str,
        message: String,
    },
    /// The stage did not run, or not to its end.
    Failed(Failure),
}

impl From<Failure> for Red {
    fn from(failure: Failure) -> Self {
        Self::Failed(failure)
    }
}

impl From<String> for Red {
    fn from(message: String) -> Self {
        Self::Failed(Failure::Error(message))
    }
}

/// What one stage came to, as the answer's `stages` gives it.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Stage {
    #[default]
    NotRun,
    Passed,
    Refused,
    /// It was started and did not come to its end, or answered what does not add up.
    Failed,
}

impl Stage {
    /// What a stage that ran came to.
    fn of(red: Option<&Red>) -> Self {
        match red {
            None => Self::Passed,
            Some(Red::Found { .. }) => Self::Refused,
            Some(Red::Failed(_)) => Self::Failed,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::NotRun => "not run",
            Self::Passed => "passed",
            Self::Refused => "refused",
            Self::Failed => "failed",
        }
    }
}

/// What each stage came to.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Stages {
    pub replay: Stage,
    pub witnesses: Stage,
    pub shipped_order: Stage,
}

impl Stages {
    pub fn json(self) -> Json {
        let stages = [
            ("replay", self.replay),
            ("witnesses", self.witnesses),
            ("shipped_order", self.shipped_order),
        ];
        let named = stages.map(|(name, stage)| (name.to_owned(), Json::str(stage.name())));
        Json::Object(named.into())
    }
}

/// What the gates came to: the red that ended the replay and the witnesses, the walks' own, and what the answer gives of their kernels.
#[derive(Debug, Default)]
pub struct Ended {
    pub chain: Option<Red>,
    pub emitted: Option<Red>,
    pub stages: Stages,
    /// How many configurations the replay walked at once, and its peaks.
    pub replay: Option<(usize, Peaks)>,
    /// The same of the replay of the combinations of the stylistic sets, `None` for gates that have none to replay.
    pub combinations: Option<(usize, Peaks)>,
    pub witnesses: Option<Peaks>,
    /// The peaks of each walk that ended clean, in the configurations' order.
    pub walks: Vec<(String, Peaks)>,
}

impl Ended {
    /// Gates that `failure` ended before their first kernel.
    pub fn failed(failure: Failure) -> Self {
        Self {
            chain: Some(Red::Failed(failure)),
            stages: Stages {
                replay: Stage::Failed,
                ..Stages::default()
            },
            ..Self::default()
        }
    }

    /// The first red in the order replay, witnesses, shipped order, which a whole build tells after the packing's.
    pub fn first_red(&mut self) -> Option<Red> {
        self.chain.take().or(self.emitted.take())
    }

    /// The answer's `replay`, and after it `combinations` when there is one to tell.
    pub fn replays_json(&self) -> Vec<(&'static str, Json)> {
        let told = |(walks, peaks): (usize, Peaks)| {
            let Json::Object(mut members) = peaks.json() else {
                unreachable!("peaks are an object")
            };
            members.insert(0, ("walks".to_owned(), Json::count(walks)));
            Json::Object(members)
        };
        let replay = ("replay", self.replay.map_or(Json::Null, told));
        let combinations = self.combinations.map(|held| ("combinations", told(held)));
        std::iter::once(replay).chain(combinations).collect()
    }

    fn json(&self, refused: Json, lines: &[String]) -> Json {
        let mut members = vec![
            ("format".to_owned(), Json::str(ANSWER_FORMAT)),
            ("refused".to_owned(), refused),
            ("stages".to_owned(), self.stages.json()),
            (
                "lines".to_owned(),
                Json::strs(lines.iter().map(String::as_str)),
            ),
        ];
        let replays = self.replays_json().into_iter();
        members.extend(replays.map(|(name, held)| (name.to_owned(), held)));
        members.extend([
            (
                "witnesses".to_owned(),
                self.witnesses.map_or(Json::Null, Peaks::json),
            ),
            ("driver".to_owned(), Peaks::own().json()),
        ]);
        Json::Object(members)
    }
}

/// The gates over one build's tables, which [`Gates::new`] has read.
pub struct Gates<'a> {
    request: &'a Request,
    spec: &'a [u8],
    symbols: narrow::Symbols,
    closure: narrow::Closure,
    /// The combinations of the stylistic sets that no configuration is, each with the groups of runes its texts name one of each of. None unless the request asks for the table `every-set`.
    combinations: Vec<Combination>,
    /// In the order of the request's tables.
    tables: Vec<GateTable>,
    watch: &'a Watch,
    log: &'a Log,
    placed: Placed<'a>,
}

/// A combination of the stylistic sets by its token, with its groups ([`every_set::text_groups`]).
type Combination = (String, Vec<Vec<String>>);

/// The combinations of the sets of `index` that the table `every-set` answers for and none of `configs` is.
fn combinations_of(index: &SpecIndex, configs: &[String]) -> Result<Vec<Combination>, String> {
    let named = |group: Vec<Sym>| {
        let runes = group.into_iter();
        runes.map(|rune| index.resolve(rune).to_owned()).collect()
    };
    every_set::combinations(index)
        .into_iter()
        .filter(|(token, _)| !configs.contains(token))
        .map(|(token, sets)| {
            let groups = every_set::text_groups(index, &sets)?;
            Ok((token, groups.into_iter().map(named).collect()))
        })
        .collect()
}

/// What a replay walks: its configurations, or the combinations of the stylistic sets, which are held to the table `every-set`.
enum Replayed {
    Configs,
    Combinations,
}

/// One configuration's name with its counts, in the order they are written.
type Counted = (String, Vec<(&'static str, u64)>);

fn int(value: u64) -> Result<Json, String> {
    i64::try_from(value)
        .map(Json::Int)
        .map_err(|_| format!("{value} is past every count a summary holds"))
}

/// `{config: {count: …}}`, each configuration's `failures` after its counts when there are any to list.
fn counts_json(counted: &[Counted], failures: Option<&[Vec<String>]>) -> Result<Json, String> {
    let mut members = Vec::new();
    for (place, (config, counts)) in counted.iter().enumerate() {
        let mut fields = Vec::new();
        for (name, value) in counts {
            fields.push(((*name).to_owned(), int(*value)?));
        }
        if let Some(failures) = failures {
            let listed = failures[place].iter().map(String::as_str);
            fields.push(("failures".to_owned(), Json::strs(listed)));
        }
        members.push((config.clone(), Json::Object(fields)));
    }
    Ok(Json::Object(members))
}

/// The counts `members` holds at `names`.
fn counts_of(
    verb: &str,
    members: &Map<String, Value>,
    names: &[&'static str],
) -> Result<Vec<(&'static str, u64)>, String> {
    names
        .iter()
        .map(|name| Ok((*name, ask::count_at(verb, members, name)?)))
        .collect()
}

/// Holds the configurations `answers` name to `configs`, in their order.
fn answered_for(
    verb: &str,
    answers: &[Map<String, Value>],
    configs: &[String],
) -> Result<(), String> {
    let named: Vec<&str> = answers
        .iter()
        .map(|answer| answer["config"].as_str().unwrap_or("no configuration"))
        .collect();
    if named == configs {
        return Ok(());
    }
    Err(format!(
        "{verb} answered for {} where {} were asked for",
        pyjson::repr_texts(&named),
        pyjson::repr_texts(configs)
    ))
}

/// Holds one configuration's witness counts to each other and to `table`: every rule is witnessed or a failure, or none is because the certificates are not one a rule; the guards are among the witnessed; and a table that passes holds a rule, and as many as its head line and its certificates.
fn witnessed(
    config: &str,
    counts: &[(&'static str, u64)],
    failures: usize,
    table: &GateTable,
) -> Result<(), String> {
    let [(_, rules), (_, witnessed), (_, guards)] = *counts else {
        unreachable!("three counts were read")
    };
    let failed = failures as u64;
    let certificates = table.certificates.len() as u64;
    let adds_up = if certificates == rules {
        witnessed.checked_add(failed) == Some(rules)
    } else {
        witnessed == 0 && failed == 1
    };
    let passes = failed > 0 || (rules > 0 && rules == table.rules as u64);
    if adds_up && passes && guards <= witnessed {
        return Ok(());
    }
    Err(format!(
        "witness-rules answered {config} with rules={rules} witnessed={witnessed} guards={guards} and {failed} failures, over {certificates} certificates and a head of {} rules, which do not add up",
        table.rules
    ))
}

/// Holds one walk's counts to each other and to the rows of its `base` and `segments`: every row of a base with no segment is walked, a segment replaces, adds or drops rows, the rows with an open slot are among them, and the ones whose continuations were searched among those.
fn walked(
    config: &str,
    counts: &[(&'static str, u64)],
    base: u64,
    segments: &[u64],
) -> Result<(), String> {
    let [(_, rows), (_, per_member), (_, open_rows), (_, continued)] = *counts else {
        unreachable!("four counts were read")
    };
    let moved = segments
        .iter()
        .try_fold(0u64, |sum, rows| sum.checked_add(*rows));
    let rows_fit = moved.is_some_and(|moved| {
        rows >= base.saturating_sub(moved) && rows <= base.saturating_add(moved)
    });
    if rows > 0 && rows_fit && per_member <= rows && open_rows <= rows && continued <= open_rows {
        return Ok(());
    }
    Err(format!(
        "replay-emitted answered {config} with rows={rows} checked_per_member={per_member} open_rows={open_rows} continued={continued}, over a base of {base} rows and segments of {segments:?}, which do not add up"
    ))
}

/// The failures `witness_summary.json` lists across configurations, the first [`LISTED_FAILURES`] in their order.
fn first_listed(failures: &[Vec<String>]) -> Vec<&str> {
    let every = failures.iter().flatten().map(String::as_str);
    every.take(LISTED_FAILURES).collect()
}

/// How many rules `order` holds: its lines but the header comment and the column names. An order that ends inside a line or holds no rule is refused.
fn rules_of(order: &str) -> Result<u64, String> {
    if !order.is_empty() && !order.ends_with('\n') {
        return Err("the shipped order's last line has no end".to_owned());
    }
    let lines = order.bytes().filter(|byte| *byte == b'\n').count();
    match lines.checked_sub(2) {
        None | Some(0) => Err("the shipped order holds no rule".to_owned()),
        Some(rules) => Ok(rules as u64),
    }
}

/// A walk's counts and its number of parts, or its finding.
enum Walk {
    Clean(Counted, Peaks),
    Found(String),
}

impl<'a> Gates<'a> {
    /// Reads the spec dump and every configuration's head, as the module docstring's **The run** says.
    pub fn new(
        request: &'a Request,
        spec: &'a [u8],
        watch: &'a Watch,
        log: &'a Log,
    ) -> Result<Self, Failure> {
        Self::over(request, spec, watch, log, &|_| {}, || {
            let directory = Path::new(&request.directory);
            table_build::each(&request.tables, |config| {
                tables::read_gate_table(&table_paths(directory, config), &request.inputs)
            })
        })
    }

    /// Reads the spec dump, and takes what each configuration's head line holds from `tables`: of a caller whose heads are not committed yet, the lines it is about to commit. Neither the replay nor the witnesses read a head, and each walk reads its configuration's from the disk once `shipped` ([`Gates::run`]) has returned.
    pub fn over(
        request: &'a Request,
        spec: &'a [u8],
        watch: &'a Watch,
        log: &'a Log,
        placed: Placed<'a>,
        tables: impl FnOnce() -> Result<Vec<GateTable>, String>,
    ) -> Result<Self, Failure> {
        let at = |error: String| format!("{}: {error}", request.spec);
        let text = std::str::from_utf8(spec).map_err(|error| at(error.to_string()))?;
        let parsed = ams_kernel::parse::parse_spec(text).map_err(|error| at(error.to_string()))?;
        let index = SpecIndex::new(parsed);
        let closure = narrow::rune_closure(&index);
        if let Some(rune) = closure
            .keys()
            .find(|rune| !request.runes.iter().any(|(held, _)| held == *rune))
        {
            return Err(Failure::Error(format!(
                "runes holds no digest of {rune}, a rune of the spec, so no edit to it could be seen"
            )));
        }
        let symbols = narrow::Symbols::of(&index).map_err(at)?;
        let combinations = if request.every_set() {
            combinations_of(&index, &request.configs).map_err(at)?
        } else {
            Vec::new()
        };
        drop(index);
        let tables = tables()?;
        // A kernel that opened a pipe here would wait for a writer until its limit.
        for config in &request.tables {
            let path = settlement_table(Path::new(&request.directory), config);
            let at = |why: &dyn std::fmt::Display| format!("{}: {why}", path.display());
            if !std::fs::metadata(&path)
                .map_err(|error| at(&error))?
                .is_file()
            {
                return Err(at(&"not a regular file").into());
            }
        }
        Ok(Self {
            request,
            spec,
            symbols,
            closure,
            combinations,
            tables,
            watch,
            log,
            placed,
        })
    }

    /// The flag that has a kernel refuse a settlement table of `config` that does not hold its head line's rules, byte for byte.
    fn held(&self, config: &str) -> String {
        let mut tables = self.request.tables.iter().zip(&self.tables);
        let (_, table) = tables
            .find(|(named, _)| *named == config)
            .expect("a table of the request");
        format!("--settlement-sha256={config}={}", table.settlement)
    }

    fn imports(&self) -> String {
        let configs = self.request.tables.iter().map(String::as_str);
        let imports = self.tables.iter().map(|table| table.imports.as_slice());
        narrow::imports_digest(configs.zip(imports))
    }

    /// The families whose texts this replay walks, [`narrow::families`] over the record beside the tables.
    fn families(&self, imports: &str) -> Option<Vec<String>> {
        let record = narrow::read_record(&self.directory().join(REPLAY_SUMMARY));
        let request = self.request;
        narrow::families(
            &self.closure,
            record.as_ref(),
            &request.structure,
            &request.runes,
            imports,
            &self.combination_names(),
        )
    }

    fn combination_names(&self) -> Vec<String> {
        let combinations = self.combinations.iter();
        combinations.map(|(token, _)| token.clone()).collect()
    }

    fn directory(&self) -> &Path {
        Path::new(&self.request.directory)
    }

    /// The answer of `--plan`.
    fn plan(&self) -> Json {
        let names =
            |names: &mut dyn Iterator<Item = &String>| Json::strs(names.map(String::as_str));
        let imports = self.imports();
        let families = self.families(&imports);
        let closure = self
            .closure
            .iter()
            .map(|(name, reads)| (name.clone(), names(&mut reads.iter())))
            .collect();
        Json::Object(vec![
            ("format".to_owned(), Json::str(PLAN_FORMAT)),
            ("imports".to_owned(), Json::Str(imports)),
            (
                "families".to_owned(),
                families.map_or(Json::Null, |held| names(&mut held.iter())),
            ),
            ("closure".to_owned(), Json::Object(closure)),
        ])
    }

    /// Runs the replay and the witnesses on this thread and the walks on another, which waits for `shipped`: the shipped order once the glyph chain has made it, or `None` once it has stopped without one. `shipped` must return when the chain ends, whichever way it ends. A panic on this thread is the red of the stage it is in, and what came before it and the walks' own stand.
    pub fn run(&self, shipped: impl FnOnce() -> Option<Shipped> + Send) -> Ended {
        let mut ended = Ended::default();
        std::thread::scope(|scope| {
            let walks = scope.spawn(|| {
                let mut peaks = Vec::new();
                (self.emitted_stage(shipped, &mut peaks), peaks)
            });
            let chain = catch_unwind(AssertUnwindSafe(|| self.chain(&mut ended)));
            ended.chain = chain
                .unwrap_or_else(|_| Err("the table gates panicked".to_owned().into()))
                .err();
            let (walked, peaks) = walks.join().unwrap_or_else(|_| {
                let message = "the thread of the shipped-order walks panicked".to_owned();
                (Err(message.into()), Vec::new())
            });
            ended.stages.shipped_order = match &walked {
                Ok(false) => Stage::NotRun,
                Ok(true) => Stage::Passed,
                Err(red) => Stage::of(Some(red)),
            };
            (ended.emitted, ended.walks) = (walked.err(), peaks);
        });
        ended
    }

    fn question<'q>(&'q self, verb: &'q str, kernel: Duration) -> Question<'q> {
        Question {
            verb,
            kernel: Path::new(&self.request.kernel),
            relink_lock: Path::new(&self.request.relink_lock),
            limits: self.request.seconds.limits(kernel),
            allocator: false,
            timings: true,
            finds: false,
        }
    }

    /// The replay and then the witnesses, each with its lines. A stage is failed from its start until it says what it came to, so it is told as that when a panic ends it.
    fn chain(&self, ended: &mut Ended) -> Result<(), Red> {
        ended.stages.replay = Stage::Failed;
        let replayed = self.replay_stage(ended);
        ended.stages.replay = Stage::of(replayed.as_ref().err());
        replayed?;
        ended.stages.witnesses = Stage::Failed;
        let witnessed = self.witness_stage(ended);
        ended.stages.witnesses = Stage::of(witnessed.as_ref().err());
        witnessed
    }

    fn replay_stage(&self, ended: &mut Ended) -> Result<(), Red> {
        let log = self.log;
        log.phase("replay_strings")?;
        let began = Instant::now();
        let (families, error) = self.replay(ended)?;
        let scope = families
            .as_ref()
            .map_or("scope=full", |_| "scope=narrowed")
            .to_owned();
        let own = Peaks {
            resident: Peaks::own().resident,
            footprint: None,
        };
        let tail: Vec<String> = std::iter::once(scope).chain(own.tokens()).collect();
        log.timing("replay_strings", began.elapsed(), &tail.join(" "))?;
        let texts = families.map_or("every text".to_owned(), |families| {
            format!("{} families", families.len())
        });
        log.say(&format!(
            "replay_strings: maximum length {}, {texts}",
            self.request.max_length
        ))?;
        if let Some(error) = error {
            return Err(Red::Found {
                class: "SystemExit",
                message: format!("the string replay found the tables incomplete: {error}"),
            });
        }
        Ok(())
    }

    fn witness_stage(&self, ended: &mut Ended) -> Result<(), Red> {
        let log = self.log;
        log.phase("rule_witnesses")?;
        let began = Instant::now();
        let (totals, failed) = self.witnesses(ended)?;
        let peaks = Peaks {
            footprint: None,
            ..ended.witnesses.unwrap_or_default()
        };
        let tail: Vec<String> = totals.into_iter().chain(peaks.tokens()).collect();
        log.timing("rule_witnesses", began.elapsed(), &tail.join(" "))?;
        if failed > 0 {
            return Err(Red::Found {
                class: "WitnessError",
                message: format!(
                    "{failed} rule(s) whose certificate does not fire them; see {}",
                    self.directory().join(WITNESS_SUMMARY).display()
                ),
            });
        }
        Ok(())
    }

    /// `failure`, of a kernel that reads the settlement tables of `configs`, with the word that a table was written over for each one whose bytes are not the ones its head line was written with. The kernel names two hashes, which do not say how they came to differ.
    fn written_over(&self, failure: Failure, configs: &[String]) -> Failure {
        let Failure::Error(mut message) = failure else {
            return failure;
        };
        for (config, table) in self.request.tables.iter().zip(&self.tables) {
            let path = settlement_table(self.directory(), config);
            let other =
                |bytes: Vec<u8>| table_build::hex(&sha2::Sha256::digest(bytes)) != table.settlement;
            if configs.contains(config) && std::fs::read(&path).is_ok_and(other) {
                message.push_str(&format!(
                    "; {} was written over after the build that wrote it",
                    path.display()
                ));
            }
        }
        Failure::Error(message)
    }

    /// Holds one configuration's replay counts to how many texts a walk of the ones that name a rune of each of `groups` takes and leaves out ([`narrow::Symbols::split`]). A walk meets a text and settles a window, but for a combination's on a walk `narrowed` to some families, which may have no text of its own among theirs. Which texts it took is the kernel's word.
    fn counted_texts(
        &self,
        config: &str,
        counts: &[(&'static str, u64)],
        groups: &[&[String]],
        narrowed: bool,
    ) -> Result<(), String> {
        let [(_, texts), (_, windows), (_, skipped)] = *counts else {
            unreachable!("three counts were read")
        };
        let longest = self.request.max_length;
        let split = self.symbols.split(longest, groups);
        let empty = texts == 0 && windows == 0;
        if empty && !narrowed && split == Some((texts, skipped)) {
            return Err(format!(
                "no text of up to {longest} symbols names a letter of every set of {config}, so a full walk checks nothing of it"
            ));
        }
        if (empty || (texts > 0 && windows > 0)) && split == Some((texts, skipped)) {
            return Ok(());
        }
        let wanted = split.map_or_else(
            || "texts past counting".to_owned(),
            |(texts, skipped)| format!("texts={texts} skipped={skipped}"),
        );
        Err(format!(
            "replay-strings answered {config} with texts={texts} windows={windows} skipped={skipped} on a {} walk, over {} symbols up to length {}, which come to {wanted}",
            if narrowed { "narrowed" } else { "full" },
            self.symbols.count(),
            self.request.max_length
        ))
    }

    /// Walks the texts naming `families`, or every text, of the configurations or of the combinations, as `replayed` says, and returns each one's counts, or the finding.
    fn walk_strings(
        &self,
        replayed: &Replayed,
        families: Option<&[String]>,
        ended: &mut Ended,
    ) -> Result<Result<Vec<Counted>, String>, Failure> {
        const VERB: &str = "replay-strings";
        let request = self.request;
        let (configs, groups): (Vec<String>, Vec<&[Vec<String>]>) = match replayed {
            Replayed::Configs => (
                request.configs.clone(),
                request.configs.iter().map(|_| [].as_slice()).collect(),
            ),
            Replayed::Combinations => {
                let groups = self
                    .combinations
                    .iter()
                    .map(|(_, groups)| groups.as_slice());
                (self.combination_names(), groups.collect())
            }
        };
        let question = Question {
            allocator: true,
            finds: true,
            ..self.question(VERB, request.seconds.replay)
        };
        let arguments = |paths: &[String]| {
            let mut words = vec![
                paths[0].clone(),
                request.directory.clone(),
                format!("--configs={}", configs.join(",")),
                format!("--max-length={}", request.max_length),
                format!("--threads={}", request.threads.replay),
            ];
            words.push("--answer-groups".to_owned());
            match replayed {
                Replayed::Configs => words.extend(configs.iter().map(|config| self.held(config))),
                Replayed::Combinations => {
                    words.extend([format!("--rules={EVERY_SET}"), self.held(EVERY_SET)]);
                }
            }
            words.extend(request.modes.iter().cloned());
            words.extend(families.map(|families| format!("--families={}", families.join(","))));
            words.push("--timings".to_owned());
            words
        };
        let inputs = vec![("the spec".to_owned(), Input::Bytes(self.spec))];
        let watch = self.watch.branch();
        let read = match replayed {
            Replayed::Configs => configs.clone(),
            Replayed::Combinations => vec![EVERY_SET.to_owned()],
        };
        let asked = ask::ask(question, inputs, None, arguments, &watch);
        let answer = match asked.map_err(|failure| self.written_over(failure, &read))? {
            Reply::Finding(finding) => return Ok(Err(finding)),
            Reply::Answer(answer) => answer,
        };
        let names = ["texts", "windows", "skipped"];
        let answers = ask::json_lines(
            VERB,
            &answer.stdout,
            &["config", "texts", "windows", "skipped", "symbols", "groups"],
        )?;
        answered_for(VERB, &answers, &configs)?;
        let mut counted = Vec::new();
        for ((config, groups), members) in configs.iter().zip(groups).zip(&answers) {
            let counts = counts_of(VERB, members, &names)?;
            let groups: Vec<&[String]> = groups.iter().map(Vec::as_slice).chain(families).collect();
            let read = (&members["symbols"], &members["groups"]);
            if Some(read)
                != self
                    .symbols
                    .read(&groups)
                    .as_ref()
                    .map(|(count, read)| (count, read))
            {
                return Err(Failure::Error(format!(
                    "replay-strings answered {config} for texts that name other letters than it was asked to walk: symbols={} groups={}",
                    read.0, read.1
                )));
            }
            self.counted_texts(config, &counts, &groups, families.is_some())?;
            counted.push((config.clone(), counts));
        }
        self.log.forward(&answer.lines)?;
        let width = usize::try_from(request.threads.replay).unwrap_or(usize::MAX);
        let told = Some((width.min(configs.len()), answer.peaks));
        match replayed {
            Replayed::Configs => ended.replay = told,
            Replayed::Combinations => ended.combinations = told,
        }
        Ok(Ok(counted))
    }

    /// The replay and its record, the configurations' and then, once it has found nothing, the combinations'. Returns the families it walked and its finding.
    #[allow(clippy::type_complexity)] // two options, each what the caller tells apart
    fn replay(&self, ended: &mut Ended) -> Result<(Option<Vec<String>>, Option<String>), Failure> {
        let request = self.request;
        let imports = self.imports();
        let families = self.families(&imports);
        let walks = families
            .as_ref()
            .is_none_or(|families| !families.is_empty());
        let mut walked = |replayed: Replayed, any: bool| match walks && any {
            false => Ok((Vec::new(), None)),
            true => self
                .walk_strings(&replayed, families.as_deref(), ended)
                .map(|walked| match walked {
                    Ok(counted) => (counted, None),
                    Err(finding) => (Vec::new(), Some(finding)),
                }),
        };
        let (counted, mut error) = walked(Replayed::Configs, true)?;
        let mut combined = Vec::new();
        if error.is_none() {
            (combined, error) = walked(Replayed::Combinations, !self.combinations.is_empty())?;
        }
        if combined.is_empty() {
            let names = self.combination_names().into_iter();
            combined = names.map(|token| (token, Vec::new())).collect();
        }
        let runes = request
            .runes
            .iter()
            .map(|(name, digest)| (name.clone(), Json::str(digest)))
            .collect();
        let mut summary = vec![
            ("format".to_owned(), Json::str(narrow::REPLAY_FORMAT)),
            (
                "max_length".to_owned(),
                Json::Int(i64::from(request.max_length)),
            ),
            (
                "families".to_owned(),
                families.as_ref().map_or(Json::Null, |families| {
                    Json::strs(families.iter().map(String::as_str))
                }),
            ),
            ("walked".to_owned(), Json::Bool(walks)),
            ("configs".to_owned(), counts_json(&counted, None)?),
        ];
        if request.every_set() {
            let covered = counts_json(&combined, None)?;
            summary.push((narrow::COMBINATIONS.to_owned(), covered));
        }
        summary.extend([
            ("structure".to_owned(), Json::str(&request.structure)),
            ("runes".to_owned(), Json::Object(runes)),
            ("imports".to_owned(), Json::Str(imports)),
            ("pass".to_owned(), Json::Bool(error.is_none())),
            ("error".to_owned(), Json::optional_str(error.as_deref())),
        ]);
        let summary = Json::Object(summary);
        self.watch.check()?;
        kern_inventory::put_fresh(
            &self.directory().join(REPLAY_SUMMARY).to_string_lossy(),
            (pyjson::indented(&summary, 2) + "\n").as_bytes(),
        )?;
        (self.placed)(REPLAY_SUMMARY);
        Ok((families, error))
    }

    /// Writes a summary that is left in place when it holds the same bytes.
    fn write_summary(&self, name: &'static str, summary: &Json) -> Result<(), Failure> {
        self.watch.check()?;
        kern_inventory::replace_output(
            &self.directory().join(name).to_string_lossy(),
            (pyjson::indented(summary, 2) + "\n").as_bytes(),
            kern_inventory::put_fresh,
        )?;
        (self.placed)(name);
        Ok(())
    }

    /// A configuration's certificates as the kernel reads them: a line a rule, its tokens separated by tabs. A token that would not read back as itself is refused.
    fn certificates_text(config: &str, certificates: &[Vec<String>]) -> Result<String, String> {
        let mut text = String::new();
        for tokens in certificates {
            if let Some(token) = tokens
                .iter()
                .find(|token| token.is_empty() || token.contains(['\t', '\n', '\r']))
            {
                return Err(format!(
                    "{config}'s head holds a certificate with the token {token:?}, which names no letter or boundary"
                ));
            }
            text.push_str(&tokens.join("\t"));
            text.push('\n');
        }
        Ok(text)
    }

    /// The witnesses and their summary. Returns the tokens of the stage's line but its peak, and how many rules failed, the summary's listed ones at most.
    fn witnesses(&self, ended: &mut Ended) -> Result<(Vec<String>, usize), Failure> {
        const VERB: &str = "witness-rules";
        let request = self.request;
        let mut texts = Vec::new();
        for (config, table) in request.tables.iter().zip(&self.tables) {
            texts.push(Self::certificates_text(config, &table.certificates)?);
        }
        let mut inputs = vec![("the spec".to_owned(), Input::Bytes(self.spec))];
        for (config, text) in request.tables.iter().zip(&texts) {
            let label = format!("{config}'s certificates");
            inputs.push((label, Input::Bytes(text.as_bytes())));
        }
        let arguments = |paths: &[String]| {
            let mut words = vec![
                paths[0].clone(),
                request.directory.clone(),
                format!("--configs={}", request.configs.join(",")),
            ];
            words.extend(request.every_set().then(|| format!("--{EVERY_SET}")));
            words.extend(request.tables.iter().map(|config| self.held(config)));
            let certificates = request.tables.iter().zip(&paths[1..]);
            words.extend(
                certificates.map(|(config, path)| format!("--certificates={config}={path}")),
            );
            words.push(format!("--threads={}", request.threads.witnesses));
            words.extend(request.modes.iter().cloned());
            words.push("--timings".to_owned());
            words
        };
        let question = self.question(VERB, request.seconds.witnesses);
        let watch = self.watch.branch();
        let answer = ask::ask(question, inputs, None, arguments, &watch)
            .map_err(|failure| self.written_over(failure, &request.tables))?
            .clean();
        self.log.forward(&answer.lines)?;
        let names = ["rules", "witnessed", "guards"];
        let answers = ask::json_lines(
            VERB,
            &answer.stdout,
            &["config", "rules", "witnessed", "guards", "failures"],
        )?;
        answered_for(VERB, &answers, &request.tables)?;
        let (mut counted, mut failures) = (Vec::new(), Vec::new());
        for ((config, members), table) in request.tables.iter().zip(&answers).zip(&self.tables) {
            let counts = counts_of(VERB, members, &names)?;
            let listed = members["failures"].as_array().and_then(|items| {
                items
                    .iter()
                    .map(|item| item.as_str().map(str::to_owned))
                    .collect::<Option<Vec<String>>>()
            });
            let listed = listed.ok_or_else(|| {
                format!("{VERB} answered {config}'s failures with other than a list of lines")
            })?;
            witnessed(config, &counts, listed.len(), table)?;
            counted.push((config.clone(), counts));
            failures.push(listed);
        }
        ended.witnesses = Some(answer.peaks);
        let first = first_listed(&failures);
        let failed = first.len();
        let summary = Json::Object(vec![
            ("pass".to_owned(), Json::Bool(first.is_empty())),
            (
                "configs".to_owned(),
                counts_json(&counted, Some(&failures))?,
            ),
            ("failures".to_owned(), Json::strs(first)),
        ]);
        self.write_summary(WITNESS_SUMMARY, &summary)?;
        let mut totals = Vec::new();
        for (place, name) in names.iter().enumerate() {
            let total = counted
                .iter()
                .try_fold(0u64, |sum, (_, counts)| sum.checked_add(counts[place].1))
                .ok_or_else(|| format!("{VERB}'s {name} are past counting"))?;
            totals.push(format!("{name}={total}"));
        }
        Ok((totals, failed))
    }

    /// The walks, once there is an order to walk, with their lines. Returns whether there was one.
    fn emitted_stage(
        &self,
        shipped: impl FnOnce() -> Option<Shipped>,
        peaks: &mut Vec<(String, Peaks)>,
    ) -> Result<bool, Red> {
        let Some(shipped) = shipped() else {
            return Ok(false);
        };
        self.log.phase("emitted_order")?;
        let began = Instant::now();
        let error = self.emitted(&shipped, peaks)?;
        drop(shipped);
        self.log.timing("emitted_order", began.elapsed(), "")?;
        match error {
            None => Ok(true),
            Some(error) => Err(Red::Found {
                class: "SystemExit",
                message: format!(
                    "the shipped settlement order answers a row differently from its table: {error}"
                ),
            }),
        }
    }

    /// Every configuration's walk and their summary. Returns the finding.
    fn emitted(
        &self,
        shipped: &Shipped,
        peaks: &mut Vec<(String, Peaks)>,
    ) -> Result<Option<String>, Failure> {
        let configs = &self.request.tables;
        let mut contexts = Vec::new();
        for config in configs {
            let held = shipped.contexts.iter().find(|(held, _)| held == config);
            let (_, context) =
                held.ok_or_else(|| format!("the shipped order holds no context for {config}"))?;
            contexts.push(context.as_str());
        }
        if let Some((stray, _)) = shipped
            .contexts
            .iter()
            .find(|(held, _)| !configs.contains(held))
        {
            return Err(Failure::Error(format!(
                "the shipped order holds a context for {stray}, which is not among the tables the gates walk"
            )));
        }
        let rules = rules_of(&shipped.order)?;
        kernel_proc::raise_descriptor_limit();
        // The walks are taken up in order, and none after one that has ended without passing, so whichever ends first the ones before it all run.
        let (next, red) = (AtomicUsize::new(0), AtomicUsize::new(usize::MAX));
        let outcomes: Vec<Mutex<Option<Result<Walk, Failure>>>> =
            configs.iter().map(|_| Mutex::new(None)).collect();
        let width = usize::try_from(self.request.threads.walks).unwrap_or(usize::MAX);
        let threads: Result<Vec<()>, String> =
            table_build::each(0..width.min(configs.len()), |_| {
                loop {
                    let place = next.fetch_add(1, Ordering::SeqCst);
                    if place >= configs.len() || place > red.load(Ordering::SeqCst) {
                        return Ok(());
                    }
                    let outcome =
                        self.walk(&configs[place], &shipped.order, rules, contexts[place]);
                    if !matches!(outcome, Ok(Walk::Clean(..))) {
                        red.fetch_min(place, Ordering::SeqCst);
                    }
                    *outcomes[place]
                        .lock()
                        .unwrap_or_else(PoisonError::into_inner) = Some(outcome);
                }
            });
        let outcomes = outcomes
            .into_iter()
            .map(|outcome| outcome.into_inner().unwrap_or_else(PoisonError::into_inner));
        let outcomes: Vec<_> = configs.iter().zip(outcomes).collect();
        // Every walk that ended clean tells its peaks, one after the first in order that did not among them.
        for (config, outcome) in &outcomes {
            if let Some(Ok(Walk::Clean(_, held))) = outcome {
                peaks.push(((*config).clone(), *held));
            }
        }
        threads?;
        let (mut counted, mut error) = (Vec::new(), None);
        for (config, outcome) in outcomes {
            match outcome {
                Some(Ok(Walk::Clean(walk, _))) => counted.push(walk),
                Some(Ok(Walk::Found(finding))) => {
                    error = Some(finding);
                    break;
                }
                Some(Err(failure)) => return Err(failure),
                None => return Err(Failure::Error(format!("{config}'s walk never ran"))),
            }
        }
        let summary = Json::Object(vec![
            ("pass".to_owned(), Json::Bool(error.is_none())),
            ("configs".to_owned(), counts_json(&counted, None)?),
            ("error".to_owned(), Json::optional_str(error.as_deref())),
            ("rules".to_owned(), int(rules)?),
        ]);
        self.write_summary(EMITTED_SUMMARY, &summary)?;
        Ok(error)
    }

    /// One configuration's walk of `order` under its `context`, with its line.
    fn walk(&self, config: &str, order: &str, rules: u64, context: &str) -> Result<Walk, Failure> {
        const VERB: &str = "replay-emitted";
        let began = Instant::now();
        let directory = self.directory();
        let output = windows_parts::windows_output(config);
        let at = |error: String| {
            let head = windows_parts::head_path(directory, &output);
            format!("{}: {error}", head.display())
        };
        let head = windows_parts::read_head(directory, &output)
            .map_err(|error| at(error.to_string()))?
            .ok_or_else(|| at("no such head".to_owned()))?;
        let stamp = head.stamps.get(INPUTS_STAMP).and_then(Value::as_str);
        if stamp != Some(&self.request.inputs) {
            return Err(at("another build's head has taken its place".to_owned()).into());
        }
        let opened = windows_parts::open_parts(directory, &head, false)
            .map_err(|error| at(error.to_string()))?;
        let mut inputs = vec![
            (
                "the shipped order".to_owned(),
                Input::Bytes(order.as_bytes()),
            ),
            (
                format!("{config}'s context"),
                Input::Bytes(context.as_bytes()),
            ),
        ];
        let mut stdin = None;
        for (number, (part, handle)) in head.parts().zip(opened.handles).enumerate() {
            if number == 0 {
                stdin = Some((part.name.clone(), Input::Whole(handle)));
                continue;
            }
            let input = Input::Part {
                head: Box::new(head.clone()),
                number,
                handle,
            };
            inputs.push((part.name.clone(), input));
        }
        let arguments = |paths: &[String]| {
            let table = settlement_table(directory, config);
            let mut words = vec![
                "-".to_owned(),
                format!("--config={config}"),
                format!("--table={}", table.display()),
                self.held(config),
                format!("--order={}", paths[0]),
                format!("--order-rules={rules}"),
                format!("--context={}", paths[1]),
                format!("--base-rows={}", head.base.rows),
            ];
            let segments: Vec<String> = paths[2..]
                .iter()
                .zip(&head.segments)
                .map(|(path, part)| format!("{path}:{}", part.rows))
                .collect();
            if !segments.is_empty() {
                words.push(format!("--segments={}", segments.join(",")));
            }
            words.push("--timings".to_owned());
            words
        };
        let question = Question {
            finds: true,
            ..self.question(VERB, self.request.seconds.walk)
        };
        let watch = self.watch.branch();
        let read = [config.to_owned()];
        let asked = ask::ask(question, inputs, stdin, arguments, &watch);
        let answer = match asked.map_err(|failure| self.written_over(failure, &read))? {
            Reply::Finding(finding) => return Ok(Walk::Found(finding)),
            Reply::Answer(answer) => answer,
        };
        self.log.forward(&answer.lines)?;
        let names = ["rows", "checked_per_member", "open_rows", "continued"];
        let answers = ask::json_lines(
            VERB,
            &answer.stdout,
            &[
                "config",
                "rows",
                "checked_per_member",
                "open_rows",
                "continued",
            ],
        )?;
        answered_for(VERB, &answers, std::slice::from_ref(&config.to_owned()))?;
        let counts = counts_of(VERB, &answers[0], &names)?;
        let segments: Vec<u64> = head.segments.iter().map(|part| part.rows).collect();
        walked(config, &counts, head.base.rows, &segments)?;
        let mut tail: Vec<String> = counts
            .iter()
            .map(|(name, count)| format!("{name}={count}"))
            .collect();
        tail.push(format!("parts={}", 1 + segments.len()));
        let label = format!("emitted_order[{config}]");
        self.log.timing(&label, began.elapsed(), &tail.join(" "))?;
        Ok(Walk::Clean((config.to_owned(), counts), answer.peaks))
    }
}

#[cfg(test)]
mod tests {
    #[allow(dead_code)]
    mod support {
        include!("../tests/support/table_build.rs");
    }

    use serde_json::json;

    use super::*;
    use crate::table_build::watch;
    use support::Stand;

    const CONFIGS: [&str; 2] = ["default", "ss03"];

    /// Runs the gates over tables a stand-in kernel made, each check answered as one that passes, with `placed` told of each summary.
    fn gated(name: &str, placed: Placed<'_>) -> Ended {
        let root = std::env::temp_dir().join(format!("ams-gates-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir(&root).expect("makeable");
        let stand = Stand::new(&root, &CONFIGS);
        let build = stand.request("stamp-1").to_string();
        let build = table_build::request::parse_build(build.as_bytes()).expect("a request");
        let limit = Duration::from_secs(20);
        let run = table_build::Run {
            request: &build,
            spec: &std::fs::read(&build.spec).expect("there"),
            counts: &windows_parts::Counts::default(),
            watch: &Watch::new(),
            lines: &Lines {
                timings: false,
                limit,
            },
            decides: true,
        };
        table_build::build(&run, &mut |_, _| {}).expect("built");

        // The gates' stand-in takes the place of the build's.
        let kernel = include_str!("../tests/fixtures/table-gates/kernel.sh");
        stand.write("kernel.sh", kernel);
        let spec = include_str!("../tests/fixtures/mini-spec.json");
        let parsed = ams_kernel::parse::parse_spec(spec).expect("a spec");
        let runes = narrow::rune_closure(&SpecIndex::new(parsed));
        let runes: serde_json::Map<String, serde_json::Value> = runes
            .into_keys()
            .map(|rune| (rune, "a".repeat(64).into()))
            .collect();
        let answers = |row: &dyn Fn(&str) -> serde_json::Value| {
            CONFIGS.map(|config| format!("{}\n", row(config))).concat()
        };
        // The texts of up to two of the fixture's twelve symbols.
        let replayed = |config: &str| json!({"config": config, "texts": 12 + 12 * 12, "windows": 7, "skipped": 0, "symbols": 12, "groups": []});
        stand.write("answer.replay-strings", &answers(&replayed));
        let fired = |config: &str| json!({"config": config, "rules": 1, "witnessed": 1, "guards": 0, "failures": []});
        stand.write("answer.witness-rules", &answers(&fired));
        for config in CONFIGS {
            let walk = json!({"config": config, "rows": 1, "checked_per_member": 0, "open_rows": 0, "continued": 0});
            let name = format!("answer.replay-emitted.{config}");
            stand.write(&name, &format!("{walk}\n"));
        }
        let request = json!({
            "format": "ams-table-gates-request/1",
            "kernel": build.kernel,
            "relink_lock": build.relink_lock,
            "spec": build.spec,
            "directory": build.directory,
            "configs": CONFIGS,
            "settlement_configs": CONFIGS,
            "inputs": "stamp-1",
            "structure": "5".repeat(64),
            "runes": runes,
            "max_length": 2,
            "shipped": null,
            "threads": {"replay": 2, "witnesses": 2, "walks": 1},
            "modes": [],
            "seconds": {"replay": 60, "witnesses": 60, "walk": 60, "relink": 10, "grace": 20},
        });
        let request = request::parse(request.to_string().as_bytes()).expect("a request");
        let shipped = Shipped {
            order: "# the shipped order\ninput\toutcome\nqsPea\tqsPea\n".to_owned(),
            contexts: CONFIGS
                .map(|config| (config.to_owned(), format!("rename\t{config}\tcopy\n")))
                .to_vec(),
        };
        let (watch, log) = (Watch::new(), Log::new(false, limit));
        let tables = || {
            table_build::each(CONFIGS, |config| {
                let paths = table_paths(Path::new(&request.directory), config);
                tables::read_gate_table(&paths, "stamp-1")
            })
        };
        let gates = Gates::over(&request, spec.as_bytes(), &watch, &log, placed, tables);
        let ended = gates.expect("the tables read").run(|| Some(shipped));
        let _ = std::fs::remove_dir_all(&root);
        ended
    }

    /// A panic on the gates' own thread is the red of the stage it ends, and what ended before it, the peaks of the kernels that ran and the walks beside it are told as they came out.
    #[test]
    fn a_panic_is_the_red_of_the_stage_it_ends() {
        let (passed, failed, not_run) = (Stage::Passed, Stage::Failed, Stage::NotRun);
        for (at, replay, witnesses) in [
            ("", passed, passed),
            (REPLAY_SUMMARY, failed, not_run),
            (WITNESS_SUMMARY, passed, failed),
        ] {
            let mut ended = gated("panics", &|name| assert!(name != at, "the test's own"));
            let stages = &ended.stages;
            assert_eq!(
                (stages.replay, stages.witnesses),
                (replay, witnesses),
                "{at}"
            );
            assert_eq!(stages.shipped_order, passed, "{at}: {:?}", ended.emitted);
            assert!(ended.replay.is_some(), "{at}");
            assert_eq!(ended.witnesses.is_some(), witnesses != not_run, "{at}");
            assert_eq!(ended.walks.len(), CONFIGS.len(), "{at}");
            match ended.first_red() {
                None => assert_eq!(at, ""),
                Some(Red::Failed(failure)) => {
                    let message = "the table gates panicked".to_owned();
                    assert_eq!(failure, Failure::Error(message), "{at}");
                }
                Some(found) => panic!("{at}: {found:?}"),
            }
        }
    }

    /// A stop that comes once every stage has ended is still what the run ends by, until the answer is decided, and from then on it is too late.
    #[test]
    fn a_stop_counts_until_the_answer_is_decided() {
        let watch = Watch::new();
        watch.begin().expect("no stop yet");
        assert_eq!(watch.stop(15), watch::Stage::Running);
        let stopped = decided(&mut Ended::default(), &watch);
        assert_eq!(stopped.err(), Some(Failure::Stopped(15)));
        let watch = Watch::new();
        watch.begin().expect("no stop yet");
        assert!(matches!(
            decided(&mut Ended::default(), &watch),
            Ok(Json::Null)
        ));
        assert_eq!(watch.stop(15), watch::Stage::Decided);
    }

    /// A stage that was started and did not end clean is told as what it came to, and one that was never started as that.
    #[test]
    fn a_stage_is_named_by_what_it_came_to() {
        let found = Red::Found {
            class: "SystemExit",
            message: String::new(),
        };
        assert_eq!(Stage::of(None).name(), "passed");
        assert_eq!(Stage::of(Some(&found)).name(), "refused");
        assert_eq!(Stage::of(Some(&"late".to_owned().into())).name(), "failed");
        // Gates that could not begin failed at their first stage.
        let begun = Ended::failed("late".to_owned().into()).stages;
        let (failed, not_run) = (Stage::Failed, Stage::NotRun);
        assert_eq!((begun.replay, begun.witnesses), (failed, not_run));
        let pyjson::Json::Object(stages) = Stages::default().json() else {
            panic!("the stages are an object");
        };
        assert_eq!(stages.len(), 3);
        assert!(
            stages
                .iter()
                .all(|(_, stage)| matches!(stage, Json::Str(name) if name == "not run"))
        );
    }

    fn table(rules: usize, certificates: usize) -> GateTable {
        GateTable {
            rules,
            settlement: String::new(),
            certificates: vec![vec!["qsPea".to_owned()]; certificates],
            imports: Vec::new(),
        }
    }

    /// A table passes with every rule of its head line witnessed, and fails with a failure for each one that is not, or with one failure and no rule checked when its certificates are not one a rule; any other counts are no answer.
    #[test]
    fn witness_counts_must_add_up_over_the_head_line() {
        let told = |rules, sure, guards, failures, table: &GateTable| {
            let counts = [("rules", rules), ("witnessed", sure), ("guards", guards)];
            witnessed("ss03", &counts, failures, table).is_ok()
        };
        assert!(told(3, 3, 1, 0, &table(3, 3)));
        assert!(told(3, 1, 0, 2, &table(3, 3)));
        assert!(told(3, 0, 0, 1, &table(3, 2)));
        // The settlement table holds other rules than the head line.
        assert!(told(3, 2, 0, 1, &table(2, 3)));
        assert!(!told(3, 3, 0, 0, &table(2, 3)));
        assert!(!told(0, 0, 0, 0, &table(0, 0)));
        assert!(!told(3, 2, 0, 0, &table(3, 3)));
        assert!(!told(3, 3, 0, 1, &table(3, 3)));
        assert!(!told(3, 3, 4, 0, &table(3, 3)));
        assert!(!told(3, 0, 0, 0, &table(3, 2)));
        assert!(!told(3, 0, 0, 2, &table(3, 2)));
        assert!(!told(3, 2, 0, 1, &table(3, 2)));
        assert!(!told(u64::MAX, u64::MAX, 0, 1, &table(3, 3)));
    }

    /// A walk's rows are its base's, but for as many as its segments move, and never none.
    #[test]
    fn walk_counts_must_fit_the_rows_that_were_fed() {
        let told = |counts: [u64; 4], base, segments: &[u64]| {
            let names = ["rows", "checked_per_member", "open_rows", "continued"];
            let counts: Vec<_> = names.into_iter().zip(counts).collect();
            walked("ss03", &counts, base, segments).is_ok()
        };
        assert!(told([8, 8, 8, 8], 8, &[]));
        for rows in 5..=11 {
            assert!(told([rows, 0, 0, 0], 8, &[1, 2]));
        }
        for (counts, base, segments) in [
            ([7, 0, 0, 0], 8, &[][..]),
            ([9, 0, 0, 0], 8, &[]),
            ([4, 0, 0, 0], 8, &[1, 2]),
            ([12, 0, 0, 0], 8, &[1, 2]),
            ([0, 0, 0, 0], 0, &[]),
            ([0, 0, 0, 0], 1, &[1]),
            ([8, 9, 0, 0], 8, &[]),
            ([8, 0, 9, 0], 8, &[]),
            ([8, 0, 3, 4], 8, &[]),
            ([8, 0, 0, 0], 8, &[u64::MAX, 1]),
        ] {
            assert!(!told(counts, base, segments), "{counts:?}");
        }
    }

    #[test]
    fn the_first_fifty_failures_are_listed_across_configurations() {
        let of = |name: &str, count: usize| -> Vec<String> {
            (0..count)
                .map(|rule| format!("{name} rule {rule}"))
                .collect()
        };
        assert!(first_listed(&[Vec::new(), Vec::new()]).is_empty());
        let failures = [of("default", 30), Vec::new(), of("ss04", 30)];
        let listed = first_listed(&failures);
        assert_eq!(listed.len(), 50);
        assert_eq!((listed[29], listed[30]), ("default rule 29", "ss04 rule 0"));
        assert_eq!(listed[49], "ss04 rule 19");
    }

    /// A certificate is a line of its tokens, and one whose tokens would read back as others, or as none, is refused.
    #[test]
    fn a_certificate_goes_to_the_kernel_as_a_line() {
        let text = |tokens: &[&str]| {
            let tokens = tokens.iter().map(|token| (*token).to_owned()).collect();
            Gates::certificates_text("ss03", &[tokens, vec!["space".to_owned()]])
        };
        let whole = text(&["qsPea", "namer-dot"]);
        assert_eq!(whole.as_deref(), Ok("qsPea\tnamer-dot\nspace\n"));
        for token in ["", "qsPea\tqsTea", "qsPea\nqsTea", "qsPea\r"] {
            let refused = text(&["qsPea", token]).expect_err(token);
            assert!(refused.starts_with("ss03's head holds"), "{refused}");
        }
    }

    /// The lines after the header comment and the column names are the rules.
    #[test]
    fn an_order_counts_its_rules() {
        assert_eq!(rules_of("# order\ncolumns\na\nb\n"), Ok(2));
        for order in ["", "# order\n", "# order\ncolumns\n", "# order\ncolumns\na"] {
            assert!(rules_of(order).is_err(), "{order:?}");
        }
    }
}
