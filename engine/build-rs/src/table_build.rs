//! `ams-build build-tables`: one table build, from its request to its committed windows heads: the kernel's `build-tables` process, with the spec dump and every prior part fed to it through pipes and each configuration's window payload read from one ([`kernel_run`]); each payload written beside the last build's by the windows writer ([`crate::windows_parts`]); or, when nothing the kernel reads and nothing that decides what a build writes has moved since the last green run, the tables on disk re-stamped with no kernel run ([`files`]). A whole build runs it inside its own process ([`crate::run_build`]); the accept's remake, the scratch builds and the tests run it alone (`engine/pipeline/table_build_exec.py`).
//!
//! # A build
//!
//! `ams-build build-tables <request> [--timings]` reads one JSON object, [`request::BUILD_FORMAT`], at a path that may be a pipe the caller hands the binary (`/dev/fd/<number>`), holding exactly these fields, no object in it holding a key twice:
//!
//! - `kernel`: the `ams-kernel` binary, by a path with a slash in it, since a bare name is run from `PATH`; `relink_lock`: the lock a build of it holds alone (`kernel_exec._RelinkLock`), taken shared while the binary is hashed and while it is started.
//! - `spec`: the `ams-spec/1` dump, a file or a pipe, which goes to the kernel as it is.
//! - `directory`: where the tables are, made if it is not there; `claims`: the cycle's directory, where a cycle's one fold a pass is claimed ([`crate::windows_parts::FoldClaims`]).
//! - `configs`: the settlement configurations to build, in the order their answers come; `settlement_configs`: every one there is, `configs` among them: a table file of any other is deleted. Neither names `every-set`, the table for every combination of the stylistic sets, which is no configuration.
//! - `every_set`, the one field a request may leave out, as `run_build`'s requests do: true for a build that makes the table `every-set` as well (`ams-kernel build-tables --every-set`). It is made, checked, committed, recorded and answered with the configurations' tables and after them all, and deleted as stale by a build that does not ask for it. The key's `configs` and the record's digests name it after the configurations, so a record of a build that made it is none for one that does not, nor the other way about.
//! - `inputs`: the stamp of the sources the spec was loaded from (`run_build.tables_inputs`), or null for a build over runes no stamp names, whose window payloads are read to their end and dropped, and which commits no head and answers none: a caller who needs the head lines passes a stamp, one of its own making where no sources have one, and reads the heads the build commits under it.
//! - `threads`, `scratch_beside_default` and `modes`, which the kernel is given as they are (`kernel_exec.build_table_files`). The widths are the caller's to derive.
//! - `seconds`: `{"kernel", "relink", "grace"}`, how long each wait lasts at most ([`request::Limits`]).
//! - `record`: null, or `{"structure", "code", "width", "runes"}`, the build's record for the timings journal (`run_build.TableBuildRecord`).
//! - `reuse`: null, or `{"force", "lines"}`: the table-reuse key of this build (`run_build.table_reuse_lines`), and whether to run the kernel whatever the last record says.
//!
//! What the request says twice must agree ([`request`]), and the key's `spec` and `binary` must be the SHA-256 of the dump that was read and of the binary, which is hashed before the record is looked at and again in the hold of the lock it is started under. So a record is never written under a key that describes another build. Every file the run writes, stages or deletes is a file of its own, or the run is refused before it writes anything ([`files::own_files`]).
//!
//! The run goes in this order:
//!
//! 1. With `every_set`, the check of the spec that table is built over ([`check_sets`]), which says what the dump says under every combination of the sets, or the build ends here. Then the reuse check ([`files::reusable_tables`]), when there is a key. A hit re-stamps every head file's line in memory; a miss says why.
//! 2. The record is deleted, so a build that does not end leaves none, and then the table files of configurations there are not.
//! 3. On a miss, the plan of each configuration's route ([`crate::windows_parts::route_of`], [`crate::windows_parts::claim_folds`]), and the kernel's run, just before which every configuration's head file is deleted ([`files::withdraw_head_files`]). The answer's digest and byte count for each configuration are held to what its reader received.
//! 4. Each configuration's head line is read and held to its form, its configuration and its stamp, its settlement table to the head line's count of rules, and its join table to its form.
//! 5. The commits, one configuration after another in `configs`' order.
//!
//! Any failure, a panic of the building thread among them, gives up every route that is not committed ([`crate::windows_parts::Route::discard`]) and exits 1, so each configuration keeps its previous head or has its new one, and both are whole. The kernel puts each settlement and join table in place whole as it finishes it, from a staging file beside it, which it takes away if an earlier kernel was killed over one (`ams_kernel::fanout`), so another name of the old file keeps the old bytes, and once it has started the tables on disk are no build's until the commits. So a run that fails or is stopped from then on leaves each configuration it did not commit its previous head and parts without the head file that head records, which every reader takes for missing tables, whatever stamp the head carries: `run_build --gates-only`, `--kern-only` and `--conform-only`, the review server's kern routes, `make replay-deep`, `snapshot-take` and the table diff. The rows still read through the head, so the next build writes a segment beside them, and the missing record makes it run the kernel. A process that ends between a commit's two renames, or whose second one is refused, leaves that configuration as good as uncommitted, with a head file its head does not record ([`crate::windows_parts`]). A run that fails before its kernel starts leaves the head files too. A stop signal does what [`watch`] states: before the check that comes ahead of the last commit it commits nothing more, and after it the run ends as one no signal reached.
//!
//! # The lines
//!
//! On stderr, each written whole as it happens. `kernel_build_tables: running the crate: <why>` on a miss, and every `[warn]`, come always; with `--timings` come the lines a build through `run_build` prints: with `every_set` `[t] check_sets`, with how many sets and letters the check covered, `[t] windows_plan`, the kernel's own `[t]` lines once it has ended well, `[t] kernel_build_tables` with the record's tokens and the kernel's peaks, or `reused=true`, `[progress] <n>/<m> configurations`, `[t] pack_windows[<config>]` with what the pass wrote, `[progress] <n>/<m> packed configurations` and `[t] pack_windows_total`. A build with no stamp has no commit to write a line for.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-table-build/1", …}` ([`ANSWER_FORMAT`]):
//!
//! - `reused`, and `why`, the reason the kernel ran, null for a hit and for a build with no key;
//! - `configs`, in order, `{"config", "digest", "route", "reason", "wrote", "windows_bytes"}`: the table digest; `segment`, `base` or null for a build with no stamp; a base's reason; `head`, `segment` or `base`; and the payload's bytes, null on a hit;
//! - `lines`: the kernel's `[t]` lines and the `kernel_build_tables` line, for the journal (`run_build._build_phase_lines`);
//! - `kernel` and `driver`: `{"resident", "footprint"}`, the peaks of the kernel, null on a hit, and of this process, in bytes, each null where it cannot be read;
//! - `pending`: for a build with a key, the record to be written once the caller's run is green, with the SHA-256 of every table file; null otherwise, and, with a `[warn]`, when the files do not read or are not this build's alone.
//!
//! A run whose answer is not taken within the grace exits 1 with its heads committed.
//!
//! # A settle
//!
//! `ams-build build-tables --settle <request>` writes the table-reuse record of a build whose run has gone green. It reads one JSON object, [`request::SETTLE_FORMAT`], `{"format", "directory", "lines", "pending"}`: the build's directory, the key as it is now, and the build's `pending`. The record is written when every line of the key but the dump's is the one the build had, and the files on disk are the ones it left, each hashed again; otherwise, a table file replaced by a link among the reasons, a `[warn]` line says why and there is no record, which costs one kernel run and fails nothing. `run_build` hashes the files at the settle alone, so tables changed between its build and its settle are recorded as they are then. The answer is `{"format": "ams-table-settle/1", "recorded", "why"}`.
//!
//! # Errors
//!
//! A usage mistake exits 2 with the usage. Everything else exits 1 with `ams-build: ` and a message on stderr and nothing on stdout, but for a stop, which exits with 128 and the signal's number and `ams-build: stopped by <signal>`. A stop that is recorded is what the run says it ended by, whatever failed after it ([`Watch::verdict`]). The one thing an exit other than 0 may leave on stdout is the beginning of an answer whose reader stopped taking it, with no newline at its end, since what a pipe has taken cannot be taken back: the exit status says whether there is an answer.

pub mod ask;
mod files;
mod kernel_run;
pub mod request;
pub mod watch;

use std::fs::Metadata;
use std::os::fd::AsFd as _;
use std::path::Path;
use std::process::ExitCode;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};

use ams_kernel::index::SpecIndex;
use sha2::Digest as _;

use crate::kernel_proc;
use crate::peak;
use crate::pyjson::{self, Json};
use crate::set_projection;
use crate::tables::{self, GateTable};
use crate::windows_parts::{
    self, Counts, FoldClaims, HEAD_FILE_STAMP, Head, OUTPUT_COUNTS_ENV, Route, RouteKind,
    RouteState, SEGMENT_CAP,
};
use files::Held;
use kernel_run::{Call, Taker};
use request::{Build, Pending};
use watch::{Failure, Watch};

pub const ANSWER_FORMAT: &str = "ams-table-build/1";
pub const SETTLE_ANSWER_FORMAT: &str = "ams-table-settle/1";
/// `kernel_exec.UNSTAMPED_WINDOWS`: the stamp the kernel is given for a build with none.
pub const UNSTAMPED: &str = "unstamped";
/// How long the request may take to arrive, which is before its own limits are known.
pub const REQUEST_LIMIT: Duration = Duration::from_secs(60);

/// What the command line asks for.
#[derive(Debug, PartialEq, Eq)]
enum Plan<'a> {
    Build { request: &'a str, timings: bool },
    Settle { request: &'a str },
}

/// Reads the arguments, or returns the line that names the mistake, if one does.
fn plan(rest: &[String]) -> Result<Plan<'_>, Option<String>> {
    let (mut timings, mut settle) = (false, false);
    let mut positionals = Vec::new();
    for argument in rest {
        match argument.as_str() {
            "--timings" => timings = true,
            "--settle" => settle = true,
            flag if flag.starts_with('-') => return Err(Some(format!("unknown flag {flag}"))),
            request => positionals.push(request),
        }
    }
    match positionals.as_slice() {
        [request] if settle && !timings => Ok(Plan::Settle { request }),
        [request] if !settle => Ok(Plan::Build { request, timings }),
        _ => Err(None),
    }
}

/// Runs the command line and returns the exit status, or, for a usage mistake, the line that names it, if one does, before anything runs. The stop signals are blocked before anything else, so none ends the process but through the [`Watch`].
pub fn main(rest: &[String]) -> Result<ExitCode, Option<String>> {
    let plan = plan(rest)?;
    Ok(watched(|watch| match plan {
        Plan::Build { request, timings } => run_build(request, timings, watch),
        Plan::Settle { request } => run_settle(request, watch),
    }))
}

/// Does `work` with the stop signals blocked and handled by a [`Watch`], and returns the exit status it ends with, its error or its stop told on stderr. It blocks them before anything else, so none ends the process but through the watch.
pub fn watched(work: impl FnOnce(&Arc<Watch>) -> Result<(), Failure>) -> ExitCode {
    let watch = Arc::new(Watch::new());
    let ended = kernel_proc::block_stops()
        .map_err(Failure::Error)
        .and_then(|stops| {
            kernel_proc::default_child_signal();
            if let Some(stops) = stops {
                watch.listen(stops);
            }
            work(&watch)
        });
    match ended {
        Ok(()) => ExitCode::SUCCESS,
        Err(failure) => {
            let (message, status) = watch.verdict(&failure);
            watch::report(&message);
            ExitCode::from(u8::try_from(status).unwrap_or(1))
        }
    }
}

/// The run's lines on stderr, in `engine/tools/console.py`'s format, each given up after `limit` with no reader.
pub struct Lines {
    pub timings: bool,
    pub limit: Duration,
}

impl Lines {
    pub fn write(&self, line: &str) -> Result<(), String> {
        self.write_text(&format!("{line}\n"))
    }

    /// Writes `text`, whole lines each with its end, with no line of another thread's inside it.
    pub fn write_text(&self, text: &str) -> Result<(), String> {
        static WRITING: Mutex<()> = Mutex::new(());
        let _alone = WRITING.lock().unwrap_or_else(PoisonError::into_inner);
        watch::write_bounded(std::io::stderr().as_fd(), text.as_bytes(), self.limit)
            .map_err(|error| format!("stderr: {error}"))
    }

    pub fn warn(&self, message: &str) -> Result<(), String> {
        self.write(&format!("[warn] {message}"))
    }

    /// Writes a `[t]` line when they are asked for, and returns it.
    pub fn timing(&self, label: &str, took: Duration, tail: &str) -> Result<String, String> {
        let gap = if tail.is_empty() { "" } else { " " };
        let line = format!("[t] {label} {:.1}s{gap}{tail}", took.as_secs_f64());
        if self.timings {
            self.write(&line)?;
        }
        Ok(line)
    }

    fn progress(&self, done: usize, total: usize, what: &str) -> Result<(), String> {
        if self.timings {
            self.write(&format!("[progress] {done}/{total} {what}"))?;
        }
        Ok(())
    }
}

/// A process's peaks in bytes, each `None` where it was not read.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Peaks {
    pub resident: Option<u64>,
    pub footprint: Option<u64>,
}

impl Peaks {
    /// This process's own.
    pub fn own() -> Self {
        Self {
            resident: peak::resident_peak_bytes(),
            footprint: peak::footprint_peak_bytes(),
        }
    }

    /// The peaks' tokens on a `[t]` line (`peak_rss.rss_token`, `peak_rss.footprint_token`).
    pub fn tokens(self) -> Vec<String> {
        #[allow(clippy::cast_precision_loss)] // a memory size in two decimals of a gigabyte
        let gigabytes = |bytes: u64| bytes as f64 / 1e9;
        let resident = self
            .resident
            .map(|bytes| format!("rss_gb={:.2}", gigabytes(bytes)));
        let footprint = self
            .footprint
            .map(|bytes| format!("footprint_gb={:.2}", gigabytes(bytes)));
        resident.into_iter().chain(footprint).collect()
    }

    pub fn json(self) -> Json {
        let count = |bytes: Option<u64>| {
            bytes
                .and_then(|bytes| usize::try_from(bytes).ok())
                .map_or(Json::Null, Json::count)
        };
        Json::Object(vec![
            ("resident".to_owned(), count(self.resident)),
            ("footprint".to_owned(), count(self.footprint)),
        ])
    }
}

/// What a build did with one configuration.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BuiltConfig {
    pub config: String,
    pub digest: String,
    pub route: Option<&'static str>,
    pub reason: Option<&'static str>,
    pub wrote: Option<&'static str>,
    pub windows_bytes: Option<u64>,
}

/// What a build came to, as the module docstring's **The answer** gives it.
#[derive(Debug)]
pub struct Built {
    pub reused: bool,
    pub why: Option<String>,
    pub configs: Vec<BuiltConfig>,
    pub lines: Vec<String>,
    pub kernel: Option<Peaks>,
    pub pending: Option<Pending>,
}

impl Built {
    fn json(&self) -> Json {
        Json::Object(vec![
            ("format".to_owned(), Json::str(ANSWER_FORMAT)),
            ("reused".to_owned(), Json::Bool(self.reused)),
            ("why".to_owned(), Json::optional_str(self.why.as_deref())),
            ("configs".to_owned(), self.configs_json()),
            (
                "lines".to_owned(),
                Json::strs(self.lines.iter().map(String::as_str)),
            ),
            (
                "kernel".to_owned(),
                self.kernel.map_or(Json::Null, Peaks::json),
            ),
            ("driver".to_owned(), Peaks::own().json()),
            (
                "pending".to_owned(),
                self.pending.as_ref().map_or(Json::Null, Pending::json),
            ),
        ])
    }

    /// The answer's `configs`.
    pub fn configs_json(&self) -> Json {
        let text = |text: Option<&str>| Json::optional_str(text);
        let configs = self
            .configs
            .iter()
            .map(|built| {
                Json::Object(vec![
                    ("config".to_owned(), Json::str(&built.config)),
                    ("digest".to_owned(), Json::str(&built.digest)),
                    ("route".to_owned(), text(built.route)),
                    ("reason".to_owned(), text(built.reason)),
                    ("wrote".to_owned(), text(built.wrote)),
                    (
                        "windows_bytes".to_owned(),
                        built
                            .windows_bytes
                            .and_then(|bytes| usize::try_from(bytes).ok())
                            .map_or(Json::Null, Json::count),
                    ),
                ])
            })
            .collect();
        Json::List(configs)
    }
}

/// What is told of each commit as it lands: the configuration and the head that is in place.
pub type Committed<'c> = &'c mut dyn FnMut(&str, &Head);

/// What a build came to once its tables are made and held to each other, before its first commit.
pub struct Checked {
    /// What the table gates read of each configuration's head line, in order.
    pub tables: Vec<GateTable>,
    /// [`Built::lines`], and the kernel's peaks, `None` for a build that reused its tables.
    pub lines: Vec<String>,
    pub kernel: Option<Peaks>,
}

/// What a caller hears of a build that is under way.
pub struct Told<'t> {
    /// Called once with a build's [`Checked`], which is made for a caller alone that asks for it. The kernel's checks of the tables read nothing a commit writes, so they may start here.
    pub checked: Option<&'t mut dyn FnMut(Checked) -> Result<(), Failure>>,
    pub committed: Committed<'t>,
}

/// What a build works with beside its request.
pub struct Run<'a> {
    pub request: &'a Build,
    pub spec: &'a [u8],
    pub counts: &'a Counts,
    pub watch: &'a Watch,
    pub lines: &'a Lines,
    /// Whether the last commit is the last thing the run changes, so that a stop after it is too late ([`watch::Stage::Decided`]): a build that is one part of a run leaves that to the run.
    pub decides: bool,
}

/// The counts file the environment names, with what is there, for [`files::own_files`].
pub fn counts_file() -> Option<(String, Option<Metadata>)> {
    let path = std::env::var(OUTPUT_COUNTS_ENV)
        .ok()
        .filter(|path| !path.is_empty())?;
    let meta = std::fs::metadata(&path).ok();
    Some((path, meta))
}

pub fn write_answer(answer: &Json, limit: Duration) -> Result<(), Failure> {
    let mut text = String::new();
    pyjson::push_compact(&mut text, answer);
    text.push('\n');
    watch::write_bounded(std::io::stdout().as_fd(), text.as_bytes(), limit)
        .map_err(|error| Failure::Error(format!("stdout: {error}")))
}

/// Holds a build to the rule that every file it writes is a file of its own ([`files::own_files`]), over the request read at `request_name`, whose metadata is `meta`, and the dump, whose is `spec_meta`.
pub fn own_run_files(
    request_name: &str,
    meta: Metadata,
    request: &Build,
    spec_meta: Metadata,
) -> Result<(), String> {
    let counts = counts_file();
    let claim = Path::new(&request.claims).join(windows_parts::FOLD_CLAIM_NAME);
    let claim_path = claim.to_string_lossy();
    let mut held = vec![
        Held::read("the request", request_name, Some(meta)),
        Held::read("spec", &request.spec, Some(spec_meta)),
        Held::read(
            "kernel",
            &request.kernel,
            std::fs::metadata(&request.kernel).ok(),
        ),
        Held::read(
            "relink_lock",
            &request.relink_lock,
            std::fs::metadata(&request.relink_lock).ok(),
        ),
        Held::written(
            "the fold claim",
            &claim_path,
            std::fs::metadata(&claim).ok(),
        ),
    ];
    held.extend(
        counts
            .as_ref()
            .map(|(path, meta)| Held::written("the counts file", path, meta.clone())),
    );
    files::own_files(Path::new(&request.directory), &held).map_err(files::Refused::message)
}

/// Runs `build-tables <request>`.
fn run_build(path: &str, timings: bool, watch: &Watch) -> Result<(), Failure> {
    let (text, meta) = watch::read_input("the request", path, REQUEST_LIMIT)?;
    let request = request::parse_build(&text).map_err(|error| format!("{path}: {error}"))?;
    let grace = request.limits.grace;
    watch.set_grace(grace);
    let (spec, spec_meta) = watch::read_input("the spec dump", &request.spec, grace)?;
    own_run_files(path, meta, &request, spec_meta)?;
    let lines = Lines {
        timings,
        limit: grace,
    };
    let run = Run {
        request: &request,
        spec: &spec,
        counts: &Counts::from_env(),
        watch,
        lines: &lines,
        decides: true,
    };
    let built = build(&run, &mut |_, _| {})?;
    write_answer(&built.json(), grace)
}

/// Runs `build-tables --settle <request>`.
fn run_settle(path: &str, watch: &Watch) -> Result<(), Failure> {
    let (text, meta) = watch::read_input("the request", path, REQUEST_LIMIT)?;
    let request = request::parse_settle(&text).map_err(|error| format!("{path}: {error}"))?;
    let directory = Path::new(&request.directory);
    let counts = counts_file();
    let mut held = vec![Held::read("the request", path, Some(meta))];
    held.extend(
        counts
            .as_ref()
            .map(|(path, meta)| Held::written("the counts file", path, meta.clone())),
    );
    let why = match files::own_files(directory, &held) {
        Ok(()) => settle(directory, &request, watch)?,
        Err(files::Refused::Tables(error)) => Some(files::not_the_builds(&error)),
        Err(refused) => return Err(Failure::Error(refused.message())),
    };
    if let Some(why) = &why {
        let lines = Lines {
            timings: false,
            limit: REQUEST_LIMIT,
        };
        lines.warn(&format!("run_build: green, but {why}"))?;
    }
    let answer = Json::Object(vec![
        ("format".to_owned(), Json::str(SETTLE_ANSWER_FORMAT)),
        ("recorded".to_owned(), Json::Bool(why.is_none())),
        ("why".to_owned(), Json::optional_str(why.as_deref())),
    ]);
    write_answer(&answer, REQUEST_LIMIT)
}

/// Writes the record a settle asks for, or returns why there is none. A stop before the record's rename leaves none.
fn settle(
    directory: &Path,
    request: &request::Settle,
    watch: &Watch,
) -> Result<Option<String>, Failure> {
    if let Err(why) = files::settle(directory, &request.pending, &request.lines) {
        return Ok(Some(why));
    }
    watch.begin()?;
    let mut stopped = None;
    let written = windows_parts::replace_file(
        &directory.join(files::REUSE_FILENAME),
        &request.pending.text(),
        &Counts::from_env(),
        || {
            watch.proceed(true).map_err(|failure| {
                stopped = Some(failure);
                windows_parts::Error::Value("the settle was stopped".to_owned())
            })
        },
    );
    match (stopped, written) {
        (Some(failure), _) => Err(failure),
        (None, Ok(())) => Ok(None),
        (None, Err(error)) => Ok(Some(format!(
            "the table files did not read — table-reuse record not written: {error}"
        ))),
    }
}

/// Builds the tables `run.request` asks for, as [`build_telling`] does, telling `committed` alone.
pub fn build(run: &Run<'_>, committed: Committed<'_>) -> Result<Built, Failure> {
    build_telling(
        run,
        Told {
            checked: None,
            committed,
        },
    )
}

/// Builds the tables `run.request` asks for, as the module docstring says, telling `told` of the tables once they are checked and of each head as it lands. On any failure every route that is not committed is given up, and a panic on this thread is a failure like any other, for a caller that has more of a run to end.
pub fn build_telling(run: &Run<'_>, told: Told<'_>) -> Result<Built, Failure> {
    let mut routes = Vec::new();
    let built = held_to_an_end(|| build_over(run, &mut routes, told));
    if built.is_err() {
        for route in &mut routes {
            if let Err(error) = route.discard() {
                // The failure that gave the routes up is the one to tell; the next build deletes what is left.
                let _ = run.lines.warn(&format!(
                    "{}: a file the build gave up is left: {error}",
                    route.config
                ));
            }
        }
    }
    built
}

/// What `build` returns, or the failure it is when it panics, which the panic's own message on stderr says more of.
fn held_to_an_end<T>(build: impl FnOnce() -> Result<T, Failure>) -> Result<T, Failure> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(build))
        .unwrap_or_else(|_| Err(Failure::Error("the table build panicked".to_owned())))
}

/// What the reuse check came to.
enum Found {
    /// What was found, and each configuration's head and its re-stamped head line.
    Hit(files::Reusable, Vec<(Head, Vec<u8>)>),
    /// The reason the kernel runs, when there is one to tell.
    Miss(Option<String>),
}

/// The reuse check, over a key that is first held to the dump and the binary it names.
fn look_for_tables(run: &Run<'_>) -> Result<Found, Failure> {
    let request = run.request;
    let (Some(reuse), Some(inputs)) = (&request.reuse, &request.inputs) else {
        return Ok(Found::Miss(None));
    };
    let dump = hex(&sha2::Sha256::digest(run.spec));
    if dump != reuse.line("spec") {
        return Err(Failure::Error(format!(
            "reuse.lines.spec is {:?}, where the dump at {} hashes to {dump}",
            reuse.line("spec"),
            request.spec
        )));
    }
    let relink = kernel_run::relink_shared(
        Path::new(&request.relink_lock),
        request.limits.relink,
        run.watch,
    )?;
    kernel_run::check_binary(Path::new(&request.kernel), Some(reuse.line("binary")))?;
    drop(relink);
    let directory = Path::new(&request.directory);
    let why = if reuse.force {
        "--fresh-tables asks for it".to_owned()
    } else {
        match files::reusable_tables(directory, &reuse.lines, &request.tables, &|| {
            run.watch.check()
        })? {
            Err(why) => why,
            Ok(reusable) => match files::restamped_lines(directory, &request.tables, inputs) {
                Err(error) => format!("a head line does not re-stamp: {error}"),
                Ok(heads) => return Ok(Found::Hit(reusable, heads)),
            },
        }
    };
    run.lines
        .write(&format!("kernel_build_tables: running the crate: {why}"))?;
    Ok(Found::Miss(Some(why)))
}

pub(crate) fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Runs `work` over every item at once, a thread each, and returns their results in order, or the first failure in that order.
pub fn each<I: Send, T: Send>(
    items: impl IntoIterator<Item = I>,
    work: impl Fn(I) -> Result<T, String> + Sync,
) -> Result<Vec<T>, String> {
    let work = &work;
    std::thread::scope(|scope| {
        let running: Vec<_> = items
            .into_iter()
            .map(|item| scope.spawn(move || work(item)))
            .collect();
        let ended: Vec<Result<T, String>> = running
            .into_iter()
            .map(|thread| {
                thread
                    .join()
                    .unwrap_or_else(|_| Err("a thread of the table build panicked".to_owned()))
            })
            .collect();
        ended.into_iter().collect()
    })
}

/// Every configuration's route, and the pass's fold claimed among them.
fn plan_windows(run: &Run<'_>) -> Result<Vec<Route>, Failure> {
    let began = Instant::now();
    let directory = Path::new(&run.request.directory);
    let mut routes = each(&run.request.tables, |config| {
        windows_parts::route_of(directory, config).map_err(|error| error.to_string())
    })?;
    let mut claims = FoldClaims::from_env(Path::new(&run.request.claims));
    windows_parts::claim_folds(&mut routes, &mut claims, SEGMENT_CAP, run.counts)?;
    let of = |kind: RouteKind| routes.iter().filter(|route| route.kind == kind).count();
    run.lines.timing(
        "windows_plan",
        began.elapsed(),
        &format!(
            "segment_routes={} base_routes={}",
            of(RouteKind::Segment),
            of(RouteKind::Base)
        ),
    )?;
    Ok(routes)
}

/// A configuration's settlement and join table, each its name and its SHA-256.
type FileDigests = [(String, String); 2];

/// Holds one configuration's tables to each other before a head is committed over them: `line`, its payload's head line, to its form, the configuration and `stamp` ([`tables::head_line_rules`]); its settlement table to its form, the configuration and as many rules as the line holds; and its join table to its form and the configuration. The digest covers the window rows too, which are packed by then, so it is not computed again. Returns the settlement and the join table's names with the SHA-256 of what was read, for the record ([`files::pending_record`]), and with `keep` what the table gates read of the line.
fn check_tables(
    directory: &Path,
    config: &str,
    stamp: &str,
    line: &[u8],
    keep: bool,
) -> Result<(Option<GateTable>, FileDigests), String> {
    let name = format!("{config}'s payload");
    let (rules, kept) = if keep {
        let table = tables::gate_table(line, &name, config, stamp)?;
        (table.rules, Some(table))
    } else {
        (tables::head_line_rules(line, &name, config, stamp)?, None)
    };
    let read = |path: &Path| {
        tables::read_regular_text(path).map_err(|error| format!("{}: {error}", path.display()))
    };
    let path = files::settlement_path(directory, config);
    let at = |error: String| format!("{}: {error}", path.display());
    let text = read(&path)?;
    if text.lines().next() != Some(&format!("# settlement table, config {config}")) {
        return Err(at(format!("not {config}'s settlement table")));
    }
    let settlement = hex(&sha2::Sha256::digest(&text));
    let held = ams_kernel::artifacts::read_settlement_tsv(&text).map_err(at)?;
    if held.len() != rules {
        return Err(at(format!(
            "holds {} rules where the payload's head line holds {rules}",
            held.len()
        )));
    }
    let path = files::joins_path(directory, config);
    let text = read(&path)?;
    let joins = ams_kernel::artifacts::read_join_tsv(&text)
        .map_err(|error| format!("{}: {error}", path.display()))?;
    if joins.config != config {
        return Err(format!(
            "{}: is {}'s, not {config}'s",
            path.display(),
            joins.config
        ));
    }
    let digests = [
        (format!("settlement-{config}.tsv"), settlement),
        (
            format!("joins-{config}.tsv"),
            hex(&sha2::Sha256::digest(&text)),
        ),
    ];
    Ok((kept, digests))
}

/// Holds the spec the table [`EVERY_SET`] is built over to the dump, before anything is built or reused ([`set_projection::check`]): the kernel derives it once more and writes it (`ams-kernel derive-spec`), and a derivation it refuses fails the build with its message. The build's own kernel derives the same one from the same dump.
fn check_sets(run: &Run<'_>) -> Result<(), Failure> {
    let began = Instant::now();
    let request = run.request;
    let question = ask::Question {
        verb: "derive-spec",
        kernel: Path::new(&request.kernel),
        relink_lock: Path::new(&request.relink_lock),
        limits: request.limits,
        allocator: false,
        timings: false,
        finds: false,
    };
    let inputs = vec![("the spec".to_owned(), ask::Input::Bytes(run.spec))];
    let answer = ask::ask(question, inputs, None, <[String]>::to_vec, run.watch)?.clean();
    let index = |what: &str, dump: &str| {
        let spec = ams_kernel::parse::parse_spec(dump);
        spec.map(SpecIndex::new)
            .map_err(|error| format!("{what}: {error}"))
    };
    let dump =
        std::str::from_utf8(run.spec).map_err(|error| format!("{}: {error}", request.spec))?;
    let derived = index(
        "the spec derived for every combination of the sets",
        &answer.stdout,
    )?;
    let passed = set_projection::check(&index(&request.spec, dump)?, &derived)
        .map_err(|faults| faults.to_string())?;
    let tail = format!(
        "sets={} letters={}",
        passed.sets.len(),
        passed.renamed.len()
    );
    run.lines.timing("check_sets", began.elapsed(), &tail)?;
    Ok(())
}

/// The body of [`build`], over the `routes` it makes.
fn build_over(run: &Run<'_>, routes: &mut Vec<Route>, told: Told<'_>) -> Result<Built, Failure> {
    let Told {
        checked: told,
        committed,
    } = told;
    let request = run.request;
    let directory = Path::new(&request.directory);
    if request.every_set() {
        check_sets(run)?;
    }
    let mut began = Instant::now();
    let found = look_for_tables(run)?;
    run.watch.begin()?;
    std::fs::create_dir_all(directory)
        .map_err(|error| format!("{}: {error}", directory.display()))?;
    files::retract_reuse(directory)?;
    for stale in files::stale_table_files(directory, &request.kept())? {
        files::remove(&stale)?;
    }
    let stamp = request.inputs.as_deref().unwrap_or(UNSTAMPED);
    let mut why = None;
    // Each configuration's table digest, payload bytes and head line, in order.
    let mut kept: Vec<(String, Option<u64>, Vec<u8>)> = Vec::new();
    let mut phase_lines = Vec::new();
    let mut kernel = None;
    let mut reused = None;
    let tail = match found {
        Found::Hit(reusable, heads) => {
            let files::Reusable {
                digests,
                files,
                found,
            } = reusable;
            for (config, (digest, (head, line))) in
                request.tables.iter().zip(digests.into_iter().zip(heads))
            {
                routes.push(Route::restamped(config, directory, head, &found)?);
                kept.push((digest, None, line));
            }
            reused = Some(files);
            "reused=true".to_owned()
        }
        Found::Miss(reason) => {
            why = reason;
            kernel_proc::raise_descriptor_limit();
            if request.inputs.is_some() {
                *routes = plan_windows(run)?;
            }
            run.watch.check()?;
            began = Instant::now();
            let takers = if routes.is_empty() {
                request.tables.iter().map(|_| Taker::Head).collect()
            } else {
                routes.iter_mut().map(Taker::Route).collect()
            };
            let call = Call {
                kernel: Path::new(&request.kernel),
                relink_lock: Path::new(&request.relink_lock),
                binary: request.reuse.as_ref().map(|reuse| reuse.line("binary")),
                spec: run.spec,
                directory,
                configs: &request.tables,
                inputs: stamp,
                threads: request.threads,
                scratch_beside_default: request.scratch_beside_default,
                modes: &request.modes,
                limits: request.limits,
                starting: &|| files::withdraw_head_files(directory, &request.tables),
            };
            let ran = kernel_run::run(&call, takers, run.counts, run.watch)?;
            for (answer, taken) in ran.answers.into_iter().zip(ran.taken) {
                kept.push((answer.digest, Some(answer.windows_bytes), taken.head));
            }
            phase_lines = ran.timings;
            if run.lines.timings && !phase_lines.is_empty() {
                run.lines.write(&phase_lines.join("\n"))?;
            }
            let peaks = Peaks {
                resident: Some(ran.resident),
                footprint: ran.footprint,
            };
            kernel = Some(peaks);
            let record = request.record.iter().map(request::Record::tokens);
            record
                .chain(peaks.tokens())
                .collect::<Vec<String>>()
                .join(" ")
        }
    };
    phase_lines.push(
        run.lines
            .timing("kernel_build_tables", began.elapsed(), &tail)?,
    );
    let total = request.tables.len();
    let keep = told.is_some();
    let (held, checked): (Vec<_>, Vec<_>) = each(
        request.tables.iter().zip(&kept),
        |(config, (_, _, line))| check_tables(directory, config, stamp, line, keep),
    )?
    .into_iter()
    .unzip();
    let checked = checked.concat();
    for done in 1..=total {
        run.lines.progress(done, total, "configurations")?;
    }
    if let Some(tell) = told {
        tell(Checked {
            tables: held.into_iter().flatten().collect(),
            lines: phase_lines.clone(),
            kernel,
        })?;
    }
    let configs = if routes.is_empty() {
        run.watch.proceed(run.decides)?;
        request
            .tables
            .iter()
            .zip(kept)
            .map(|(config, (digest, windows_bytes, _))| BuiltConfig {
                config: config.clone(),
                digest,
                route: None,
                reason: None,
                wrote: None,
                windows_bytes,
            })
            .collect()
    } else {
        commit_all(run, routes, stamp, kept, committed)?
    };
    let pending = match &request.reuse {
        Some(reuse) => {
            let heads: Vec<(String, String, Head)> = routes
                .iter()
                .zip(&configs)
                .filter_map(|(route, built)| {
                    let head = route.committed.clone()?;
                    Some((built.config.clone(), built.digest.clone(), head))
                })
                .collect();
            match files::pending_record(directory, &reuse.lines, &heads, &checked, reused.as_ref())
            {
                Ok(pending) => Some(pending),
                Err(error) => {
                    run.lines.warn(&format!(
                        "run_build: the table build has no record to settle, so the next one runs the crate: {error}"
                    ))?;
                    None
                }
            }
        }
        None => None,
    };
    Ok(Built {
        reused: reused.is_some(),
        why,
        configs,
        lines: phase_lines,
        kernel,
        pending,
    })
}

/// Commits every route's head, in order, a stop looked for before each ([`Watch::proceed`]). A pass that reuses its tables stages every re-stamped head file first, all at once, since packing one is most of its commit.
fn commit_all(
    run: &Run<'_>,
    routes: &mut [Route],
    stamp: &str,
    mut kept: Vec<(String, Option<u64>, Vec<u8>)>,
    committed: Committed<'_>,
) -> Result<Vec<BuiltConfig>, Failure> {
    let began = Instant::now();
    let staging = each(routes.iter_mut().zip(&kept), |(route, (_, _, line))| {
        let began = Instant::now();
        if route.state() == RouteState::Planned {
            windows_parts::stage_restamp(route, line).map_err(|error| error.to_string())?;
        }
        Ok(began.elapsed())
    })?;
    // Every head file is staged by now, whichever way its line came.
    for (_, _, line) in &mut kept {
        *line = Vec::new();
    }
    let total = routes.len();
    let mut configs = Vec::new();
    for (place, (route, staged)) in routes.iter_mut().zip(staging).enumerate() {
        let (digest, windows_bytes, _) = &kept[place];
        run.watch.proceed(run.decides && place + 1 == total)?;
        let began = Instant::now();
        let head = match windows_parts::pack_config(route, stamp, digest, run.counts) {
            Ok((head, _)) => head,
            Err(error) if route.state() == RouteState::Committed => {
                return Err(Failure::Error(format!(
                    "{}'s new windows head is in place, and then: {error}",
                    route.config
                )));
            }
            Err(error) => return Err(error.into()),
        };
        committed(&route.config, &head);
        let (wrote, note) = note(route, &head);
        run.lines.timing(
            &format!("pack_windows[{}]", route.config),
            staged + began.elapsed(),
            &note,
        )?;
        run.lines
            .progress(place + 1, total, "packed configurations")?;
        configs.push(BuiltConfig {
            config: route.config.clone(),
            digest: digest.clone(),
            route: Some(route.kind.name()),
            reason: route.reason.map(windows_parts::BaseReason::name),
            wrote: Some(wrote),
            windows_bytes: *windows_bytes,
        });
    }
    run.lines
        .timing("pack_windows_total", began.elapsed(), "")?;
    Ok(configs)
}

/// What the pass wrote, and the tail of its `[t] pack_windows[<config>]` line.
fn note(route: &Route, head: &Head) -> (&'static str, String) {
    let wrote = match (route.kind, &route.part) {
        (RouteKind::Segment, None) => "head",
        (kind, _) => kind.name(),
    };
    let mut tokens = vec![format!("wrote={wrote}")];
    if let Some(reason) = route.reason {
        tokens.push(format!("reason={}", reason.name()));
    }
    if route.forced {
        tokens.push("overrun=true".to_owned());
    }
    if let Some(part) = &route.part {
        tokens.push(format!(
            "rows_written={} rows_bytes={} packed_bytes={}",
            part.rows, part.rows_bytes, part.size
        ));
    }
    let head_file = head
        .stamps
        .get(HEAD_FILE_STAMP)
        .and_then(|stamp| stamp.get("size"))
        .and_then(serde_json::Value::as_u64)
        .unwrap_or_default();
    tokens.push(format!("head_file_bytes={head_file}"));
    tokens.push(format!("segments={}", head.segments.len()));
    (wrote, tokens.join(" "))
}

#[cfg(test)]
mod tests;
