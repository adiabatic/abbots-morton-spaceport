//! `ams-build run`: one whole build, from its request to its summaries, in one process, which `run_build.full_run` starts (`engine/pipeline/run_build_exec.py` writes its request and reads its answer): the ligature outgoing check ([`crate::outgoing`]); the tables, made or reused ([`crate::table_build`]); and then two branches beside each other, the checks of the tables alone ([`crate::table_gates`]) and everything that makes the font and reads it back ([`crate::after_tables`]). The kernel's subcommands are processes of their own; the font is made in this one, and the shipped order goes from one branch to the other in memory.
//!
//! # The request
//!
//! `ams-build run <request>` reads one JSON object, [`request::FORMAT`], at a path that may be a pipe the caller hands the binary (`/dev/fd/<number>`), holding exactly these fields, no object in it holding a key twice:
//!
//! - `outgoing`: the request of `ams-build ligature-outgoing`, or null for a run that leaves the check to its caller.
//! - `tables`: the request of `ams-build build-tables`, with a stamp and every settlement configuration.
//! - `gates`: the request of `ams-build table-gates`, its `shipped` null.
//! - `after_tables`: the request of `ams-build after-tables`, its `ship` null, whose emission answers the shipped order and its contexts all the same.
//! - `seconds`: `{"chain"}`, how long the glyph chain may take once every head is committed. The other limits are the sections' own.
//!
//! A run makes and ships the table `every-set`, the one for every combination of the stylistic sets, when all three sections ask for it: `tables.every_set` and `gates.every_set` are true, and `after_tables.chain` lists it last among its `tables` and names it as `emit.ships`. A request that asks for it in some of them alone is refused, so no table ships that was not built and checked, and none is built for nothing. The outgoing check asks nothing of it.
//!
//! What the sections say twice must agree ([`request::parse`]): the kernel, its relink lock, the dump, the directory, the configurations and their order, the stamp, the settlement modes and the waits' limits. The outgoing check is asked for every configuration the run builds tables for, whatever else it is asked for. The glyph chain's section names every file a build has, each at its own name in the directory ([`OUTPUTS`]). The widths, the limits, the keys and the stamps are the caller's to derive, and so is this process's environment: on macOS it starts the binary with `MallocLargeCache=0`, as it starts `after-tables` (`kernel_exec.KERNEL_ALLOCATOR_ENVIRONMENT`), so what one phase frees goes back to the system before the next one needs it.
//!
//! Every file the run writes is a file of its own. That is checked before the outgoing check starts, which writes lines and whose kernel may create the relink lock, where the directory is there by then, and again once it has passed and the directory is made, before the run writes any file: each section's own check runs ([`crate::table_build::own_run_files`], [`table_gates::own_outputs`], [`after_tables::distinct_files`]), and between the sections nothing but the tables that the run reads lies in the directory, and what stands at an output's name there is a regular file with no other name, no link ([`own_directory`]).
//!
//! # The run
//!
//! 1. The outgoing check. One that finds something ends the run with nothing under the directory changed.
//! 2. The tables, on the calling thread, as [`crate::table_build`] says.
//! 3. Once every table is made and held to its head line, both branches start, beside the commits of the heads:
//!    - **The gates.** The replay and then the witnesses read the settlement tables, and the certificates and imports out of the head lines in memory, so they wait for no head. Each settlement table is held to its head line's rules first, and to be the same file still when a summary is written ([`crate::table_gates`]'s **The run**); one that is not is the red of the replay, or of the stage it is found at. The walks start once the glyph chain hands the shipped order over, by which time every head they read is in place.
//!    - **The glyph chain.** It starts with the first head that is committed and reads each configuration's tables once that one's head is ([`after_tables::Host::ready`]), so its reading overlaps the commits.
//! 4. Once all of it has ended with nothing red, `pipeline_summary.json`, the run's last change. So the file is this run's only when every stage passed.
//!
//! # The first red
//!
//! A run may go red in several places at once. The one it tells is the first in this order, whichever happened first: `outgoing`, `tables`, `packing` (a head that could not be committed), `replay`, `witnesses`, `shipped_order`, `glyph_chain`.
//!
//! The outgoing check's and the tables' come before either branch starts. The packing's gives up both branches: their kernels are killed ([`Watch::end`]), and the glyph chain ends at its next step ([`after_tables::Host::go_on`]). The red of any stage after it gives up nothing but what its own branch had still to do: after a red replay no witness is asked for, and the walks and the glyph chain go on to their ends, so the font, its feature text, the kern files, the inventory and read-back's report are those of the tables that went red, and a gate run over them by hand (`run_build --conform-only`) says what it finds in this build's font. A glyph chain that ends before it hands the shipped order over leaves no walk to run.
//!
//! # What a run that does not pass leaves
//!
//! Each file is whole, the old one or the new. Settlement and join tables may be new ones beside earlier heads, since the kernel puts each in place as it finishes it ([`crate::table_build`]'s **A build**), and no table-reuse record is left to call them the ones of any head, so the next build's kernel writes them again before that build's checks or its glyph chain read them. What reads the tables outside a build takes them for missing from the moment the kernel starts to the commits, since the head files are gone, also after a run killed in between and with the edit taken back. The run removes `pipeline_summary.json`, `readback_summary.json`, `witness_summary.json` and `emitted_order_summary.json`, in that order, when it did not itself write or keep them ([`Placed::withdraw`]), so none of an earlier build's is there to be read as this one's. `replay_summary.json` stays, since the next replay is narrowed from it and its modification time says when it was written, and so does every file that claims nothing. The table-reuse record is gone from the moment the table build starts, and only the caller's settle writes one ([`crate::table_build`]'s **A settle**).
//!
//! `run_build --conform-only` sweeps `Senior-Regular.otf` against the runes and the kern assignment beside it, `kern-classes.json`, and takes the tables' stamp as its only sign that the font is of the sources on disk. The heads take this run's stamp before the font is made, so a run that commits them and makes no font would leave an earlier build's font under them. Such a run removes `kern-classes.json` as well ([`Placed::heads_move`], [`Placed::fonts_placed`]), without which that sweep and the deep sweep refuse. So over what a run leaves, `--conform-only` comes to this:
//!
//! - After an outgoing red, or a tables red from before the kernel started, it refuses the tables' stamp, unless the sources are the ones of the build before, whose font and tables are then both still there and are what it sweeps. After any other tables red it refuses, for the head files that are gone.
//! - After a packing red it refuses, for the head that was not committed or for `kern-classes.json`.
//! - After a red replay, witness or walk it sweeps this run's font, against this run's kern assignment.
//! - After a glyph chain that went red before both fonts were in place it refuses. After one that went red later it sweeps this run's font, against the earlier kern assignment when read-back did not pass: a kern edit of this build's then reads as a divergence.
//! - After a stop, and after a run that ended itself (**Stops**), it does what it does after a red at the same point.
//!
//! A run killed outright (SIGKILL, a power cut) withdraws nothing, so between its first head and its font it leaves the earlier font, kern assignment and summaries under this run's stamp. The mark the caller puts on its green record before the run is what tells of that one.
//!
//! # Stops
//!
//! A stop signal ends everything at once: every kernel is killed and reaped, no head is committed after it, the glyph chain ends at its next step, and the run exits with 128 and the signal's number ([`crate::table_build::watch`]). It comes too late only once the run has nothing left to change but its last file. A run still held up when the grace has passed ends all the same, its withdrawals tried first ([`Watch::parting`]), and so does one whose glyph chain is past its limit or one of whose kernels does not die ([`Watch::abandon`]).
//!
//! # The lines
//!
//! On stderr, each written whole as it happens, whichever branch it comes from: `[phase] ligature_outgoing` and its `[t]`, `[phase] build_tables_total`, every line of a table build, `[t] build_tables_total` with this process's resident peak once the tables are checked, and then the gates' lines and the glyph chain's among the commits'. `[t] glyph_chain` counts from the first head's commit, its wait for the others included.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-run-build/1", …}` ([`ANSWER_FORMAT`]):
//!
//! - `red`: null for a run that passed, else the first red, `{"stage", "class", "bucket", "message", "issues"}`: the stage, by the names above; the exception `run_build` raises for a finding, or null for a stage that did not run to its end; an outgoing finding's bucket, or null; the message; and a `KernError`'s issues as `[code, message]` pairs, or null.
//! - `stages`: what each stage came to, an object of the names above in that order, each `"passed"`, `"refused"` for a finding, `"failed"` for one that was started and did not come to its end, one the run gave up included, or `"not run"` ([`Stage`], as `table-gates` answers its three). `red`'s own is refused or failed, and a run with no red passed every stage it was asked for ([`Answer::hold_to_its_stages`]), so a caller reads a pass out of `red` alone, and can hold it to this. The outgoing check is not run where `outgoing` in the request is null.
//! - `replaced`: whether the run came as far as changing anything under the directory.
//! - `summary`: the object `pipeline_summary.json` holds, null on a red.
//! - `ships`: `"every-set"`, there only when the run passed and the font's rules are that table's ([`after_tables`]'s **The answer**).
//! - `outgoing`: null, or `{"mappings", "windows"}`, each null on a finding.
//! - `tables`: null, or `{"reused", "why", "configs"}` as [`crate::table_build`]'s answer gives them, null when the tables or a commit failed.
//! - `lines`: the lines for the build's check line (`run_build._build_phase_lines`): the kernel's `[t]` lines and `[t] kernel_build_tables`, and `[t] readback`, as far as the run came.
//! - `phases`: the glyph chain's that ended, in order, each `{"name", "milliseconds", "resident", "footprint"}`, the peaks this process's at its end, which hold every phase and thread so far.
//! - `peaks`: `{"outgoing", "tables", "replay", "witnesses", "walks", "driver"}`: each kernel's `{"resident", "footprint"}` in bytes, null for one that did not run to its end, the replay's with `walks`, how many configurations it walked at once, before them, `combinations` in the same form after it, there only when `every-set` was asked for and its replay of the combinations ran and found nothing, and `walks` an object of each table's whose walk ended clean; and this process's.
//! - `pending`: the record to settle once the caller's own gates have passed, or null, always so on a red.
//!
//! # Errors
//!
//! A red exits 0, with `red` in the answer, and a panic in the table build, the gates or the glyph chain is a red of its stage like any other failure. A usage mistake exits 2 with the usage. A request that is not what these docs describe, a file that is not the run's own, and an answer that is not taken exit 1 with `ams-build: ` and a message on stderr and nothing on stdout, and a stop as **Stops** says. The one thing an exit other than 0 may leave on stdout is the beginning of an answer whose reader stopped taking it, with no newline at its end, since what a pipe has taken cannot be taken back: the exit status says whether there is an answer. A run whose answer is not taken within the grace leaves the files it wrote.

mod request;

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::mpsc::{RecvTimeoutError, channel};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::Instant;

use crate::after_tables::{self, Host, Phase, Shipped, Subject};
use crate::kern_inventory;
use crate::outgoing;
use crate::pyjson::Json;
use crate::table_build::watch::{self, Failure, Watch};
use crate::table_build::{self, Built, Checked, Lines, Peaks, REQUEST_LIMIT, Told};
use crate::table_gates::{
    self, EMITTED_SUMMARY, Gates, Log, REPLAY_SUMMARY, Red as GateRed, Stage, WITNESS_SUMMARY,
};
use crate::tables;
use crate::windows_parts::Counts;
use request::Request;

pub const ANSWER_FORMAT: &str = "ams-run-build/1";
/// The stages, in the order their reds are told in.
const STAGES: [&str; 7] = [
    "outgoing",
    "tables",
    "packing",
    "replay",
    "witnesses",
    "shipped_order",
    "glyph_chain",
];
const READBACK_SUMMARY: &str = "readback_summary.json";
const PIPELINE_SUMMARY: &str = "pipeline_summary.json";
/// The kern assignment the font is made with, which the sweeps of the font refuse to run without.
const KERN_CLASSES: &str = "kern-classes.json";
/// Every file the glyph chain's section writes or removes under the directory.
pub const OUTPUTS: [&str; 11] = [
    "behavior_classes.json",
    "Senior-Regular.otf",
    "Senior-Bold.otf",
    "Senior.fea",
    "kern.tsv",
    READBACK_SUMMARY,
    KERN_CLASSES,
    "Senior.glyph-facts.json",
    PIPELINE_SUMMARY,
    "Senior-Regular.layout-base.json",
    "kern-inventory.json",
];
/// The summaries a red run does not leave an earlier build's of, in the order they are removed: the one that claims the most first, so that a removal cut short leaves the least to be misread.
const WITHDRAWN: [&str; 4] = [
    PIPELINE_SUMMARY,
    READBACK_SUMMARY,
    WITNESS_SUMMARY,
    EMITTED_SUMMARY,
];

/// Runs the command line and returns the exit status, or, for a usage mistake, the line that names it, if one does, before anything runs.
pub fn main(rest: &[String]) -> Result<ExitCode, Option<String>> {
    if let Some(flag) = rest.iter().find(|argument| argument.starts_with('-')) {
        return Err(Some(format!("unknown flag {flag}")));
    }
    let [path] = rest else {
        return Err(None);
    };
    Ok(table_build::watched(|watch| run_command(path, watch)))
}

fn run_command(path: &str, watch: &Arc<Watch>) -> Result<(), Failure> {
    let (text, meta) = watch::read_input("the request", path, REQUEST_LIMIT)?;
    let request = request::parse(&text).map_err(|error| format!("{path}: {error}"))?;
    drop(text);
    let grace = request.tables.limits.grace;
    watch.set_grace(grace);
    let (spec, spec_meta) = watch::read_input("the spec dump", &request.tables.spec, grace)?;
    let own = || own_files(path, &request, meta.clone(), spec_meta.clone());
    let answer = run(path, &request, &spec, watch, own)?;
    table_build::write_answer(&answer.json(), grace)
}

/// Holds the run to the rule that every file it writes is its own, as the module docstring's **The request** says, over the request at `request_name`.
fn own_files(
    request_name: &str,
    request: &Request,
    meta: std::fs::Metadata,
    spec_meta: std::fs::Metadata,
) -> Result<(), String> {
    table_build::own_run_files(request_name, meta, &request.tables, spec_meta)?;
    table_gates::own_outputs(request_name, &request.gates)?;
    after_tables::distinct_files(&request.tables.spec, request_name, &request.after)?;
    own_directory(request_name, request)
}

/// Holds what one section reads or writes to be none of another's outputs, given that each section's own files are distinct: nothing the run reads but the tables is in the directory, as its path is spelled or with every link followed, and each output's name there has nothing or a regular file with no other name.
fn own_directory(request_name: &str, request: &Request) -> Result<(), String> {
    use std::os::unix::fs::MetadataExt as _;
    let directory = Path::new(&request.tables.directory);
    let place = std::fs::canonicalize(directory)
        .map_err(|error| format!("{}: {error}", directory.display()))?;
    for (what, path) in request.reads(request_name) {
        let path = Path::new(&path);
        let parent = path
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        let spelled = std::fs::canonicalize(parent).ok();
        let followed = std::fs::canonicalize(path)
            .ok()
            .and_then(|path| path.parent().map(Path::to_path_buf));
        if [spelled, followed]
            .into_iter()
            .flatten()
            .any(|parent| parent == place)
        {
            return Err(format!(
                "{what} names {}, in the directory the run writes its files in",
                path.display()
            ));
        }
    }
    for name in OUTPUTS
        .into_iter()
        .chain([REPLAY_SUMMARY, WITNESS_SUMMARY, EMITTED_SUMMARY])
    {
        let path = directory.join(name);
        match std::fs::symlink_metadata(&path) {
            Ok(meta) if meta.is_file() && meta.nlink() == 1 => {}
            Ok(meta) if meta.is_file() => {
                return Err(format!(
                    "{} has another name, a hard link to the same file, where the run writes a file of its own: copy it and move the copy over it, or delete it, and build again",
                    path.display()
                ));
            }
            Ok(_) => {
                return Err(format!(
                    "{} is not a regular file, where the run writes a file of its own: remove it and build again",
                    path.display()
                ));
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(format!("{}: {error}", path.display())),
        }
    }
    Ok(())
}

/// The first red of a run, as the module docstring's **The answer** gives it.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Red {
    stage: &'static str,
    class: Option<&'static str>,
    bucket: Option<String>,
    message: String,
    issues: Option<Vec<(String, String)>>,
}

impl Red {
    /// A finding, by the exception `run_build` raises for it.
    fn found(stage: &'static str, class: &'static str, message: String) -> Self {
        Self {
            class: Some(class),
            ..Self::failed(stage, message)
        }
    }

    /// A stage that did not run to its end.
    fn failed(stage: &'static str, message: String) -> Self {
        Self {
            stage,
            class: None,
            bucket: None,
            message,
            issues: None,
        }
    }

    fn came_to(&self) -> Stage {
        match self.class {
            Some(_) => Stage::Refused,
            None => Stage::Failed,
        }
    }

    fn json(&self) -> Json {
        let issues = self.issues.as_ref().map_or(Json::Null, |issues| {
            let pair =
                |(code, message): &(String, String)| Json::strs([code.as_str(), message.as_str()]);
            Json::List(issues.iter().map(pair).collect())
        });
        Json::Object(vec![
            ("stage".to_owned(), Json::str(self.stage)),
            ("class".to_owned(), Json::optional_str(self.class)),
            (
                "bucket".to_owned(),
                Json::optional_str(self.bucket.as_deref()),
            ),
            ("message".to_owned(), Json::str(&self.message)),
            ("issues".to_owned(), issues),
        ])
    }
}

fn phase_json(phase: &Phase) -> Json {
    let peaks = Peaks {
        resident: phase.resident,
        footprint: phase.footprint,
    };
    #[allow(clippy::cast_possible_truncation)] // a phase's length, far below the largest i64
    let milliseconds = (phase.seconds * 1000.0).round() as i64;
    let mut members = vec![
        ("name".to_owned(), Json::str(phase.name)),
        ("milliseconds".to_owned(), Json::Int(milliseconds)),
    ];
    if let Json::Object(held) = peaks.json() {
        members.extend(held);
    }
    Json::Object(members)
}

/// What a run came to.
#[derive(Default)]
struct Answer {
    red: Option<Red>,
    /// What each of [`STAGES`] came to.
    stages: [Stage; STAGES.len()],
    replaced: bool,
    summary: Option<Json>,
    /// The one table whose rules are in the font ([`after_tables::Made::ships`]).
    ships: Option<&'static str>,
    /// The counts of mappings and windows, `None` on a finding.
    outgoing: Option<Option<(usize, usize)>>,
    outgoing_peaks: Option<Peaks>,
    tables_peaks: Option<Peaks>,
    built: Option<Built>,
    lines: Vec<String>,
    phases: Vec<Phase>,
    gates: table_gates::Ended,
}

impl Answer {
    fn came_to(&mut self, stage: &str, came_to: Stage) {
        let place = STAGES.iter().position(|name| *name == stage);
        self.stages[place.expect("one of the stages")] = came_to;
    }

    /// Notes `red` at its stage, and as the run's unless an earlier one is.
    fn goes_red(&mut self, red: Red) {
        self.came_to(red.stage, red.came_to());
        self.red.get_or_insert(red);
    }

    /// Gives a run with no red one for the first stage it was asked for that did not pass, which no run should come to: whatever left the stage out has not told why.
    fn hold_to_its_stages(&mut self, outgoing: bool) {
        let missing = STAGES
            .into_iter()
            .zip(self.stages)
            .skip(usize::from(!outgoing))
            .find(|(_, came_to)| *came_to != Stage::Passed);
        if let (None, Some((stage, came_to))) = (&self.red, missing) {
            let came_to = came_to.name();
            let message = format!("the run ended with nothing red and its {stage} stage {came_to}");
            self.red = Some(Red::failed(stage, message));
        }
    }

    fn json(&self) -> Json {
        let object = |members: Vec<(&str, Json)>| {
            let members = members.into_iter();
            Json::Object(
                members
                    .map(|(key, value)| (key.to_owned(), value))
                    .collect(),
            )
        };
        let peaks = |peaks: Option<Peaks>| peaks.map_or(Json::Null, Peaks::json);
        let outgoing = self.outgoing.map_or(Json::Null, |counts| {
            object(vec![
                (
                    "mappings",
                    counts.map_or(Json::Null, |held| Json::count(held.0)),
                ),
                (
                    "windows",
                    counts.map_or(Json::Null, |held| Json::count(held.1)),
                ),
            ])
        });
        let tables = self.built.as_ref().map_or(Json::Null, |built| {
            object(vec![
                ("reused", Json::Bool(built.reused)),
                ("why", Json::optional_str(built.why.as_deref())),
                ("configs", built.configs_json()),
            ])
        });
        let pending = self.built.as_ref().and_then(|built| built.pending.as_ref());
        let pending = pending.filter(|_| self.red.is_none());
        let walks = self.gates.walks.iter();
        let stages = STAGES.into_iter().zip(self.stages);
        let stages = stages.map(|(name, came_to)| (name, Json::str(came_to.name())));
        let mut members = vec![
            ("format", Json::str(ANSWER_FORMAT)),
            ("red", self.red.as_ref().map_or(Json::Null, Red::json)),
            ("stages", object(stages.collect())),
            ("replaced", Json::Bool(self.replaced)),
            ("summary", self.summary.clone().unwrap_or(Json::Null)),
        ];
        members.extend(self.ships.map(|ships| ("ships", Json::str(ships))));
        members.extend([
            ("outgoing", outgoing),
            ("tables", tables),
            ("lines", Json::strs(self.lines.iter().map(String::as_str))),
            (
                "phases",
                Json::List(self.phases.iter().map(phase_json).collect()),
            ),
            (
                "peaks",
                object({
                    let mut held = vec![
                        ("outgoing", peaks(self.outgoing_peaks)),
                        ("tables", peaks(self.tables_peaks)),
                    ];
                    held.extend(self.gates.replays_json());
                    held.extend([
                        ("witnesses", peaks(self.gates.witnesses)),
                        (
                            "walks",
                            Json::Object(
                                walks
                                    .map(|(name, held)| (name.clone(), held.json()))
                                    .collect(),
                            ),
                        ),
                        ("driver", Peaks::own().json()),
                    ]);
                    held
                }),
            ),
            (
                "pending",
                pending.map_or(Json::Null, table_build::request::Pending::json),
            ),
        ]);
        object(members)
    }
}

/// What this run has put in its directory, for [`Placed::withdraw`] to leave.
struct Placed {
    directory: PathBuf,
    held: Mutex<PlacedState>,
}

#[derive(Default)]
struct PlacedState {
    /// The summaries.
    names: BTreeSet<&'static str>,
    /// Whether a head may carry this run's stamp.
    heads: bool,
    /// Whether the fonts are this run's.
    fonts: bool,
    /// Whether the run is over, so that nothing more is written.
    over: bool,
}

fn locked<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

impl Placed {
    fn add(&self, name: &'static str) {
        locked(&self.held).names.insert(name);
    }

    /// Notes that the heads may be committed from here on.
    fn heads_move(&self) {
        locked(&self.held).heads = true;
    }

    fn fonts_placed(&self) {
        locked(&self.held).fonts = true;
    }

    /// Removes each of [`WITHDRAWN`] that this run has not put there, and [`KERN_CLASSES`] when an earlier build's font may stand under this run's heads, and returns what kept one from being removed.
    fn withdraw(&self) -> Vec<String> {
        let mut held = locked(&self.held);
        held.over = true;
        let unmade = (held.heads && !held.fonts).then_some(KERN_CLASSES);
        WITHDRAWN
            .into_iter()
            .filter(|name| !held.names.contains(name))
            .chain(unmade)
            .filter_map(|name| {
                let path = self.directory.join(name);
                match std::fs::remove_file(&path) {
                    Err(error) if error.kind() != std::io::ErrorKind::NotFound => Some(format!(
                        "run: {} is an earlier build's, and could not be removed: {error}",
                        path.display()
                    )),
                    _ => None,
                }
            })
            .collect()
    }
}

/// How far the commits are, for the glyph chain that waits for them.
#[derive(Default)]
struct Heads {
    committed: BTreeSet<String>,
    /// No head is committed from here on.
    ended: bool,
    /// The run has given the glyph chain up.
    given_up: bool,
}

/// What the glyph chain waits for, asks and writes through.
struct Chain<'a> {
    watch: &'a Watch,
    placed: &'a Placed,
    heads: Mutex<Heads>,
    moved: Condvar,
    /// `pipeline_summary.json`'s path and text, which the run writes once every stage has passed.
    last: Mutex<Option<(String, String)>>,
}

impl Chain<'_> {
    fn change(&self, change: impl FnOnce(&mut Heads)) {
        change(&mut locked(&self.heads));
        self.moved.notify_all();
    }

    fn give_up(&self) {
        self.change(|heads| heads.given_up = true);
    }

    fn stopped(&self, heads: &Heads) -> Result<(), String> {
        if heads.given_up || self.watch.check().is_err() || locked(&self.placed.held).over {
            return Err("the run gave the glyph chain up".to_owned());
        }
        Ok(())
    }
}

impl Host for Chain<'_> {
    fn go_on(&self) -> Result<(), String> {
        self.stopped(&locked(&self.heads))
    }

    /// The commits end by themselves, so the wait does.
    fn ready(&self, config: &str) -> Result<(), String> {
        let mut heads = locked(&self.heads);
        loop {
            self.stopped(&heads)?;
            if heads.committed.contains(config) {
                return Ok(());
            }
            if heads.ended {
                return Err(format!("{config}'s windows head was never committed"));
            }
            heads = self
                .moved
                .wait(heads)
                .unwrap_or_else(PoisonError::into_inner);
        }
    }

    fn put(&self, path: &str, text: &str) -> Result<(), String> {
        self.go_on()?;
        let name = Path::new(path).file_name();
        if name == Some(PIPELINE_SUMMARY.as_ref()) {
            *locked(&self.last) = Some((path.to_owned(), text.to_owned()));
            return Ok(());
        }
        kern_inventory::replace_output(path, text.as_bytes(), kern_inventory::put_fresh)?;
        if name == Some(READBACK_SUMMARY.as_ref()) {
            self.placed.add(READBACK_SUMMARY);
        }
        Ok(())
    }

    fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String> {
        self.go_on()?;
        if tables::read_regular(Path::new(path)).is_ok_and(|held| held == text.as_bytes()) {
            return Ok(());
        }
        kern_inventory::put_fresh(path, text.as_bytes())
    }

    fn fonts_placed(&self) {
        self.placed.fonts_placed();
    }
}

/// The glyph chain's lines, written among the run's own, its `[t] readback` line kept.
struct ChainLines<'a> {
    lines: &'a Lines,
    readback: Option<String>,
}

impl std::io::Write for ChainLines<'_> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        let text = std::str::from_utf8(bytes).map_err(std::io::Error::other)?;
        self.lines.write_text(text).map_err(std::io::Error::other)?;
        if text.starts_with("[t] readback ") {
            self.readback = Some(text.trim_end().to_owned());
        }
        Ok(bytes.len())
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// What the glyph chain came to.
struct ChainEnded {
    phases: Vec<Phase>,
    readback: Option<String>,
    result: Result<after_tables::Made, Red>,
}

/// The glyph chain's branch, which hands the shipped order to `ship`.
fn glyph_chain(
    request_name: &str,
    request: &Request,
    spec: &[u8],
    chain: &Chain<'_>,
    lines: &Lines,
    ship: &mut dyn FnMut(Shipped),
) -> ChainEnded {
    const STAGE: &str = "glyph_chain";
    let mut phases = Vec::new();
    let mut out = ChainLines {
        lines,
        readback: None,
    };
    let result = (|| {
        let first = request.tables.configs.first();
        first.map_or(Ok(()), |config| chain.ready(config))?;
        let name = &request.tables.spec;
        let dump = std::str::from_utf8(spec).map_err(|error| format!("{name}: {error}"))?;
        let subject = Subject {
            spec: name,
            dump: Some(dump),
            request_name,
            request: &request.after,
            modes: request.modes,
        };
        after_tables::phases_in(
            &subject,
            chain,
            &mut after_tables::Lines::new(&mut out, true),
            &mut phases,
            &mut |shipped| {
                ship(shipped);
                Ok(())
            },
        )
    })();
    ChainEnded {
        phases,
        readback: out.readback,
        result: match result {
            Ok(Ok(made)) => Ok(made),
            Ok(Err(refusal)) => Err(Red {
                issues: refusal.issues,
                ..Red::found(STAGE, refusal.class, refusal.message)
            }),
            Err(message) => Err(Red::failed(STAGE, message)),
        },
    }
}

/// The first red of the gates, which come before the glyph chain's.
fn gates_red(ended: &mut table_gates::Ended) -> Option<Red> {
    let stage = match (&ended.chain, ended.stages.replay) {
        (None, _) => "shipped_order",
        (Some(_), Stage::Passed) => "witnesses",
        (Some(_), _) => "replay",
    };
    ended.first_red().map(|red| match red {
        GateRed::Found { class, message } => Red::found(stage, class, message),
        GateRed::Failed(failure) => Red::failed(stage, message_of(failure)),
    })
}

/// A failure's message. A stop is the run's to tell, before any red is looked at.
fn message_of(failure: Failure) -> String {
    match failure {
        Failure::Error(message) => message,
        Failure::Stopped(signal) => watch::stopped_message(signal),
        Failure::GivenUp => "the run gave it up".to_owned(),
    }
}

/// Runs the build `request` asks for over the dump `spec`, once `own` has held its files to be its own, and returns its answer; or fails as the module docstring's **Errors** and **Stops** say.
fn run(
    request_name: &str,
    request: &Request,
    spec: &[u8],
    watch: &Arc<Watch>,
    own: impl Fn() -> Result<(), String>,
) -> Result<Answer, Failure> {
    let lines = Lines {
        timings: true,
        limit: request.tables.limits.grace,
    };
    let mut answer = Answer::default();
    let directory = Path::new(&request.tables.directory);
    watch.begin()?;
    if let Some(asked) = &request.outgoing {
        // A directory that is not there holds no file to lose, and is left unmade for an outgoing red.
        if directory.exists() {
            own()?;
        }
        match outgoing::check(asked, spec, None, &lines, watch) {
            Ok(checked) => {
                answer.outgoing_peaks = Some(checked.kernel);
                answer.outgoing = Some(checked.outcome.as_ref().ok().copied());
                match checked.outcome {
                    Ok(_) => answer.came_to("outgoing", Stage::Passed),
                    Err(refused) => answer.goes_red(Red {
                        bucket: refused.bucket,
                        ..Red::found("outgoing", refused.class, refused.message)
                    }),
                }
            }
            Err(failure) => {
                watch.check()?;
                answer.goes_red(Red::failed("outgoing", message_of(failure)));
            }
        }
        if answer.red.is_some() {
            watch.proceed(true)?;
            return Ok(answer);
        }
    }
    std::fs::create_dir_all(directory)
        .map_err(|error| format!("{}: {error}", directory.display()))?;
    own()?;
    let placed = Arc::new(Placed {
        directory: directory.to_owned(),
        held: Mutex::default(),
    });
    let parting = Arc::clone(&placed);
    watch.parting(move || drop(parting.withdraw()));
    answer.replaced = true;
    let last = branches(
        (request_name, request),
        spec,
        watch,
        &placed,
        &lines,
        &mut answer,
    );
    answer.hold_to_its_stages(request.outgoing.is_some());
    // The last file is put after the check a stop is too late from, so a run that says it was stopped leaves none.
    if let Err(stopped) = watch.proceed(true) {
        placed.withdraw();
        return Err(stopped);
    }
    if answer.red.is_none() {
        let written = last
            .ok_or_else(|| "the glyph chain ended without its summary".to_owned())
            .and_then(|(path, text)| {
                kern_inventory::replace_output(&path, text.as_bytes(), kern_inventory::put_fresh)
            });
        match written {
            Ok(_) => placed.add(PIPELINE_SUMMARY),
            Err(message) => {
                answer.goes_red(Red::failed("glyph_chain", message));
            }
        }
    }
    if answer.red.is_some() {
        answer.summary = None;
        answer.ships = None;
        for left in placed.withdraw() {
            lines.warn(&left)?;
        }
    }
    Ok(answer)
}

/// Ends both branches for a table build that failed. One that failed before its last commit leaves the glyph chain waiting for a head, with no order handed over; one that failed after it, on a line it could not write or a panic, leaves every kernel and the glyph chain with all they need to go on.
fn give_all_up(gates: &Watch, chain: &Chain<'_>) {
    gates.end();
    chain.give_up();
}

/// The table build and the two branches after it. It fills `answer`, its first red among the rest, and returns the last file to write.
fn branches(
    names: (&str, &Request),
    spec: &[u8],
    watch: &Arc<Watch>,
    placed: &Placed,
    lines: &Lines,
    answer: &mut Answer,
) -> Option<(String, String)> {
    let (request_name, request) = names;
    let began = Instant::now();
    if let Err(message) = lines.write("[phase] build_tables_total") {
        answer.goes_red(Red::failed("tables", message));
        return None;
    }
    let chain = Chain {
        watch,
        placed,
        heads: Mutex::default(),
        moved: Condvar::new(),
        last: Mutex::default(),
    };
    let kernels = watch.branch();
    let log = Log::new(true, lines.limit);
    let put = |name: &'static str| placed.add(name);
    let (kernels, put, log, chain) = (&*kernels, &put, &log, &chain);
    let (mut started, mut made) = (false, (Vec::new(), None));
    let (built, gates, font) = std::thread::scope(|scope| {
        let mut running = None;
        let mut start = |checked: Checked| {
            let Checked {
                tables,
                lines: printed,
                kernel,
            } = checked;
            made = (printed, kernel);
            let resident = Peaks {
                footprint: None,
                ..Peaks::own()
            };
            let tail = resident.tokens().join(" ");
            lines.timing("build_tables_total", began.elapsed(), &tail)?;
            started = true;
            placed.heads_move();
            let (ship, shipped) = channel::<Shipped>();
            let gates = scope.spawn(move || {
                let gates = Gates::over(&request.gates, spec, kernels, log, put, || Ok(tables));
                match gates {
                    // The order never comes from a glyph chain that ends without one, whose end drops `ship`.
                    Ok(gates) => gates.run(move || shipped.recv().ok()),
                    Err(failure) => table_gates::Ended::failed(failure),
                }
            });
            // The thread holds the sender to its end, so the wait below ends with it, a panic's included.
            let (held, ended) = channel::<()>();
            let font = scope.spawn(move || {
                let _held = held;
                let mut hand = |order: Shipped| drop(ship.send(order));
                glyph_chain(request_name, request, spec, chain, lines, &mut hand)
            });
            running = Some((gates, font, ended));
            Ok(())
        };
        let built = table_build::build_telling(
            &table_build::Run {
                request: &request.tables,
                spec,
                counts: &Counts::from_env(),
                watch,
                lines,
                decides: false,
            },
            Told {
                checked: Some(&mut start),
                committed: &mut |config, _| {
                    chain.change(|heads| {
                        heads.committed.insert(config.to_owned());
                    });
                },
            },
        );
        if built.is_err() {
            give_all_up(kernels, chain);
        } else {
            chain.change(|heads| heads.ended = true);
        }
        let Some((gates, font, ended)) = running else {
            return (built, table_gates::Ended::default(), None);
        };
        if ended.recv_timeout(request.chain) == Err(RecvTimeoutError::Timeout) {
            watch.abandon(&format!(
                "the glyph chain did not end within {} seconds of the last commit",
                request.chain.as_secs_f64()
            ));
        }
        let font = font.join().unwrap_or_else(|_| ChainEnded {
            phases: Vec::new(),
            readback: None,
            result: Err(Red::failed(
                "glyph_chain",
                "the glyph chain panicked".to_owned(),
            )),
        });
        // A panic once the gates run is their own red ([`Gates::run`]), so this one came before their first kernel.
        let gates = gates.join().unwrap_or_else(|_| {
            table_gates::Ended::failed("the table gates panicked".to_owned().into())
        });
        (built, gates, Some(font))
    });
    (answer.lines, answer.tables_peaks) = made;
    if started {
        answer.came_to("tables", Stage::Passed);
    }
    match built {
        Ok(built) => {
            answer.came_to("packing", Stage::Passed);
            answer.built = Some(built);
        }
        Err(failure) => {
            let stage = if started { "packing" } else { "tables" };
            answer.goes_red(Red::failed(stage, message_of(failure)));
        }
    }
    answer.gates = gates;
    let stages = answer.gates.stages;
    answer.came_to("replay", stages.replay);
    answer.came_to("witnesses", stages.witnesses);
    answer.came_to("shipped_order", stages.shipped_order);
    if let Some(red) = gates_red(&mut answer.gates) {
        answer.goes_red(red);
    }
    if let Some(font) = font {
        answer.phases = font.phases;
        answer.lines.extend(font.readback);
        match font.result {
            Ok(made) => {
                answer.came_to("glyph_chain", Stage::Passed);
                answer.summary = Some(made.summary);
                answer.ships = made.ships;
            }
            Err(red) => answer.goes_red(red),
        }
    }
    locked(&chain.last).take()
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/run-build-units")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        directory
    }

    fn placed(name: &str) -> Placed {
        Placed {
            directory: scratch(name),
            held: Mutex::default(),
        }
    }

    fn chain<'a>(watch: &'a Watch, placed: &'a Placed) -> Chain<'a> {
        Chain {
            watch,
            placed,
            heads: Mutex::default(),
            moved: Condvar::new(),
            last: Mutex::default(),
        }
    }

    /// The glyph chain goes on with a configuration once its own head is committed, and not before; it waits for no other, which is the overlap with the commits.
    #[test]
    fn a_configuration_is_read_once_its_head_is_committed() {
        let (watch, placed) = (Watch::new(), placed("ready"));
        let chain = chain(&watch, &placed);
        let commit = |chain: &Chain<'_>, config: &str| {
            chain.change(|heads| {
                heads.committed.insert(config.to_owned());
            });
        };
        let (reached, waits) = channel();
        std::thread::scope(|scope| {
            let chain = &chain;
            scope.spawn(move || {
                for config in ["default", "ss03"] {
                    chain.ready(config).expect("committed");
                    reached.send(config).expect("held");
                }
            });
            let nothing = waits.recv_timeout(Duration::from_millis(100));
            assert_eq!(nothing, Err(RecvTimeoutError::Timeout));
            commit(chain, "default");
            assert_eq!(waits.recv(), Ok("default"));
            let nothing = waits.recv_timeout(Duration::from_millis(100));
            assert_eq!(nothing, Err(RecvTimeoutError::Timeout));
            commit(chain, "ss03");
            assert_eq!(waits.recv(), Ok("ss03"));
        });
    }

    /// A wait for a head that will not come ends: when the commits end without it, and when the run gives the glyph chain up.
    #[test]
    fn a_wait_for_a_head_ends_with_the_commits_or_the_run() {
        type End = fn(&Chain<'_>);
        let (watch, placed) = (Watch::new(), placed("ended"));
        let ends: [(End, &str); 2] = [
            (
                |chain| chain.change(|heads| heads.ended = true),
                "ss03's windows head was never committed",
            ),
            (|chain| chain.give_up(), "the run gave the glyph chain up"),
        ];
        for (end, message) in ends {
            let chain = chain(&watch, &placed);
            std::thread::scope(|scope| {
                let waiting = scope.spawn(|| chain.ready("ss03"));
                std::thread::sleep(Duration::from_millis(50));
                end(&chain);
                assert_eq!(waiting.join().expect("no panic"), Err(message.to_owned()));
            });
        }
    }

    /// A table build that fails once every head is committed still ends the replay's kernel, a walk's and the glyph chain, none of which waits for anything of the build's by then.
    #[test]
    fn a_failure_after_the_last_commit_ends_both_branches() {
        let (watch, placed) = (Watch::new(), placed("after-the-last"));
        let chain = chain(&watch, &placed);
        chain.change(|heads| {
            heads.committed.insert("default".to_owned());
        });
        chain.ready("default").expect("committed");
        chain.go_on().expect("goes on");
        let kernels = watch.branch();
        let branches = [kernels.branch(), kernels.branch()];
        let running = branches.each_ref().map(|branch| {
            let started = branch.start_child(
                |_| {},
                || {
                    let mut command = std::process::Command::new("sleep");
                    command.arg("60").stdout(std::process::Stdio::null());
                    command.stderr(std::process::Stdio::null());
                    #[allow(clippy::zombie_processes)] // the watch reaps it
                    let child = crate::kernel_proc::spawn(&mut command, &[]).expect("starts");
                    Ok((child.id(), ()))
                },
            );
            (branch, started.expect("starts").0)
        });
        give_all_up(&kernels, &chain);
        let refused = (chain.go_on().is_err(), chain.ready("default").is_err());
        let ended = running.map(|(branch, pid)| {
            let given_up = branch.check() == Err(Failure::GivenUp);
            // One that was not killed is not waited out.
            branch.kill_child();
            branch.wait_child(pid).expect("exits");
            branch.reap_child().expect("reaped");
            given_up
        });
        assert_eq!((refused, ended), ((true, true), [true, true]));
        assert_eq!(watch.check(), Ok(()));
    }

    /// Nothing is written once the run has given the glyph chain up, been stopped or come to its end; before that a file is written whole, and `pipeline_summary.json` is only kept.
    #[test]
    fn the_glyph_chain_writes_only_while_the_run_goes_on() {
        let ends: [fn(&Watch, &Placed, &Chain<'_>); 3] = [
            |_, _, chain| chain.give_up(),
            |watch, _, _| {
                watch.stop(15);
            },
            |_, placed, _| drop(placed.withdraw()),
        ];
        for (place, end) in ends.into_iter().enumerate() {
            let (watch, placed) = (Watch::new(), placed(&format!("puts-{place}")));
            let chain = chain(&watch, &placed);
            let at = |name: &str| placed.directory.join(name).to_string_lossy().into_owned();
            chain.go_on().expect("goes on");
            chain.put(&at("kern.tsv"), "one\n").expect("written");
            chain.put(&at(PIPELINE_SUMMARY), "{}\n").expect("kept");
            assert!(!Path::new(&at(PIPELINE_SUMMARY)).exists());
            let last = locked(&chain.last).clone();
            assert_eq!(last, Some((at(PIPELINE_SUMMARY), "{}\n".to_owned())));
            end(&watch, &placed, &chain);
            assert!(chain.go_on().is_err());
            assert!(chain.put(&at("kern.tsv"), "two\n").is_err());
            assert!(
                chain
                    .put_uncounted(&at("kern-inventory.json"), "{}\n")
                    .is_err()
            );
            let held: Vec<_> = std::fs::read_dir(&placed.directory)
                .expect("listable")
                .map(|entry| entry.expect("an entry").file_name())
                .collect();
            assert_eq!(held, ["kern.tsv"]);
            let text = std::fs::read_to_string(at("kern.tsv"));
            assert_eq!(text.expect("there"), "one\n");
        }
    }

    /// A withdrawal takes the summaries of an earlier build and leaves this run's own, the replay's record and every other file, and says what it could not remove.
    #[test]
    fn a_withdrawal_leaves_what_the_run_put_there() {
        let placed = placed("withdrawn");
        let names = [
            PIPELINE_SUMMARY,
            READBACK_SUMMARY,
            EMITTED_SUMMARY,
            REPLAY_SUMMARY,
            "kern.tsv",
        ];
        for name in names {
            std::fs::write(placed.directory.join(name), "{}\n").expect("writable");
        }
        std::fs::create_dir(placed.directory.join(WITNESS_SUMMARY)).expect("makeable");
        placed.add(EMITTED_SUMMARY);
        // A withdrawal the process does not wait out leaves the last ones.
        assert_eq!(WITHDRAWN[0], PIPELINE_SUMMARY);
        let left = placed.withdraw();
        assert_eq!(left.len(), 1);
        assert!(left[0].contains(WITNESS_SUMMARY), "{left:?}");
        for name in names {
            let stays = [EMITTED_SUMMARY, REPLAY_SUMMARY, "kern.tsv"].contains(&name);
            assert_eq!(placed.directory.join(name).exists(), stays, "{name}");
        }
    }

    /// The kern assignment goes with the summaries where the heads may be this run's and the font is not, and stays where the font is this run's or no head is.
    #[test]
    fn a_font_of_an_earlier_build_is_left_without_its_kern_assignment() {
        type Tell = fn(&Placed);
        let tells: [(Tell, bool); 3] = [
            (|_| {}, true),
            (Placed::heads_move, false),
            (
                |placed| {
                    placed.heads_move();
                    placed.fonts_placed();
                },
                true,
            ),
        ];
        for (place, (tell, stays)) in tells.into_iter().enumerate() {
            let placed = placed(&format!("kern-classes-{place}"));
            let path = placed.directory.join(KERN_CLASSES);
            std::fs::write(&path, "{}\n").expect("writable");
            tell(&placed);
            assert_eq!(placed.withdraw(), Vec::<String>::new());
            assert_eq!(path.exists(), stays, "{place}");
        }
    }

    /// A run in which some stage did not pass is no pass, though nothing told a red: the red it is given is the first such stage's. The outgoing check is held only to a run that was asked for it, and a red there is stands.
    #[test]
    fn a_stage_that_did_not_run_is_a_red() {
        let mut whole = Answer {
            stages: [Stage::Passed; STAGES.len()],
            ..Answer::default()
        };
        whole.hold_to_its_stages(true);
        assert_eq!(whole.red, None);
        for (place, missing) in STAGES.into_iter().enumerate() {
            for came_to in [Stage::NotRun, Stage::Refused, Stage::Failed] {
                let mut answer = Answer {
                    stages: [Stage::Passed; STAGES.len()],
                    ..Answer::default()
                };
                answer.came_to(missing, came_to);
                answer.hold_to_its_stages(place > 0);
                assert_eq!(
                    answer.red.as_ref().map(|red| red.stage),
                    (place > 0).then_some(missing)
                );
                let told = Red::failed("glyph_chain", "told".to_owned());
                answer.red = Some(told.clone());
                answer.hold_to_its_stages(true);
                assert_eq!(answer.red, Some(told));
            }
        }
    }

    /// Of two reds the run's is the one noted first, and each is what its own stage came to.
    #[test]
    fn a_later_red_is_told_at_its_stage_alone() {
        let mut answer = Answer::default();
        let first = Red::failed("packing", "a".to_owned());
        answer.goes_red(first.clone());
        answer.goes_red(Red::found("replay", "SystemExit", "b".to_owned()));
        assert_eq!(answer.red, Some(first));
        let (failed, refused) = (Stage::Failed, Stage::Refused);
        assert_eq!(answer.stages[2..5], [failed, refused, Stage::NotRun]);
    }

    /// The gates' red is the replay's until the replay has found nothing, then the witnesses', and the walks' only when neither found anything.
    #[test]
    fn the_gates_red_is_the_first_stage_s() {
        let red = |message: &str| Some(GateRed::Failed(Failure::Error(message.to_owned())));
        for (chain, replay, emitted, stage) in [
            (red("a"), Stage::Failed, red("b"), Some(("replay", "a"))),
            (red("a"), Stage::Passed, red("b"), Some(("witnesses", "a"))),
            (None, Stage::Passed, red("b"), Some(("shipped_order", "b"))),
            (None, Stage::Passed, None, None),
        ] {
            let mut ended = table_gates::Ended {
                chain,
                emitted,
                stages: table_gates::Stages {
                    replay,
                    ..table_gates::Stages::default()
                },
                ..table_gates::Ended::default()
            };
            let told = gates_red(&mut ended);
            let told = told.as_ref().map(|red| (red.stage, &*red.message));
            assert_eq!(told, stage);
        }
    }
}
