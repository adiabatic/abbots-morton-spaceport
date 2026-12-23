//! Runs a named set of settlement configurations concurrently: the table build, which writes each configuration's tables into a directory ([`run_configs_tables`]), and the string replay, which walks each configuration's persisted rules ([`run_configs_replay`]).
//!
//! The output does not depend on the thread count. All configurations share one [`SpecIndex`], which has no mutable state. The engine, the window options, the two slot filters, the liveness probe, and the fiber deriver are built inside the fixpoint on each call, so each configuration has its own. Enumerations share only `default`'s finished memo, a read-only snapshot behind an [`Arc`] that each delta reads through an exclusion saying which of its windows it may use ([`crate::memo`]). `default`'s enumeration finishes before any delta starts; a configuration enumerated from scratch beside it reads no memo. `default`'s fold preparation then runs in one of the wave's worker slots and does not use the memo. A table build's folds also share what [`crate::crossconfig`] exchanges between them, each configuration's published rules and the rows it sends the others, read only at the rendezvous [`run_configs_tables`] describes, so no fold depends on when another finished.
//!
//! Parallelism stops at the configuration. A configuration's product depends only on its row set, not on the order the worklist visits windows, because a class-grain row is traced at its fiber's canonical representative. The fixpoint keeps its LIFO worklist order fixed anyway. A configuration's `cited_provenance` is what its one engine fired while tracing its windows. Splitting one configuration's worklist across threads would require the threads to share one engine's memo and fired set to reproduce the sequential result, which would cost what the split was meant to save.

use std::cmp::Reverse;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use crate::artifacts;
use crate::crossconfig::{self, ForeignRow, Imports, SharedRules, Source, SourceRows, Spellings};
use crate::engine::{EngineModes, GroupedSweeps, MemoCeilings, TraceCeiling};
use crate::error::CheckError;
use crate::every_set;
use crate::fixpoint::{self, EnumerationModes, MemoAccess};
use crate::fold::{self, Rule};
use crate::hash::HashSet;
use crate::index::SpecIndex;
use crate::memo::{
    Exclusion, MemoSnapshot, SNAPSHOT_CACHE_BLOCKS, SharedMemo, SnapshotPacking, unlocking_runes,
};
use crate::model::Sym;
use crate::options::WindowOptions;
use crate::replay;
use crate::row_merge;
use crate::rulefold::RuleFold;
use crate::stream::FixpointProduct;
use crate::witness;

/// One configuration to run: the token that names it (the `<config>` in its artifact filenames, its windows head's `config`, and the label on its timing lines) and the features the token resolves to.
pub struct Configuration<'a> {
    pub token: &'a str,
    pub features: Vec<Sym>,
}

/// Which in-process memo a table build's deltas may read before they settle a window themselves ([`crate::memo`]).
///
/// - `default_memo_sharing`: `default` enumerates first, and every other configuration but those `scratch_beside_default` starts beside it then reads `default`'s finished memo for the windows that name none of its own unlocking runes. When it is off, no configuration reads `default`'s in-process memo; `tests/cli.rs` checks that both settings write the same tables.
/// - `scratch_beside_default`: in a build that shares `default`'s memo, at most how many of the deltas, taken heaviest first from [`delta_worklist`], enumerate from scratch instead, starting at the same moment as `default` rather than after it. They are taken in whole tiers of equal unlocking-rune count ([`scratch_tiers`]), and the count is capped at the delta count and at one less than the worker slots, so `default`'s enumeration and theirs never run more than the width at once. The tables are the same bytes either way.
/// - `verdict_sharing`: in a build where at least one delta reads `default`'s memo, `default` also publishes its liveness verdicts in that memo, for each distinct unlocking-rune set among those deltas ([`verdict_groups`]), and each delta is served the ones its exclusion admits, rerunning only the asks that name one of its unlocking runes ([`crate::liveness`]). A build whose deltas all enumerate from scratch publishes none, since the capture costs `default` time. The tables are the same bytes either way.
/// - `memo_ceilings`: the ceilings each configuration's engine holds its prospect and candidate memos to, [`fixpoint::TABLE_MEMO_CEILINGS`] unless the caller sets others. The tables are the same bytes at any ceiling.
/// - `trace_ceiling`: the ceiling each configuration's engine holds its trace memo to whenever no delta reads that memo, which is every delta and `default` once no delta is left to read it ([`default_access`]), [`fixpoint::TABLE_TRACE_CEILING`] unless the caller sets another. The tables are the same bytes at any ceiling.
/// - `snapshot_packing`: how `default` packs its snapshot at its release when a delta reads it ([`crate::memo::SnapshotEntries`]), and `snapshot_cache_blocks`: how many decoded blocks of it each delta's engine caches, [`SNAPSHOT_CACHE_BLOCKS`] unless the caller sets another. The tables are the same bytes under any packing and at any cache size.
#[derive(Clone, Debug)]
pub struct MemoSharing {
    pub default_memo_sharing: bool,
    pub scratch_beside_default: usize,
    pub verdict_sharing: bool,
    pub memo_ceilings: MemoCeilings,
    pub trace_ceiling: TraceCeiling,
    pub snapshot_packing: SnapshotPacking,
    pub snapshot_cache_blocks: usize,
    pub grouped_sweeps: GroupedSweeps,
}

impl Default for MemoSharing {
    fn default() -> Self {
        Self {
            default_memo_sharing: true,
            scratch_beside_default: 0,
            verdict_sharing: true,
            memo_ceilings: fixpoint::TABLE_MEMO_CEILINGS,
            trace_ceiling: fixpoint::TABLE_TRACE_CEILING,
            snapshot_packing: SnapshotPacking::default(),
            snapshot_cache_blocks: SNAPSHOT_CACHE_BLOCKS,
            grouped_sweeps: GroupedSweeps::On,
        }
    }
}

/// The cap on a caller's `--threads`: the machine's available parallelism, or 1 when it reports none. It ignores QoS: under `taskpolicy -b`, which is how `make test-slowly` runs, it returns the full logical core count, not the count of cores that background priority confines the tree to (the Makefile comment on `test-slowly` says which cores those are).
pub fn available_threads() -> usize {
    std::thread::available_parallelism().map_or(1, std::num::NonZero::get)
}

/// One phase's wall-clock time as `[t] <label> <secs>s` at one decimal. `INNER_LINE` in `engine/tools/console.py` is the pattern `cycle_timings.py` parses these lines with.
pub fn timing_line(label: &str, elapsed: Duration) -> String {
    format!("[t] {label} {:.1}s", elapsed.as_secs_f64())
}

/// One fold subphase's wall-clock time at millisecond precision, so a short subphase such as the row-chain search does not round to zero.
fn fold_timing_line(label: &str, elapsed: Duration) -> String {
    format!("[t] {label} {:.3}s", elapsed.as_secs_f64())
}

/// What a run writes to stderr besides its output: phase timings and the `--cache-stats` lines. Both are off by default. A run with neither writes nothing to stderr on a clean exit. `_forward_stderr` in engine/pipeline/kernel_exec.py relies on this: when timings were not requested, it fails on any stderr after a clean exit. `heap` says whether a table build's cache stats include its heap reading (`parked_heap`, [`table_thread`]), a run of `/usr/bin/heap` that takes a few tenths of a second; `--cache-stats` sets it with the rest.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Report {
    pub timings: bool,
    pub cache_stats: bool,
    pub heap: bool,
}

impl Report {
    /// A report with timings as given and no cache stats.
    pub fn timed(timings: bool) -> Self {
        Self {
            timings,
            cache_stats: false,
            heap: false,
        }
    }

    /// Whether this run writes nothing to stderr.
    pub fn silent(self) -> bool {
        !self.timings && !self.cache_stats
    }
}

/// Runs `answer` on every configuration with at most `workers` at once, and returns the results in the order the configurations were listed.
///
/// Each worker claims the next configuration from a shared counter, runs it, and claims again, so one worker walks the list in order and several share it without a plan ([`claim_positions`]). Each result carries its configuration's list position and is put back in list order by that position, so the caller's stdout and stderr do not depend on scheduling.
///
/// A `workers` of 0 runs one worker: the count caps concurrency, and walking the list takes at least one. The first failure stops further claims, since the output of a failed run is not usable anyway. The error returned is the one at the earliest list position among the failures that occurred.
fn claim_all<T: Send, E: Send>(
    configs: &[Configuration<'_>],
    workers: usize,
    answer: impl Fn(&Configuration<'_>) -> Result<T, E> + Sync,
) -> Result<Vec<T>, E> {
    let work: Vec<(usize, &Configuration<'_>)> = configs.iter().enumerate().collect();
    claim_positions(&work, workers, |config| answer(config))
        .map(|placed| place_answers(placed, configs.len()))
}

/// [`claim_all`]'s scheduler over any worklist, `workers` wide. Each worklist item carries the position its result belongs at, and results come back as `(position, result)` pairs, so a caller can order its worklist by cost and still place every result where it was listed ([`place_answers`] turns the pairs into a list). The first failure stops further claims. The error returned is from the failed item with the earliest carried position, which may differ from the earliest claimed. Items are claimed in list order and a claimed item always runs to its end, so over a worklist listed in position order every item listed before the reported failure has run, which is what lets the ligature outgoing check ([`crate::ligature_outgoing`]) report the first failure in its own order whatever the width.
pub(crate) fn claim_positions<W: Sync, T: Send, E: Send>(
    work: &[(usize, W)],
    workers: usize,
    answer: impl Fn(&W) -> Result<T, E> + Sync,
) -> Result<Vec<(usize, T)>, E> {
    let next = AtomicUsize::new(0);
    let stop = AtomicBool::new(false);
    let answer = &answer;
    let claimed: Vec<_> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..workers.max(1))
            .map(|_| scope.spawn(|| claim_items(work, &next, &stop, answer)))
            .collect();
        handles
            .into_iter()
            .map(|handle| {
                handle
                    .join()
                    .unwrap_or_else(|panic| std::panic::resume_unwind(panic))
            })
            .collect()
    });
    let mut placed: Vec<(usize, T)> = Vec::with_capacity(work.len());
    let mut failure: Option<(usize, E)> = None;
    for outcome in claimed {
        match outcome {
            Ok(answered) => placed.extend(answered),
            Err((listed, error)) => {
                if failure.as_ref().is_none_or(|(worst, _)| listed < *worst) {
                    failure = Some((listed, error));
                }
            }
        }
    }
    match failure {
        Some((_, error)) => Err(error),
        None => Ok(placed),
    }
}

/// Turns `(position, result)` pairs into one result per position, in position order. A run that reported no failure has a result for every position, since claiming stops only on a failure or at the end of the list.
fn place_answers<T>(answered: Vec<(usize, T)>, count: usize) -> Vec<T> {
    let mut placed: Vec<Option<T>> = (0..count).map(|_| None).collect();
    for (listed, one) in answered {
        placed[listed] = Some(one);
    }
    placed
        .into_iter()
        .map(|one| one.expect("a run with no failure placed every configuration"))
        .collect()
}

/// One worker's loop: claim the next item, run it, and repeat until the list is exhausted or any worker has failed. Each result is paired with its item's position. A failure sets the stop flag and is returned with its position, which [`claim_positions`] compares to pick the earliest.
fn claim_items<W, T, E>(
    work: &[(usize, W)],
    next: &AtomicUsize,
    stop: &AtomicBool,
    answer: &(impl Fn(&W) -> Result<T, E> + Sync),
) -> Result<Vec<(usize, T)>, (usize, E)> {
    let mut mine: Vec<(usize, T)> = Vec::new();
    while !stop.load(Ordering::Relaxed) {
        let position = next.fetch_add(1, Ordering::Relaxed);
        let Some((listed, item)) = work.get(position) else {
            break;
        };
        match answer(item) {
            Ok(answered) => mine.push((*listed, answered)),
            Err(error) => {
                stop.store(true, Ordering::Relaxed);
                return Err((*listed, error));
            }
        }
    }
    Ok(mine)
}

/// One delta in the wave's worklist: the configuration and its unlocking runes ([`unlocking_runes`]), computed once when the worklist is built because both the claim order and the delta's memo exclusion read them.
struct DeltaWork<'c> {
    config: &'c Configuration<'c>,
    unlocking: HashSet<Sym>,
}

/// The wave's worklist: every configuration except the one at `default_position`, each paired with its list position, sorted by unlocking-rune count, largest first, with list position as the tie-break.
///
/// The count estimates how long a delta traces on its own: a delta whose features unlock more runes can use less of `default`'s memo and enumerates more itself. The estimate only has to separate the memo-heavy deltas from the cheap ones. Starting the heavy ones first ends the wave sooner when the machine runs fewer slots than there are deltas, because a heavy delta started last would run alone while the other slots sit idle. The same order picks the deltas a build starts from scratch beside `default` (`MemoSharing::scratch_beside_default`), the heaviest first, since `default`'s memo would save them the least. The order cannot change the output: each delta reads only `default`'s snapshot, never another delta's output, and each result is placed by its list position.
fn delta_worklist<'c>(
    index: &SpecIndex,
    configs: &'c [Configuration<'c>],
    default_position: usize,
) -> Vec<(usize, DeltaWork<'c>)> {
    let mut work: Vec<(usize, DeltaWork<'c>)> = configs
        .iter()
        .enumerate()
        .filter(|(listed, _)| *listed != default_position)
        .map(|(listed, config)| {
            let unlocking = unlocking_runes(index, &config.features);
            (listed, DeltaWork { config, unlocking })
        })
        .collect();
    work.sort_by_key(|(listed, work)| (Reverse(work.unlocking.len()), *listed));
    work
}

/// The unlocking-rune sets `default` publishes its liveness verdicts for: one per distinct set among the deltas that read its memo, in worklist order, and none when no delta does ([`crate::liveness`]).
fn verdict_groups(deltas: &[(usize, DeltaWork<'_>)]) -> Vec<HashSet<Sym>> {
    let mut groups: Vec<HashSet<Sym>> = Vec::new();
    for (_, work) in deltas {
        if !groups.contains(&work.unlocking) {
            groups.push(work.unlocking.clone());
        }
    }
    groups
}

/// The memo access `default`'s enumeration runs under, given the deltas that will read its memo: no shared memo, its own memo kept only when some delta reads it and packed under `sharing`'s packing, its verdicts published for those deltas' unlocking-rune sets when `sharing` shares verdicts ([`verdict_groups`]), and `sharing`'s ceilings. So when every delta starts from scratch, `default` keeps no memo and releases it at its release point, as they do, and holds its trace memo to the trace ceiling as they do; while a delta is left to read it, `default`'s trace memo keeps every window.
fn default_access(sharing: &MemoSharing, deltas: &[(usize, DeltaWork<'_>)]) -> MemoAccess {
    MemoAccess {
        shared_memos: Vec::new(),
        keep_memo: !deltas.is_empty(),
        publish_verdicts: if sharing.verdict_sharing {
            verdict_groups(deltas)
        } else {
            Vec::new()
        },
        memo_ceilings: sharing.memo_ceilings,
        trace_ceiling: sharing.trace_ceiling,
        snapshot_packing: sharing.snapshot_packing,
        snapshot_cache_blocks: sharing.snapshot_cache_blocks,
        grouped_sweeps: sharing.grouped_sweeps,
        stop: None,
    }
}

/// How many entries at the head of the wave's worklist a build starts from scratch beside `default` when it may start up to `most`: the longest head of at most `most` entries that takes whole tiers of equal unlocking-rune count, so it ends at the end of the worklist or where the count drops. A delta whose count ties one taken would still run as a delta after `default`'s enumeration, on the build's path as long as the one taken would have been, while `default` enumerates more slowly beside the ones taken; so part of a tier costs time and saves none.
fn scratch_tiers(work: &[(usize, DeltaWork<'_>)], most: usize) -> usize {
    (0..=most.min(work.len()))
        .rev()
        .find(|&count| {
            count == 0
                || count == work.len()
                || work[count - 1].1.unlocking.len() != work[count].1.unlocking.len()
        })
        .unwrap_or(0)
}

/// One configuration's table build result: the digest [`artifacts::table_digest`] computes over its decision and join tables, the bytes its window file took ([`artifacts::write_windows`]), and its timing lines.
#[derive(Debug)]
pub struct TableAnswer {
    pub digest: String,
    pub windows_bytes: u64,
    pub timed: Vec<String>,
}

/// How many exchange rounds a table build allows before it gives up. Each round that does not end the exchange imports at least one window that no configuration held before it, so the bound only catches a fault in the exchange itself.
const EXCHANGE_ROUNDS: usize = 64;

/// Builds every configuration's settlement table, join table, window file, and digest under `outdir`, running at most `workers` enumerations or folds at once. Each delta reads `default`'s memo where `sharing` allows. `previous` lists, by listed position, each configuration's previous windows rows, its base and then its segments ([`row_merge::PriorPart`]), against which its window file holds only the rows that differ ([`artifacts::write_windows`]); a configuration with none, or past the list's end, writes its whole enumeration.
///
/// Every configuration runs on a thread of its own from its enumeration to its files, because its product and window options hold `Rc`s and cannot cross threads (`EnumeratedTables`). The threads meet on a `Board`, which grants `workers` slots in ticket order and holds the rendezvous of the exchange:
///
/// - Each configuration enumerates, then prepares its fold ([`fold::Prepared`]), folds its rules from its own rows, publishes them in canonical labels ([`crossconfig::SharedRules`]), and parks its prepared product ([`fold::Parked`]), all inside one slot, so that every product waits compact beside the deltas still enumerating.
/// - Once every configuration has published and parked, the exchange runs in rounds ([`crossconfig`]), each configuration reading its parked product in place. In each, every configuration evaluates every configuration's rules over its own rows, for the inputs any configuration refolded in the last round, and leaves each other configuration the rows that configuration answers wrongly where the shipped order lets that answer fire, and the rows one of the evaluator's own rules answers where that configuration publishes the rule's key with another outcome, wherever that configuration's own rule ships ([`crossconfig::exports`]); then every configuration takes in what it was left, refolds the inputs that gained rows, and publishes again. When no configuration took in anything and two still publish a key with two outcomes, one round over those keys' inputs sends more ([`crossconfig::exports`]'s `splitting`). The rounds end when no configuration took in anything and there is no such key or that round was the last, and a configuration fails if another still publishes one of its rule keys with another outcome ([`crossconfig::one_outcome_per_key`]), which the emitter refuses. The exchange holds no slot: what a configuration holds through it is its parked product, the few blocks of it its reader keeps decoded, and one input decoded while that input refolds.
/// - Each configuration then finishes its fold inside a slot, still from its parked product: the partition replay over its own and its imported rows, the certificates, the three artifact files, with the merge of its window rows against its previous ones when it has any, and the digest.
///
/// When `default_memo_sharing` is on and the set has the no-feature configuration and at least one other, `default` enumerates on the calling thread, taking no slot. Beside it, the head of [`delta_worklist`] that [`scratch_tiers`] takes from at most `scratch_beside_default` entries, capped at one less than `workers`, enumerates from scratch on threads of their own from the start, each taking a slot in that order; with none of them, `default` enumerates alone. `default` keeps its memo only while a delta is left to read it ([`default_access`]). The calling thread then continues as `default`'s thread, whose preparation takes the next slot, while each remaining delta takes a slot in [`delta_worklist`] order and reads `default`'s memo behind an exclusion of its own unlocking runes; `default`'s memo is freed when the last delta has enumerated. A failure or a panic in `default`'s enumeration halts the board, so the configurations enumerating beside it stop at their next turn. When `default_memo_sharing` is off, or the set has no `default` or nothing beside it, there is no in-process memo to share, and every configuration enumerates from scratch, reading no memo and keeping none, and takes its slot in list order.
///
/// The output does not depend on the width or on which thread finishes first: each step of the exchange reads only what every configuration published before the last rendezvous, a receiver takes its rows in list order of their sources, and results, digests and `[t]` lines are placed by list position. A configuration that fails before the exchange ends halts the board, which releases every thread waiting on it; one that fails while it finishes halts nothing, since no other configuration waits on it then, so every configuration still finishes. The error reported is the earliest-listed configuration's own among those that failed, never a halt.
///
/// It removes nothing from `outdir`: the build crate (engine/build-rs/src/table_build.rs) has it write into the build's artifact directory beside other artifacts, and deleting the tables of configurations the build no longer names is not this function's job.
#[allow(clippy::too_many_arguments)]
pub fn run_configs_tables(
    index: &SpecIndex,
    configs: &[Configuration<'_>],
    modes: EnumerationModes,
    outdir: &Path,
    inputs: &str,
    workers: usize,
    report: Report,
    sharing: MemoSharing,
    previous: &[Vec<row_merge::PriorPart>],
    windows: &[Option<PathBuf>],
) -> Result<Vec<TableAnswer>, String> {
    std::fs::create_dir_all(outdir).map_err(|error| format!("{}: {error}", outdir.display()))?;
    let spellings = Spellings::new(
        index,
        configs
            .iter()
            .map(|config| (config.token, config.features.as_slice())),
    );
    let board = Board::new(configs.len(), workers.max(1));
    let run = TableRun {
        index,
        outdir,
        inputs,
        report,
        spellings: &spellings,
        board: &board,
        previous,
        windows,
        exchange: true,
        spare: None,
    };
    let default_position = sharing
        .default_memo_sharing
        .then(|| configs.iter().position(|config| config.features.is_empty()))
        .flatten()
        .filter(|_| configs.len() > 1);
    let Some(default_position) = default_position else {
        let ended: Vec<(usize, Result<TableAnswer, Stop>)> = std::thread::scope(|scope| {
            // Armed while the threads are spawned: one the system refuses panics here, and the ones running would wait for it.
            let mut watch = Watch {
                board: run.board,
                armed: true,
            };
            let handles: Vec<_> = configs
                .iter()
                .enumerate()
                .map(|(listed, config)| {
                    let (run, sharing) = (&run, &sharing);
                    scope.spawn(move || {
                        let answer = table_thread(run, listed, config.token, listed, || {
                            enumerate_from_scratch(run, config, modes, sharing)
                        });
                        (listed, answer)
                    })
                })
                .collect();
            watch.armed = false;
            joined(handles)
        });
        return settle_ends(ended, configs.len());
    };
    let default = &configs[default_position];
    let rest = delta_worklist(index, configs, default_position);
    let scratch = scratch_tiers(
        &rest,
        sharing.scratch_beside_default.min(workers.max(1) - 1),
    );
    let (from_scratch, deltas) = rest.split_at(scratch);
    let (run, sharing) = (&run, &sharing);
    let ended = std::thread::scope(move |scope| {
        let mut watch = Watch {
            board: run.board,
            armed: true,
        };
        let mut handles: Vec<_> = from_scratch
            .iter()
            .enumerate()
            .map(|(ticket, (listed, work))| {
                let listed = *listed;
                scope.spawn(move || {
                    let config = work.config;
                    let answer = table_thread(run, listed, config.token, ticket, || {
                        enumerate_from_scratch(run, config, modes, sharing)
                    });
                    (listed, answer)
                })
            })
            .collect();
        let pending = enumerate_config_tables(
            index,
            default,
            modes,
            report,
            default_access(sharing, deltas),
        )
        .map_err(|error| format!("{}: {error}", default.token))?;
        let memo: Option<Arc<MemoSnapshot>> = pending.memo.clone();
        handles.extend(deltas.iter().enumerate().map(|(position, (listed, work))| {
            let memo = Arc::clone(
                memo.as_ref()
                    .expect("default keeps its memo while a delta is left to read it"),
            );
            let listed = *listed;
            scope.spawn(move || {
                let config = work.config;
                let answer =
                    table_thread(run, listed, config.token, scratch + 1 + position, || {
                        let access = MemoAccess {
                            shared_memos: vec![SharedMemo {
                                memo,
                                excluded: Exclusion::of(index, work.unlocking.iter().copied()),
                            }],
                            keep_memo: false,
                            publish_verdicts: Vec::new(),
                            memo_ceilings: sharing.memo_ceilings,
                            trace_ceiling: sharing.trace_ceiling,
                            snapshot_packing: sharing.snapshot_packing,
                            snapshot_cache_blocks: sharing.snapshot_cache_blocks,
                            grouped_sweeps: sharing.grouped_sweeps,
                            stop: None,
                        };
                        enumerate_config_tables(index, config, modes, report, access)
                    });
                (listed, answer)
            })
        }));
        drop(memo);
        watch.armed = false;
        let lead = table_thread(run, default_position, default.token, scratch, move || {
            Ok(pending)
        });
        let mut ended = joined(handles);
        ended.push((default_position, lead));
        Ok::<_, String>(ended)
    })?;
    settle_ends(ended, configs.len())
}

/// What a table build answers: each configuration's tables, in list order, and those of the table `every-set` when the build was asked for it.
#[derive(Debug)]
pub struct Tables {
    pub configs: Vec<TableAnswer>,
    pub every_set: Option<TableAnswer>,
}

/// The table `every-set` as a build is asked for it: its previous windows rows, none for a whole window file, and the path that file goes to when the caller names one, as [`run_configs_tables`] takes them for a configuration.
#[derive(Clone, Debug, Default)]
pub struct EverySetRequest {
    pub previous: Vec<row_merge::PriorPart>,
    pub windows: Option<PathBuf>,
}

/// Builds the configurations' tables ([`run_configs_tables`]) and beside them the table `every-set`, over the spec [`crate::every_set`] derives, with every set on: `settlement-every-set.tsv`, `joins-every-set.tsv` and its window file, the same kinds of file the configurations get.
///
/// The table `every-set` takes no part in the exchange. It holds every window each configuration does, in letters that name their sets, so no other table's rule can fire on its windows and it needs none of theirs. It runs on a thread of its own in no slot of `workers`, starting before the first configuration, because it takes longer than any of them. Its outcome-partition replay runs on `workers` threads more when the configurations are done by the time it starts, as they are in a whole build, and on its own alone when they are not ([`fold::Parked::finish`]); each holds one decoded block, so the threads add nothing to what the build is booked at.
///
/// A spec the derivation refuses fails the build before any table starts. Otherwise a configuration's failure or panic is the one reported, and stops the table `every-set` at its next worklist item or before its last step; a failure of the table `every-set` alone is reported once the configurations are done. Its messages name the letters and the sets that are on ([`every_set::spoken`]).
#[allow(clippy::too_many_arguments)]
pub fn run_tables(
    index: &SpecIndex,
    configs: &[Configuration<'_>],
    modes: EnumerationModes,
    outdir: &Path,
    inputs: &str,
    workers: usize,
    report: Report,
    sharing: MemoSharing,
    previous: &[Vec<row_merge::PriorPart>],
    windows: &[Option<PathBuf>],
    every_set: Option<EverySetRequest>,
) -> Result<Tables, String> {
    let Some(request) = every_set else {
        let configs = run_configs_tables(
            index, configs, modes, outdir, inputs, workers, report, sharing, previous, windows,
        )?;
        return Ok(Tables {
            configs,
            every_set: None,
        });
    };
    let derived = index
        .every_set()
        .map_err(|error| format!("{}: {error}", every_set::TOKEN))?;
    std::fs::create_dir_all(outdir).map_err(|error| format!("{}: {error}", outdir.display()))?;
    let every_set = Configuration {
        token: every_set::TOKEN,
        features: every_set::sets_of(index),
    };
    let spellings = Spellings::alone(every_set.token);
    let board = Board::new(1, 1);
    let (parts, paths) = ([request.previous], [request.windows]);
    let spare = SpareThreads {
        width: workers,
        free: AtomicBool::new(false),
    };
    let run = TableRun {
        index: &derived,
        outdir,
        inputs,
        report,
        spellings: &spellings,
        board: &board,
        previous: &parts,
        windows: &paths,
        exchange: false,
        spare: Some(&spare),
    };
    let stop = Arc::new(AtomicBool::new(false));
    let access = every_set_access(&sharing, Arc::clone(&stop));
    let (run, every_set, spare) = (&run, &every_set, &spare);
    let (configs, answer) = std::thread::scope(|scope| {
        let alone = scope.spawn(move || {
            table_thread(run, 0, every_set.token, 0, || {
                enumerate_config_tables(run.index, every_set, modes, report, access)
            })
        });
        let watch = StopEverySet {
            flag: &stop,
            board: run.board,
            armed: true,
        };
        let configs = run_configs_tables(
            index, configs, modes, outdir, inputs, workers, report, sharing, previous, windows,
        );
        if configs.is_ok() {
            watch.disarm();
            spare.free.store(true, Ordering::Relaxed);
        } else {
            drop(watch);
        }
        let answer = alone
            .join()
            .unwrap_or_else(|panic| std::panic::resume_unwind(panic));
        (configs, answer)
    });
    let configs = configs?;
    let answer = settle_ends(vec![(0, answer)], 1)
        .map_err(|error| every_set::spoken(&derived, &error))?
        .pop();
    Ok(Tables {
        configs,
        every_set: answer,
    })
}

/// The memo access the table `every-set` enumerates under: no shared memo, none kept, `sharing`'s ceilings and sweeps, and the flag that stops it.
fn every_set_access(sharing: &MemoSharing, stop: Arc<AtomicBool>) -> MemoAccess {
    MemoAccess {
        memo_ceilings: sharing.memo_ceilings,
        trace_ceiling: sharing.trace_ceiling,
        grouped_sweeps: sharing.grouped_sweeps,
        stop: Some(stop),
        ..MemoAccess::default()
    }
}

/// Stops the table `every-set` when dropped, its enumeration by the flag and its later steps by the board, unless [`StopEverySet::disarm`] was called first. The configurations' build holds one, so its failure and its panic both stop the table, whose thread the build joins before it reports either.
struct StopEverySet<'a> {
    flag: &'a AtomicBool,
    board: &'a Board,
    armed: bool,
}

impl StopEverySet<'_> {
    fn disarm(mut self) {
        self.armed = false;
    }
}

impl Drop for StopEverySet<'_> {
    fn drop(&mut self) {
        if self.armed {
            self.flag.store(true, Ordering::Relaxed);
            self.board.halt();
        }
    }
}

/// What every thread of one table build reads: the spec, where to write, the report flags, the build's spellings, the board, and, by listed position, each configuration's previous windows rows and the path its window file goes to when the caller named one. `exchange` says whether the tables take windows from each other, which the table `every-set` does with none. `spare` holds the threads the configurations' tables give back to that one.
struct TableRun<'a> {
    index: &'a SpecIndex,
    outdir: &'a Path,
    inputs: &'a str,
    report: Report,
    spellings: &'a Spellings,
    board: &'a Board,
    previous: &'a [Vec<row_merge::PriorPart>],
    windows: &'a [Option<PathBuf>],
    exchange: bool,
    spare: Option<&'a SpareThreads>,
}

/// The threads of a build's width once the configurations' tables are written, for the table `every-set` to run its replay on beside its own thread.
struct SpareThreads {
    width: usize,
    free: AtomicBool,
}

impl SpareThreads {
    /// How many threads the table `every-set` may run on at this moment, its own among them.
    fn with_own(&self) -> usize {
        if self.free.load(Ordering::Relaxed) {
            self.width.max(1) + 1
        } else {
            1
        }
    }
}

/// Why a configuration's thread ended without its tables: its own failure, with the message the run reports, or a halt another configuration's failure caused while this thread waited.
enum Stop {
    Failed(String),
    Halted,
}

/// The slots, the rendezvous and the mailboxes the threads of one table build share ([`run_configs_tables`]).
///
/// A slot bounds how many configurations enumerate, prepare or finish at once. A thread asks for its first slot with a ticket, and slots go to tickets in order, so the deltas start heaviest first. The rendezvous holds every thread until all have arrived. Each configuration publishes its rules there with the canonical inputs it refolded last (`None` for every input), and each source leaves each receiver its rows. A halt wakes every waiting thread with [`Stop::Halted`].
struct Board {
    state: Mutex<BoardState>,
    turn: Condvar,
    count: usize,
}

/// The canonical inputs a configuration refolded in the last round, shared by every source that re-evaluates them.
type Refolded = Arc<HashSet<Box<str>>>;

struct BoardState {
    free: usize,
    ticket: usize,
    arrived: usize,
    generation: u64,
    halted: bool,
    published: Vec<Arc<SharedRules>>,
    refolded: Vec<Option<Refolded>>,
    mail: Vec<Vec<Vec<ForeignRow>>>,
}

impl Board {
    fn new(count: usize, slots: usize) -> Self {
        Self {
            state: Mutex::new(BoardState {
                free: slots,
                ticket: 0,
                arrived: 0,
                generation: 0,
                halted: false,
                published: (0..count).map(|_| Arc::default()).collect(),
                refolded: (0..count).map(|_| None).collect(),
                mail: (0..count)
                    .map(|_| (0..count).map(|_| Vec::new()).collect())
                    .collect(),
            }),
            turn: Condvar::new(),
            count,
        }
    }

    fn lock(&self) -> MutexGuard<'_, BoardState> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn wait<'s>(&self, state: MutexGuard<'s, BoardState>) -> MutexGuard<'s, BoardState> {
        self.turn
            .wait(state)
            .unwrap_or_else(PoisonError::into_inner)
    }

    /// Waits for the slot that ticket `ticket` is due.
    fn take_turn(&self, ticket: usize) -> Result<(), Stop> {
        let mut state = self.lock();
        loop {
            if state.halted {
                return Err(Stop::Halted);
            }
            if state.ticket == ticket && state.free > 0 {
                state.free -= 1;
                state.ticket += 1;
                self.turn.notify_all();
                return Ok(());
            }
            state = self.wait(state);
        }
    }

    /// Waits for any free slot.
    fn take_slot(&self) -> Result<(), Stop> {
        let mut state = self.lock();
        loop {
            if state.halted {
                return Err(Stop::Halted);
            }
            if state.free > 0 {
                state.free -= 1;
                return Ok(());
            }
            state = self.wait(state);
        }
    }

    fn give_slot(&self) {
        self.lock().free += 1;
        self.turn.notify_all();
    }

    /// Waits until every configuration has arrived.
    fn meet(&self) -> Result<(), Stop> {
        let mut state = self.lock();
        if state.halted {
            return Err(Stop::Halted);
        }
        state.arrived += 1;
        let generation = state.generation;
        if state.arrived == self.count {
            state.arrived = 0;
            state.generation += 1;
            self.turn.notify_all();
            return Ok(());
        }
        while state.generation == generation {
            if state.halted {
                return Err(Stop::Halted);
            }
            state = self.wait(state);
        }
        Ok(())
    }

    fn halt(&self) {
        self.lock().halted = true;
        self.turn.notify_all();
    }

    fn publish(
        &self,
        config: usize,
        rules: Option<SharedRules>,
        refolded: Option<HashSet<Box<str>>>,
    ) {
        let mut state = self.lock();
        if let Some(rules) = rules {
            state.published[config] = Arc::new(rules);
        }
        state.refolded[config] = refolded.map(Arc::new);
    }

    fn rules_of(&self, config: usize) -> (Arc<SharedRules>, Option<Refolded>) {
        let state = self.lock();
        (
            Arc::clone(&state.published[config]),
            state.refolded[config].clone(),
        )
    }

    fn deliver(&self, receiver: usize, source: usize, rows: Vec<ForeignRow>) {
        self.lock().mail[receiver][source] = rows;
    }

    fn collect(&self, receiver: usize) -> Vec<Vec<ForeignRow>> {
        self.lock().mail[receiver]
            .iter_mut()
            .map(std::mem::take)
            .collect()
    }

    /// Whether the last round refolded nothing anywhere.
    fn settled(&self) -> bool {
        self.lock()
            .refolded
            .iter()
            .all(|refolded| refolded.as_ref().is_some_and(|inputs| inputs.is_empty()))
    }
}

/// Halts the board when the thread that holds it ends without disarming it, by an error or by a panic, so no other thread waits on it for ever: a configuration's own, or the one that spawns them, whose panic is a thread the system refuses.
struct Watch<'b> {
    board: &'b Board,
    armed: bool,
}

impl Drop for Watch<'_> {
    fn drop(&mut self) {
        if self.armed {
            self.board.halt();
        }
    }
}

/// Joins the threads, resuming the first panic once every thread has ended.
fn joined<T>(handles: Vec<std::thread::ScopedJoinHandle<'_, T>>) -> Vec<T> {
    let mut ended: Vec<T> = Vec::with_capacity(handles.len());
    let mut panicked = None;
    for handle in handles {
        match handle.join() {
            Ok(value) => ended.push(value),
            Err(panic) => {
                panicked.get_or_insert(panic);
            }
        }
    }
    if let Some(panic) = panicked {
        std::panic::resume_unwind(panic);
    }
    ended
}

/// The run's answer from every thread's end: the earliest-listed configuration's own failure when there is one, and otherwise every configuration's tables in list order.
fn settle_ends(
    ended: Vec<(usize, Result<TableAnswer, Stop>)>,
    count: usize,
) -> Result<Vec<TableAnswer>, String> {
    let mut answered: Vec<(usize, TableAnswer)> = Vec::with_capacity(count);
    let mut failure: Option<(usize, String)> = None;
    let mut halted = false;
    for (listed, end) in ended {
        match end {
            Ok(answer) => answered.push((listed, answer)),
            Err(Stop::Failed(error)) => {
                if failure.as_ref().is_none_or(|(worst, _)| listed < *worst) {
                    failure = Some((listed, error));
                }
            }
            Err(Stop::Halted) => halted = true,
        }
    }
    match failure {
        Some((_, error)) => Err(error),
        None if halted => Err("the table build halted without a failure to report".to_owned()),
        None => Ok(place_answers(answered, count)),
    }
}

/// One configuration's table build on its own thread, from its enumeration to its files, as [`run_configs_tables`] describes. `enumerate` runs inside the slot `ticket` is due. When asked, the timing lines are the enumeration's `enumerate[<config>]` after the cache stats' `[c]` lines, then `fold.prefixes[<config>]`, then, for the table `every-set`, `fold.held[<config>]` ([`fold::Prepared::held`]), then, with the cache stats, `[c] <config> parked bytes= class_rows= fold_rows= stretches=`, the bytes its parked product's coded forms hold ([`fold::Parked::bytes`]) and how many class rows, label-grain rows and chain stretches they code, then `[c] <config> resident_parked`, the process's resident size once every configuration has parked its prepared product, and on the first-listed configuration's thread `[c] <config> rendezvous unix_ms=`, the wall-clock time of that moment in milliseconds since the Unix epoch, from which a caller that samples the process tells what it holds from the rendezvous on (`kernel_exec.RENDEZVOUS_FOLD_BYTES`), and, with the report's heap reading ([`Report`]), `[c] <config> parked_heap`, the bytes the process's malloc zones hold allocated at that point ([`crate::fixpoint::heap_bytes`]), which every other thread waits for before the exchange starts and which `kernel_exec.PARKED_FOLD_BYTES` is set from, then `fold.exchange[<config>]` (the time this configuration spent evaluating, taking in and refolding, without the waits), and `fold.partition[<config>]` at millisecond precision, then `fold.windows[<config>]`, the window file's write inside the finish, its merge against the previous rows included, at millisecond precision, then `fold[<config>]`, which covers the preparation, the parking and the finish.
fn table_thread<'a>(
    run: &TableRun<'a>,
    listed: usize,
    token: &str,
    ticket: usize,
    enumerate: impl FnOnce() -> Result<EnumeratedTables<'a>, String>,
) -> Result<TableAnswer, Stop> {
    let mut watch = Watch {
        board: run.board,
        armed: true,
    };
    let fail = |error: String| Stop::Failed(format!("{token}: {error}"));
    let timings = run.report.timings;
    run.board.take_turn(ticket)?;
    let EnumeratedTables {
        product,
        mut options,
        memo,
        mut timed,
    } = enumerate().map_err(fail)?;
    drop(memo);
    let started = Instant::now();
    let mut fold_lines: Vec<String> = Vec::new();
    let prepared = if timings {
        fold::Prepared::new(
            product,
            Some(&mut |phase: &str, elapsed: Duration| {
                fold_lines.push(fold_timing_line(&format!("fold.{phase}[{token}]"), elapsed));
            }),
        )
    } else {
        fold::Prepared::new(product, None)
    }
    .map_err(fail)?;
    timed.append(&mut fold_lines);
    let mut imports = Imports::default();
    let mut folds = prepared.unfolded();
    prepared
        .fold_inputs(run.index, &imports, None, &mut folds)
        .map_err(fail)?;
    let indexed = run.exchange.then(|| SourceRows::of(&prepared.rows()));
    if run.exchange {
        let rules = SharedRules::of(run.spellings, listed, &fold::Prepared::rules(&folds));
        run.board.publish(listed, Some(rules), None);
    }
    let prepared = if run.index.is_every_set() {
        let started = Instant::now();
        let held = prepared.held(run.index).map_err(fail)?;
        if timings {
            timed.push(fold_timing_line(
                &format!("fold.held[{token}]"),
                started.elapsed(),
            ));
        }
        held
    } else {
        prepared
    };
    let passed_over = prepared.product().passed_over.len();
    let parked = prepared.park().map_err(fail)?;
    if run.report.cache_stats {
        timed.push(format!(
            "[c] {token} parked bytes={} class_rows={} fold_rows={} stretches={}",
            parked.bytes(),
            parked.class_rows(),
            parked.fold_rows(),
            parked.stretches()
        ));
        if run.index.is_every_set() {
            timed.push(format!("[c] {token} passed_over windows={passed_over}"));
        }
    }
    let mut folding = started.elapsed();
    run.board.give_slot();

    if let Some(indexed) = &indexed {
        exchange_windows(
            run,
            listed,
            token,
            &parked,
            indexed,
            &mut imports,
            &mut folds,
            &mut timed,
        )?;
    }

    run.board.take_slot()?;
    let started = Instant::now();
    let mut fold_lines: Vec<String> = Vec::new();
    let mut reporter = |phase: &str, elapsed: Duration| {
        fold_lines.push(fold_timing_line(&format!("fold.{phase}[{token}]"), elapsed));
    };
    let finished = parked
        .finish(
            run.index,
            &mut options,
            folds,
            &imports,
            Some((run.spellings, listed)),
            &|| run.spare.map_or(1, SpareThreads::with_own),
            if timings { Some(&mut reporter) } else { None },
        )
        .and_then(|folded| {
            write_tables(run, token, listed, &folded).map(|filed| (filed, folded.replay_threads))
        });
    run.board.give_slot();
    watch.armed = false;
    let ((digest, windows_bytes, windowing), replay_threads) = finished.map_err(fail)?;
    timed.append(&mut fold_lines);
    if run.report.cache_stats && run.spare.is_some() {
        timed.push(format!("[c] {token} partition threads={replay_threads}"));
    }
    if timings {
        timed.push(fold_timing_line(
            &format!("fold.windows[{token}]"),
            windowing,
        ));
    }
    folding += started.elapsed();
    if timings {
        timed.push(timing_line(&format!("fold[{token}]"), folding));
    }
    Ok(TableAnswer {
        digest,
        windows_bytes,
        timed,
    })
}

/// One configuration's part in the exchange [`run_configs_tables`] describes, from the rendezvous at which every configuration has parked its product to the end of the rounds: `imports` gains the rows the others send, and `folds` the rules refolded over them.
#[allow(clippy::too_many_arguments)]
fn exchange_windows(
    run: &TableRun<'_>,
    listed: usize,
    token: &str,
    parked: &fold::Parked,
    indexed: &SourceRows,
    imports: &mut Imports,
    folds: &mut [Option<RuleFold>],
    timed: &mut Vec<String>,
) -> Result<(), Stop> {
    let fail = |error: String| Stop::Failed(format!("{token}: {error}"));
    let mut exchanging = Duration::ZERO;
    run.board.meet()?;
    if run.report.cache_stats {
        timed.push(format!(
            "[c] {token} resident_parked kb={}",
            crate::fixpoint::resident_kb()
        ));
        if listed == 0 {
            timed.push(format!(
                "[c] {token} rendezvous unix_ms={}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_or(0, |since| since.as_millis())
            ));
        }
        if listed == 0 && run.report.heap {
            timed.push(format!(
                "[c] {token} parked_heap bytes={}",
                crate::fixpoint::heap_bytes()
            ));
        }
        run.board.meet()?;
    }
    let mut contested: Option<HashSet<Box<str>>> = None;
    for round in 0.. {
        if round == EXCHANGE_ROUNDS {
            return Err(fail(format!(
                "the cross-configuration exchange still moved windows after {EXCHANGE_ROUNDS} rounds"
            )));
        }
        let started = Instant::now();
        let mut everyone: Vec<Arc<SharedRules>> = Vec::with_capacity(run.board.count);
        let mut inputs: Option<HashSet<Box<str>>> = Some(HashSet::default());
        for config in 0..run.board.count {
            let (rules, refolded) = run.board.rules_of(config);
            everyone.push(rules);
            inputs = match (inputs, refolded) {
                (Some(mut held), Some(more)) => {
                    held.extend(more.iter().cloned());
                    Some(held)
                }
                _ => None,
            };
        }
        let splitting = contested.is_some();
        let inputs = contested.take().or(inputs);
        if inputs.as_ref().is_none_or(|inputs| !inputs.is_empty()) {
            let published: Vec<&SharedRules> = everyone.iter().map(|rules| &**rules).collect();
            let source = Source {
                index: run.index,
                spellings: run.spellings,
                config: listed,
                rows: parked.rows(),
                indexed,
                chains: parked.chains(),
                published: &published,
            };
            let sent = crossconfig::exports(&source, inputs.as_ref(), splitting);
            for (receiver, rows) in sent.into_iter().enumerate() {
                if receiver != listed {
                    run.board.deliver(receiver, listed, rows);
                }
            }
        }
        exchanging += started.elapsed();
        run.board.meet()?;
        let started = Instant::now();
        let batches = run.board.collect(listed);
        let gained = imports
            .absorb(run.spellings, listed, &parked.rows(), batches)
            .map_err(fail)?;
        let refolded: HashSet<Box<str>> = gained
            .iter()
            .map(|input| Box::from(&*run.spellings.canonical(listed, input)))
            .collect();
        if gained.is_empty() {
            run.board.publish(listed, None, Some(refolded));
        } else {
            let wanted: HashSet<Rc<str>> = gained.into_iter().collect();
            parked
                .fold_inputs(run.index, imports, Some(&wanted), folds)
                .map_err(fail)?;
            run.board.publish(
                listed,
                Some(SharedRules::of(
                    run.spellings,
                    listed,
                    &fold::Prepared::rules(folds),
                )),
                Some(refolded),
            );
        }
        exchanging += started.elapsed();
        run.board.meet()?;
        if run.board.settled() {
            let everyone: Vec<Arc<SharedRules>> = (0..run.board.count)
                .map(|config| run.board.rules_of(config).0)
                .collect();
            let published: Vec<&SharedRules> = everyone.iter().map(|rules| &**rules).collect();
            let inputs = crossconfig::contested(&published);
            if splitting || inputs.is_empty() {
                crossconfig::one_outcome_per_key(run.spellings, listed, &published)
                    .map_err(fail)?;
                break;
            }
            contested = Some(inputs);
        }
    }
    if run.report.timings {
        timed.push(fold_timing_line(
            &format!("fold.exchange[{token}]"),
            exchanging,
        ));
    }
    Ok(())
}

/// Writes one configuration's three artifact files and returns its table digest, the bytes its window file took, and the time that file's write took. The window file goes to the path the caller named for the configuration (`--windows=`), or to `<outdir>/windows-<config>.tsv` when it named none. The settlement and join tables go through [`write_text`], which leaves a table whose bytes come out the same in place. The window file is the whole enumeration for a configuration with no previous rows, and for one with them the rows that differ, merged by key against its base and segments, which it opens here, inside the finish's slot, each through one buffer of [`row_merge::BUFFER_BYTES`] ([`artifacts::write_windows`]). The digest is over the table's own rows either way.
fn write_tables(
    run: &TableRun<'_>,
    token: &str,
    listed: usize,
    folded: &fold::Folded,
) -> Result<(String, u64, Duration), String> {
    let settlement = run.outdir.join(format!("settlement-{token}.tsv"));
    write_text(&settlement, &artifacts::settlement_tsv(&folded.decision))?;
    let joins = run.outdir.join(format!("joins-{token}.tsv"));
    write_text(&joins, &artifacts::join_tsv(&folded.joins))?;
    let windows = match run.windows.get(listed) {
        Some(Some(named)) => named.clone(),
        _ => run.outdir.join(format!("windows-{token}.tsv")),
    };
    let started = Instant::now();
    let windows_bytes = match run.previous.get(listed).filter(|parts| !parts.is_empty()) {
        Some(parts) => {
            let mut merge = row_merge::KeyedMerge::open(token, parts)?;
            artifacts::write_windows(
                run.index,
                &folded.decision,
                run.inputs,
                &windows,
                Some(&mut merge),
            )?
        }
        None => artifacts::write_windows(run.index, &folded.decision, run.inputs, &windows, None)?,
    };
    let windowing = started.elapsed();
    Ok((
        artifacts::table_digest(run.index, &folded.decision, &folded.joins),
        windows_bytes,
        windowing,
    ))
}

/// One configuration of a table build enumerated from scratch: it reads no memo and keeps none.
fn enumerate_from_scratch<'a>(
    run: &TableRun<'a>,
    config: &Configuration<'_>,
    modes: EnumerationModes,
    sharing: &MemoSharing,
) -> Result<EnumeratedTables<'a>, String> {
    let access = MemoAccess {
        memo_ceilings: sharing.memo_ceilings,
        trace_ceiling: sharing.trace_ceiling,
        grouped_sweeps: sharing.grouped_sweeps,
        ..MemoAccess::default()
    };
    enumerate_config_tables(run.index, config, modes, run.report, access)
}

/// One configuration enumerated and holding what its fold needs.
///
/// It cannot cross threads, because the product's label pool holds `Rc<str>` ([`crate::stream`]) and the window options hold `Rc<FollowerMap>` ([`crate::options`]). That is why each configuration of a table build runs on one thread from its enumeration to its files, and why a caller clones the memo out first: behind its [`Arc`], the memo is the only part of an enumeration that other configurations read. Only a configuration whose memo access set `keep_memo` has a memo here; every other one released its memo at the fixpoint's release point.
struct EnumeratedTables<'i> {
    product: FixpointProduct,
    options: WindowOptions<'i>,
    memo: Option<Arc<MemoSnapshot>>,
    timed: Vec<String>,
}

/// One configuration's enumeration for its tables: the fixpoint over what `access` allows, keeping the finished memo behind an [`Arc`] when `access` asks. The timing line is `enumerate[<config>]`, after the cache stats' `[c]` lines.
fn enumerate_config_tables<'i>(
    index: &'i SpecIndex,
    config: &Configuration<'_>,
    modes: EnumerationModes,
    report: Report,
    access: MemoAccess,
) -> Result<EnumeratedTables<'i>, String> {
    let token = config.token;
    let mut timed: Vec<String> = Vec::new();
    let mut stats: Vec<String> = Vec::new();
    let started = Instant::now();
    let fixpoint::TablesEnumeration {
        product,
        options,
        memo,
    } = fixpoint::enumerate_for_tables(
        index,
        &config.features,
        modes,
        report.cache_stats.then_some(&mut stats),
        access,
    )?;
    timed.append(&mut stats);
    if report.timings {
        timed.push(timing_line(
            &format!("enumerate[{token}]"),
            started.elapsed(),
        ));
    }
    Ok(EnumeratedTables {
        product,
        options,
        memo,
        timed,
    })
}

/// The finished settlement tables a check reads: the directory that holds them, and the SHA-256 of each as the caller knows it, by the table's name, or none for a caller that names no hash.
#[derive(Clone, Copy, Debug)]
pub struct Settlements<'a> {
    pub directory: &'a Path,
    pub sha256: &'a [(&'a str, &'a str)],
}

impl Settlements<'_> {
    /// The rules of `settlement-<table>.tsv` ([`artifacts::read_settlement_at`]).
    fn rules(&self, table: &str) -> Result<Vec<Rule>, String> {
        let sha256 = self.sha256.iter().find(|(named, _)| *named == table);
        artifacts::read_settlement_at(
            &self.directory.join(format!("settlement-{table}.tsv")),
            sha256.map(|(_, sha256)| *sha256),
        )
    }
}

/// One configuration's string replay result: the walk's counts, and its cache-stats and timing lines when requested.
pub struct ReplayAnswer {
    pub report: replay::Report,
    pub timed: Vec<String>,
}

/// Whose rules a string replay holds its configurations to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReplayRules {
    /// Each configuration's own table, `settlement-<config>.tsv`, over every text of the text set.
    Own,
    /// The one table `every-set`, `settlement-every-set.tsv`, each configuration over the texts of the text set that name a letter each of its sets changes ([`every_set::text_groups`]).
    EverySet,
}

/// Replays every configuration's persisted rules over `text_set`, at most `workers` at a time. With [`ReplayRules::EverySet`] the configurations are any combinations of the sets, no table of their own needed, and a spec with no form for every set is an error before anything is read. Each configuration reads `settlement-<config>.tsv` back from `settlements`, walks the text set, and checks the rules' first-match result against the engine's own settlement, window by window. The engine gets the enumeration's two engine mode flags but not `deep_classes`, since a replay settles single windows, which have no grain.
#[allow(clippy::too_many_arguments)]
pub fn run_configs_replay(
    index: &SpecIndex,
    configs: &[Configuration<'_>],
    modes: EnumerationModes,
    settlements: Settlements<'_>,
    rules: ReplayRules,
    text_set: replay::TextSet<'_>,
    workers: usize,
    report: Report,
) -> Result<Vec<ReplayAnswer>, CheckError> {
    if rules == ReplayRules::EverySet {
        index
            .every_set()
            .map_err(|error| format!("{}: {error}", every_set::TOKEN))?;
    }
    claim_all(configs, workers, |config| {
        run_config_replay(index, config, modes, settlements, rules, text_set, report)
            .map_err(|error| error.under(config.token))
    })
}

/// Replays one configuration: reads its rules back and walks its text set, a unit a last symbol unless the text set names one ([`replay::Replay::walk_texts`]). When asked, it returns the cache stats' `[c]` lines and a `replay[<config>]` timing line. The walk's clock stops before the cache stats are taken, so the end-of-walk resident-size sample is not counted in the walk's time; the samples a walk with cache stats takes at each unit release and each release under the text set's ceiling are.
pub fn run_config_replay(
    index: &SpecIndex,
    config: &Configuration<'_>,
    modes: EnumerationModes,
    settlements: Settlements<'_>,
    rules: ReplayRules,
    text_set: replay::TextSet<'_>,
    report: Report,
) -> Result<ReplayAnswer, CheckError> {
    let token = config.token;
    let started = Instant::now();
    let table = match rules {
        ReplayRules::Own => token,
        ReplayRules::EverySet => every_set::TOKEN,
    };
    let read = settlements.rules(table)?;
    let engine_modes = EngineModes {
        simulated_prospect: modes.simulated_prospect,
        follower_prefer_slots: modes.follower_prefer_slots,
        ..EngineModes::default()
    };
    let features = config.features.clone();
    let (mut walk, groups) = match rules {
        ReplayRules::Own => (
            replay::Replay::new(index, features, engine_modes, &read),
            Vec::new(),
        ),
        ReplayRules::EverySet => (
            replay::Replay::against_every_set(index, features, engine_modes, &read),
            every_set::text_groups(index, &config.features)?,
        ),
    };
    if report.cache_stats {
        walk.with_cache_stats(token);
    }
    let walked = walk.walk_texts(replay::TextSet {
        groups: &groups,
        ..text_set
    })?;
    let elapsed = started.elapsed();
    let mut timed = walk.take_cache_stats();
    if report.timings {
        timed.push(timing_line(&format!("replay[{token}]"), elapsed));
    }
    Ok(ReplayAnswer {
        report: walked,
        timed,
    })
}

/// One configuration's witness check with the diagnostic lines it produced.
pub struct WitnessAnswer {
    pub report: witness::Report,
    pub timed: Vec<String>,
}

/// Checks every configuration's rules against their certificates ([`witness::check`]), at most `workers` at a time. Each configuration reads `settlement-<config>.tsv` back from `settlements` and its certificates from the path at its place in `certificates`, and settles under the enumeration's two engine mode flags, as a replay does. Every configuration can name any other as the source of a guard certificate, so each check takes the whole list and its spellings.
pub fn run_configs_witness(
    index: &SpecIndex,
    configs: &[Configuration<'_>],
    modes: EnumerationModes,
    settlements: Settlements<'_>,
    certificates: &[&Path],
    workers: usize,
    report: Report,
) -> Result<Vec<WitnessAnswer>, String> {
    let named: Vec<(&str, &[Sym])> = configs
        .iter()
        .map(|config| (config.token, config.features.as_slice()))
        .collect();
    let spellings = Spellings::new(index, named.iter().copied());
    let engine_modes = EngineModes {
        simulated_prospect: modes.simulated_prospect,
        follower_prefer_slots: modes.follower_prefer_slots,
        ..EngineModes::default()
    };
    claim_all(configs, workers, |config| {
        let token = config.token;
        let started = Instant::now();
        let receiver = named
            .iter()
            .position(|(other, _)| *other == token)
            .expect("a claimed configuration is one of the list");
        let answer = (|| {
            let rules = settlements.rules(token)?;
            let certified = witness::read_certificates_at(certificates[receiver])?;
            Ok(witness::check(
                index,
                &named,
                &spellings,
                receiver,
                engine_modes,
                &rules,
                &certified,
            ))
        })()
        .map_err(|error: String| format!("{token}: {error}"))?;
        let mut timed = Vec::new();
        if report.timings {
            timed.push(timing_line(
                &format!("rule_witnesses[{token}]"),
                started.elapsed(),
            ));
        }
        Ok(WitnessAnswer {
            report: answer,
            timed,
        })
    })
}

/// Checks the rules of the table `every-set` against its certificates as [`run_configs_witness`] checks a configuration's, over the spec [`crate::every_set`] derives from `index` with every set on. Its table stands alone, so no certificate of it names another configuration.
pub fn run_every_set_witness(
    index: &SpecIndex,
    modes: EnumerationModes,
    settlements: Settlements<'_>,
    certificates: &Path,
    report: Report,
) -> Result<WitnessAnswer, String> {
    let token = every_set::TOKEN;
    let derived = index
        .every_set()
        .map_err(|error| format!("{token}: {error}"))?;
    let alone = Configuration {
        token,
        features: every_set::sets_of(index),
    };
    run_configs_witness(
        &derived,
        &[alone],
        modes,
        settlements,
        &[certificates],
        1,
        report,
    )?
    .pop()
    .ok_or_else(|| format!("{token}: the check answered nothing"))
}

/// What [`write_text`] adds to a table's name for the file it writes first.
const STAGING_SUFFIX: &str = ".partial";

/// Writes `text` to `path`, unless `path` is a regular file that already holds exactly those bytes, which it leaves alone, so an unchanged table keeps its inode and modification time.
///
/// Where the path is absent or a regular file, the text goes to a file beside it named with [`STAGING_SUFFIX`], which then takes the path's name, so the path holds the whole of the old text or of the new at every moment, and another hard link to the old file keeps the old text. A process killed before the rename leaves `settlement-<config>.tsv.partial` or `joins-<config>.tsv.partial`, whole or short, and the next write of that table replaces it, or removes it when the table's text is unchanged. The name is fixed so that this can find it, which allows one writer at a time in a directory: two builds that share one take each other's staging files. Anything else at the path, the null-device links `memory_series.route` puts at both table paths among them, is written through and never replaced.
fn write_text(path: &Path, text: &str) -> Result<(), String> {
    let fail = |error: std::io::Error| format!("{}: {error}", path.display());
    let mut staging = path.as_os_str().to_owned();
    staging.push(STAGING_SUFFIX);
    let staging = PathBuf::from(staging);
    if holds_exactly(path, text.as_bytes()).map_err(fail)? {
        return remove_if_there(&staging)
            .map_err(|error| format!("{}: {error}", staging.display()));
    }
    let replaceable = match std::fs::symlink_metadata(path) {
        Ok(metadata) => metadata.is_file(),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => true,
        Err(error) => return Err(fail(error)),
    };
    if !replaceable {
        return std::fs::write(path, text).map_err(fail);
    }
    write_anew(&staging, text).map_err(|error| format!("{}: {error}", staging.display()))?;
    take_name(&staging, path).map_err(fail)
}

/// Gives the staging file the table's name, or takes the staging file away when that fails.
fn take_name(staging: &Path, path: &Path) -> std::io::Result<()> {
    std::fs::rename(staging, path).inspect_err(|_| {
        let _ = std::fs::remove_file(staging);
    })
}

fn remove_if_there(path: &Path) -> std::io::Result<()> {
    match std::fs::remove_file(path) {
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(error),
        _ => Ok(()),
    }
}

/// Writes `text` to a new file at `path`, in place of any file or link there, whose other names it leaves alone, and takes the file away again when the write fails.
fn write_anew(path: &Path, text: &str) -> std::io::Result<()> {
    remove_if_there(path)?;
    let mut file = std::fs::File::create_new(path)?;
    file.write_all(text.as_bytes()).inspect_err(|_| {
        let _ = std::fs::remove_file(path);
    })
}

/// Whether `path` is a regular file holding exactly `bytes`. It compares the file's length first and then reads it in chunks into one small buffer on the stack, so it holds no second copy of a table, and it opens nothing but a regular file.
fn holds_exactly(path: &Path, bytes: &[u8]) -> std::io::Result<bool> {
    let metadata = match std::fs::metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error),
    };
    if !metadata.is_file() || metadata.len() != bytes.len() as u64 {
        return Ok(false);
    }
    let mut file = std::fs::File::open(path)?;
    let mut chunk = [0u8; 1 << 16];
    let mut offset = 0;
    loop {
        let read = match file.read(&mut chunk) {
            Ok(read) => read,
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        };
        if read == 0 {
            return Ok(offset == bytes.len());
        }
        if bytes.len() - offset < read || chunk[..read] != bytes[offset..offset + read] {
            return Ok(false);
        }
        offset += read;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures;
    use std::panic::AssertUnwindSafe;

    /// The default modes (the [`EnumerationModes`] default), under which the deep slots enumerate at class grain. The tests below check byte-identity across schedules under these modes.
    const DEFAULT_MODES: EnumerationModes = EnumerationModes {
        simulated_prospect: true,
        follower_prefer_slots: true,
        deep_classes: true,
    };

    /// Two configurations the fixture tells apart: `ss03` unlocks a `qsMay` entry, and `default` unlocks nothing.
    const TOKENS: [&str; 2] = ["default", "ss03"];

    /// A set whose claim order differs from its listed order: `default`; `ss09`, a delta that unlocks nothing; and `ss03`, the delta that unlocks `qsMay`, which the wave claims first although it is listed last. `ss09` has no features because the fixture declares no second feature. It still runs as a delta, because only the first no-feature configuration shares its memo.
    const PERMUTING: [&str; 3] = ["default", "ss09", "ss03"];

    /// A scratch directory for one test under `target/test-scratch`, which is gitignored. It is cleared first so a stale file cannot pass for one the run should have written, and it is not created, because creating it is part of what the run does.
    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        directory
    }

    fn configurations(index: &SpecIndex) -> Vec<Configuration<'static>> {
        configurations_of(index, &TOKENS)
    }

    fn permuting(index: &SpecIndex) -> Vec<Configuration<'static>> {
        configurations_of(index, &PERMUTING)
    }

    /// The tokens as configurations: `default`, `ss08` and `ss09` with no features, anything else with the feature its token names.
    fn configurations_of(
        index: &SpecIndex,
        tokens: &[&'static str],
    ) -> Vec<Configuration<'static>> {
        tokens
            .iter()
            .map(|token| Configuration {
                token,
                features: if matches!(*token, "default" | "ss08" | "ss09") {
                    Vec::new()
                } else {
                    vec![fixtures::sym(index, token)]
                },
            })
            .collect()
    }

    /// The `[t]` line formats that `console.INNER_LINE` parses: ordinary phases at one decimal and fold subphases at millisecond precision.
    #[test]
    fn timing_lines_use_the_shapes_the_cycle_parses() {
        assert_eq!(
            timing_line("spec_parse", Duration::from_millis(1234)),
            "[t] spec_parse 1.2s"
        );
        assert_eq!(
            timing_line("enumerate[ss03+ss05]", Duration::from_millis(90_100)),
            "[t] enumerate[ss03+ss05] 90.1s"
        );
        assert_eq!(
            timing_line("fold[default]", Duration::from_millis(4)),
            "[t] fold[default] 0.0s"
        );
        assert_eq!(
            timing_line("tables_total", Duration::from_secs(75)),
            "[t] tables_total 75.0s"
        );
        assert_eq!(
            fold_timing_line("fold.partition[default]", Duration::from_micros(1234)),
            "[t] fold.partition[default] 0.001s"
        );
    }

    /// The replay's scheduler answers every configuration in the order the caller listed them, at one worker, at more workers than configurations, and at none named, since the count caps concurrency and a cap of 0 must not mean a run that does nothing.
    #[test]
    fn every_configuration_is_answered_in_listed_order_at_any_width() {
        let index = fixtures::mini();
        let configs = permuting(&index);
        for workers in [0, 1, 8] {
            let answered = claim_all(&configs, workers, |config| {
                Ok::<_, String>(config.token.to_owned())
            })
            .expect("every configuration answers");
            assert_eq!(answered, PERMUTING, "at {workers} workers");
        }
    }

    /// With every configuration failing and one worker each, the run reports the earliest-listed configuration's failure, whichever worker reached it and however many others also failed. Position 0 is always claimed: the first claim takes it, and a worker stops claiming only after some worker has failed.
    #[test]
    fn the_error_a_run_reports_is_the_earliest_listed_one() {
        let index = fixtures::mini();
        let configs = permuting(&index);
        let error = claim_all(&configs, configs.len(), |config| -> Result<(), String> {
            Err(format!("{}: refused", config.token))
        })
        .expect_err("no configuration answers");
        assert_eq!(error, "default: refused");
    }

    /// A table build asked for neither timings nor cache stats records no line for any configuration, so `kernel_exec._forward_stderr` can treat any stderr on a clean exit as a failure.
    #[test]
    fn a_table_build_that_was_not_asked_to_report_records_nothing() {
        let index = fixtures::mini();
        let configs = configurations(&index);
        let outdir = scratch("fan-out-tables-untimed");
        let answers = run_configs_tables(
            &index,
            &configs,
            DEFAULT_MODES,
            &outdir,
            INPUTS,
            2,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect("every configuration answers");
        assert_eq!(answers.len(), configs.len());
        assert!(answers.iter().all(|answer| answer.timed.is_empty()));
        std::fs::remove_dir_all(&outdir).expect("the scratch directory is removable");
    }

    /// The inputs stamp every table build below writes its window files under.
    const INPUTS: &str = "fixture-stamp";

    /// Memo sharing with as many deltas as the width leaves room for enumerated from scratch beside `default`: none at one worker, the heavy delta at two, and both at eight.
    fn beside_default() -> MemoSharing {
        MemoSharing {
            scratch_beside_default: usize::MAX,
            ..MemoSharing::default()
        }
    }

    /// The windows one configuration took from a shared memo, as the `shared_memo_hits` line among its cache stats counts them. The line names the configuration by its features, so a delta without any, such as `ss09`, reports under `default`.
    fn shared_memo_hits(timed: &[String]) -> u64 {
        timed
            .iter()
            .find_map(|line| {
                line.strip_prefix("[c] ")?
                    .split_once(" shared_memo_hits count=")
                    .map(|(_, count)| count)
            })
            .unwrap_or_else(|| panic!("the cache stats report the shared memo hits: {timed:?}"))
            .parse()
            .expect("as a count")
    }

    /// The blocks of a shared memo one configuration decoded, as the `shared_memo_store` line among its cache stats counts them.
    fn blocks_decoded(timed: &[String]) -> u64 {
        timed
            .iter()
            .find_map(|line| {
                line.strip_prefix("[c] ")?
                    .split_once(" shared_memo_store id=0 ")?
                    .1
                    .split(' ')
                    .find_map(|field| field.strip_prefix("decoded="))
            })
            .unwrap_or_else(|| panic!("the cache stats report the store's decodes: {timed:?}"))
            .parse()
            .expect("as a count")
    }

    /// The bytes, class rows, label-grain rows and chain stretches one configuration's `parked` cache-stats line reports.
    fn parked_counts(timed: &[String]) -> [u64; 4] {
        let line = timed
            .iter()
            .find_map(|line| line.strip_prefix("[c] ")?.split_once(" parked "))
            .unwrap_or_else(|| panic!("the cache stats report the parked product: {timed:?}"))
            .1;
        let mut counts = [0u64; 4];
        for (count, (field, name)) in
            counts
                .iter_mut()
                .zip(line.split(' ').map(|field| field.split_once('=')).zip([
                    "bytes",
                    "class_rows",
                    "fold_rows",
                    "stretches",
                ]))
        {
            let (key, value) = field.expect("each field is a name and a count");
            assert_eq!(key, name, "{line}");
            *count = value.parse().expect("a count");
        }
        counts
    }

    /// Each table's files as [`table_files`] reads them.
    type Files = Vec<Vec<(String, Vec<u8>)>>;

    /// What one width of the table fan-out wrote: every configuration's digest, every configuration's files as [`table_files`] reads them, and every configuration's [`parked_counts`].
    type Filed = (Vec<String>, Files, Vec<[u64; 4]>);

    /// The files one configuration's table build writes, read back as bytes: the three tables.
    fn table_files(outdir: &Path, token: &str) -> Vec<(String, Vec<u8>)> {
        ["settlement", "joins", "windows"]
            .iter()
            .map(|family| format!("{family}-{token}.tsv"))
            .map(|name| {
                let bytes = std::fs::read(outdir.join(&name))
                    .unwrap_or_else(|error| panic!("{name} was filed: {error}"));
                (name, bytes)
            })
            .collect()
    }

    /// Asserts that `written` and `expected` hold the same files position by position, with the same names and the same bytes. Checking the name means a file only one side wrote fails on its name instead of being compared with a different file.
    fn same_files(
        written: &[Vec<(String, Vec<u8>)>],
        expected: &[Vec<(String, Vec<u8>)>],
        run: &str,
        against: &str,
    ) {
        assert_eq!(
            written.len(),
            expected.len(),
            "{run}: one entry per configuration"
        );
        for (written, expected) in written.iter().zip(expected) {
            assert_eq!(
                written.len(),
                expected.len(),
                "{run}: the files filed per configuration"
            );
            for ((name, written), (expected_name, expected)) in written.iter().zip(expected) {
                assert_eq!(name, expected_name, "{run}: the files pair by name");
                assert!(
                    written == expected,
                    "{run}: {name} is not the bytes {against} filed"
                );
            }
        }
    }

    /// Puts a directory at a configuration's settlement table path, which makes its build fail in the second half: after its enumeration and, for `default`, after the wave has started.
    fn block_settlement(outdir: &Path, token: &str) {
        std::fs::create_dir_all(outdir.join(format!("settlement-{token}.tsv")))
            .expect("a directory can occupy a settlement table's path");
    }

    /// The table fan-out writes the same bytes at every width and on every schedule, over the set whose claim order differs from its listed order. Tables and digests match per configuration at 0, 1, 2, and 8 workers. At 2, one worker takes the heavy delta and the lead claims the cheap one after `default`'s fold, which is the case the claim order is for. At 8, the deltas enumerate while `default`'s fold runs on the calling thread. They match too when every configuration enumerates from scratch, which shows that reading `default`'s memo changes no table, and when `default` publishes no verdicts, so that every delta runs every liveness probe instead of being served `default`'s. So must those of the case that enumerates deltas from scratch beside `default`, as many as the width leaves room for: none at 0 and 1 workers, the heavy delta at 2, and both at 8, where no delta reads `default`'s memo and `default` keeps none. Every run reports its cache stats, whose `shared_memo_hits` lines show that each case ran its own schedule: a delta over `default`'s memo takes windows from it, and a configuration enumerated from scratch takes none. Each delta reads `default`'s snapshot through a cache of two decoded blocks, fewer than the snapshot's, and its `shared_memo_store` line shows it decoding more blocks than that cache holds. Each configuration's `parked` line reports the same bytes, class rows, label-grain rows and chain stretches in every case, and the first-listed configuration reports when every product had parked in every case, and the heap at that moment in the one case that asks for the heap reading, two workers sharing `default`'s memo, and in no other.
    #[test]
    fn a_table_fan_out_files_the_same_bytes_at_every_width() {
        let index = fixtures::mini();
        let configs = permuting(&index);
        let root = scratch("fan-out-tables");
        let mut expected: Option<Filed> = None;
        for (arm, sharing) in [
            ("shared", MemoSharing::default()),
            (
                "from scratch",
                MemoSharing {
                    default_memo_sharing: false,
                    ..MemoSharing::default()
                },
            ),
            (
                "without verdict sharing",
                MemoSharing {
                    verdict_sharing: false,
                    ..MemoSharing::default()
                },
            ),
            ("beside default", beside_default()),
        ] {
            let sharing = MemoSharing {
                snapshot_cache_blocks: 2,
                ..sharing
            };
            for workers in [0, 1, 2, 8] {
                let outdir = root.join(arm).join(format!("at-{workers}"));
                let heap = arm == "shared" && workers == 2;
                let answers = run_configs_tables(
                    &index,
                    &configs,
                    DEFAULT_MODES,
                    &outdir,
                    INPUTS,
                    workers,
                    Report {
                        timings: false,
                        cache_stats: true,
                        heap,
                    },
                    sharing.clone(),
                    &[],
                    &[],
                )
                .expect("every configuration answers");
                assert_eq!(answers.len(), configs.len());
                let run = format!("{arm} at {workers} workers");
                let from_scratch: &[&str] = match (arm, workers) {
                    ("from scratch", _) | ("beside default", 8) => &["ss09", "ss03"],
                    ("beside default", 2) => &["ss03"],
                    _ => &[],
                };
                for (config, answer) in configs.iter().zip(&answers) {
                    let token = config.token;
                    let hits = shared_memo_hits(&answer.timed);
                    if token == "default" || from_scratch.contains(&token) {
                        assert_eq!(hits, 0, "{run}: {token} reads no shared memo");
                    } else {
                        assert!(hits > 0, "{run}: {token} reads default's memo");
                        assert!(
                            blocks_decoded(&answer.timed) > 2,
                            "{run}: {token} decodes more blocks than its cache holds"
                        );
                    }
                }
                let parked: Vec<[u64; 4]> = answers
                    .iter()
                    .map(|answer| parked_counts(&answer.timed))
                    .collect();
                assert!(
                    parked
                        .iter()
                        .all(|[bytes, class_rows, fold_rows, stretches]| {
                            *bytes > 0
                                && *class_rows > 0
                                && fold_rows >= class_rows
                                && *stretches > 0
                        }),
                    "{run}: {parked:?}"
                );
                for (reading, reported) in [
                    (" rendezvous unix_ms=", true),
                    (" parked_heap bytes=", heap),
                ] {
                    for (listed, answer) in answers.iter().enumerate() {
                        assert_eq!(
                            answer.timed.iter().any(|line| line.contains(reading)),
                            reported && listed == 0,
                            "{run}: {:?}",
                            answer.timed
                        );
                    }
                }
                let digests: Vec<String> =
                    answers.iter().map(|answer| answer.digest.clone()).collect();
                let files: Vec<_> = configs
                    .iter()
                    .map(|config| table_files(&outdir, config.token))
                    .collect();
                if let Some((expected_digests, expected_files, expected_parked)) = &expected {
                    assert_eq!(&digests, expected_digests, "{run}");
                    assert_eq!(&parked, expected_parked, "{run}");
                    same_files(
                        &files,
                        expected_files,
                        &run,
                        "the shared case at no workers",
                    );
                } else {
                    expected = Some((digests, files, parked));
                }
            }
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A table build's timing lines come back in the caller's configuration order, with each configuration's phases in the order they ran, at any width, and with the deltas enumerated from scratch beside `default`. `default`'s fold lines follow its enumerate line even when its preparation ran alongside the deltas, and `ss03`'s lines come last although its slot comes first among the deltas.
    #[test]
    fn a_table_build_times_its_phases_in_configuration_order_at_any_width() {
        let index = fixtures::mini();
        let configs = permuting(&index);
        let root = scratch("fan-out-tables-timings");
        for (arm, sharing, workers) in [1, 2, 8].into_iter().flat_map(|workers| {
            [
                ("shared", MemoSharing::default(), workers),
                ("beside default", beside_default(), workers),
            ]
        }) {
            let outdir = root.join(arm).join(format!("at-{workers}"));
            let answers = run_configs_tables(
                &index,
                &configs,
                DEFAULT_MODES,
                &outdir,
                INPUTS,
                workers,
                Report::timed(true),
                sharing,
                &[],
                &[],
            )
            .expect("every configuration answers");
            let labels: Vec<String> = answers
                .iter()
                .flat_map(|answer| &answer.timed)
                .map(|line| {
                    line.split(' ')
                        .nth(1)
                        .expect("a timing line names its phase")
                        .to_owned()
                })
                .collect();
            assert_eq!(
                labels,
                [
                    "enumerate[default]",
                    "fold.prefixes[default]",
                    "fold.exchange[default]",
                    "fold.partition[default]",
                    "fold.windows[default]",
                    "fold[default]",
                    "enumerate[ss09]",
                    "fold.prefixes[ss09]",
                    "fold.exchange[ss09]",
                    "fold.partition[ss09]",
                    "fold.windows[ss09]",
                    "fold[ss09]",
                    "enumerate[ss03]",
                    "fold.prefixes[ss03]",
                    "fold.exchange[ss03]",
                    "fold.partition[ss03]",
                    "fold.windows[ss03]",
                    "fold[ss03]"
                ],
                "{arm} at {workers} workers"
            );
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A spec whose `default` enumeration fails and whose `ss03` one closes: the label collision `fixpoint::tests::one_window_label_reached_from_two_left_states_stops_the_build` builds, where `qsPea.half` exits at two heights at one y, with a refusal of its `floor` exit gated on `ss03`, so under `ss03` it keeps one exit at that y and no two left states share a label.
    fn labels_collide_but_under_ss03() -> SpecIndex {
        labels_collide(&[])
    }

    /// [`labels_collide_but_under_ss03`]'s spec with these unlocks on ·Tea.
    fn labels_collide(tea_unlocks: &[&str]) -> SpecIndex {
        let rows = |heights: &[&str]| {
            let built: Vec<(&str, String)> = heights
                .iter()
                .map(|height| (*height, fixtures::row(height, &[])))
                .collect();
            let entries: Vec<(&str, &str)> = built
                .iter()
                .map(|(height, row)| (*height, row.as_str()))
                .collect();
            fixtures::map(&entries)
        };
        let rune = |name: &str, stance: &str, entries: &[&str], exits: &[&str], policy: &str| {
            let unlocks = if name == "qsTea" { tea_unlocks } else { &[] };
            let surface = fixtures::surface(&[
                ("entries", &rows(entries)),
                ("exits", &rows(exits)),
                ("unlocks", &fixtures::seq(unlocks)),
            ]);
            let stances =
                fixtures::map(&[(stance, &fixtures::stance(stance, &[("surface", &surface)]))]);
            fixtures::rune(name, &[("stances", &stances), ("policy", policy)])
        };
        let chain = ["qsTea", "qsMay", "qsPea", "qsTea"]
            .iter()
            .rev()
            .fold(None, |then: Option<String>, family| {
                let family = fixtures::names(&[family]);
                Some(match then {
                    None => fixtures::condition(&[("family", &family)]),
                    Some(then) => fixtures::condition(&[("family", &family), ("then", &then)]),
                })
            })
            .expect("the chain names four slots");
        let prefer = fixtures::record(&[
            ("kind", "\"prefer\""),
            ("cell", &fixtures::map(&[("exit", "\"floor\"")])),
            ("when", &fixtures::when(&[("right", &chain)])),
        ]);
        let refuse = fixtures::record(&[
            ("kind", "\"refuse\""),
            ("exit", "\"floor\""),
            ("when", &fixtures::when(&[("feature", "\"ss03\"")])),
        ]);
        let pea_policy = fixtures::policy(&[
            ("prefer", &fixtures::seq(&[&prefer])),
            ("refuse", &fixtures::seq(&[&refuse])),
        ]);
        let plain = fixtures::policy(&[]);
        let runes = fixtures::map(&[
            (
                "qsPea",
                &rune("qsPea", "half", &[], &["baseline", "floor"], &pea_policy),
            ),
            (
                "qsTea",
                &rune(
                    "qsTea",
                    "plain",
                    &["baseline", "floor"],
                    &["baseline"],
                    &plain,
                ),
            ),
            ("qsMay", &rune("qsMay", "plain", &["baseline"], &[], &plain)),
        ]);
        let registry = fixtures::registry(&[
            (
                "heights",
                &fixtures::map(&[("baseline", "0"), ("floor", "0"), ("x-height", "5")]),
            ),
            (
                "boundary_tokens",
                &fixtures::map(&[
                    ("space", r#"{"codepoint":32,"splits_runs":true}"#),
                    ("zwnj", r#"{"codepoint":8204,"splits_runs":false}"#),
                ]),
            ),
            (
                "families",
                &fixtures::map(&[
                    ("qsPea", r#"{"codepoint":58960,"sequence":null}"#),
                    ("qsTea", r#"{"codepoint":58962,"sequence":null}"#),
                    ("qsMay", r#"{"codepoint":58981,"sequence":null}"#),
                ]),
            ),
        ]);
        fixtures::index_of(&fixtures::dump(&runes, &registry))
    }

    /// A build with the table `every-set` beside the configurations, over the derivation's own fixture letters.
    fn beside_every_set(
        index: &SpecIndex,
        tokens: &[&'static str],
        outdir: &Path,
        workers: usize,
        request: Option<EverySetRequest>,
    ) -> Result<Tables, String> {
        run_tables(
            index,
            &configurations_of(index, tokens),
            DEFAULT_MODES,
            outdir,
            INPUTS,
            workers,
            Report::timed(true),
            MemoSharing::default(),
            &[],
            &[],
            request,
        )
    }

    /// The table `every-set` has the same bytes at every width, it is answered apart from the configurations, it reports its own phases, and the configurations' files are the ones a build without it writes. Its rules name copies the configurations' tables have no word for, and its files say `every-set`, never the configuration of all the sets.
    #[test]
    fn the_table_every_set_is_the_same_at_every_width_and_changes_no_other() {
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let tokens = ["default", "ss03", "ss05"];
        let root = scratch("fan-out-tables-every-set");
        let without = beside_every_set(&index, &tokens, &root.join("without"), 2, None)
            .expect("the configurations build");
        assert!(without.every_set.is_none());
        assert!(!root.join("without/settlement-every-set.tsv").exists());
        let filed = |outdir: &Path, tokens: &[&str]| -> Files {
            tokens
                .iter()
                .map(|token| table_files(outdir, token))
                .collect()
        };
        let six = filed(&root.join("without"), &tokens);
        let mut first: Option<(Files, String)> = None;
        for workers in [1, 2, 8] {
            let outdir = root.join(format!("at-{workers}"));
            let asked = Some(EverySetRequest::default());
            let tables = beside_every_set(&index, &tokens, &outdir, workers, asked)
                .expect("every table builds");
            let run = format!("with every-set at {workers} workers");
            assert_eq!(tables.configs.len(), tokens.len());
            same_files(&filed(&outdir, &tokens), &six, &run, "a build without it");
            let answer = tables.every_set.expect("the table was asked for");
            let phases: Vec<&str> = answer
                .timed
                .iter()
                .filter_map(|line| line.strip_prefix("[t] ")?.split_once('['))
                .map(|(phase, _)| phase)
                .collect();
            assert_eq!(phases.first(), Some(&"enumerate"), "{phases:?}");
            assert_eq!(phases.last(), Some(&"fold"), "{phases:?}");
            assert!(!phases.contains(&"fold.exchange"), "{phases:?}");
            let one = (filed(&outdir, &[every_set::TOKEN]), answer.digest);
            let Some((files, digest)) = &first else {
                let text = String::from_utf8(one.0[0][0].1.clone()).expect("a table is text");
                assert!(text.starts_with("# settlement table, config every-set\n"));
                assert!(text.contains("qsTea@ss03_ss05"), "{text}");
                first = Some(one);
                continue;
            };
            same_files(&one.0, files, &run, "one worker");
            assert_eq!(&one.1, digest);
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The table `every-set` writes its window file where its request says.
    #[test]
    fn the_table_every_set_files_its_windows_where_it_is_told() {
        let index = every_set::fixture::index_of(&every_set::fixture::letters());
        let root = scratch("fan-out-tables-every-set-windows");
        let asked = |windows: Option<PathBuf>| {
            Some(EverySetRequest {
                previous: Vec::new(),
                windows,
            })
        };
        let plain = root.join("plain");
        beside_every_set(&index, &["default"], &plain, 1, asked(None)).expect("the tables build");
        let elsewhere = root.join("rows");
        let routed = root.join("routed");
        beside_every_set(
            &index,
            &["default"],
            &routed,
            1,
            asked(Some(elsewhere.clone())),
        )
        .expect("the tables build");
        assert!(!routed.join("windows-every-set.tsv").exists());
        assert_eq!(
            std::fs::read(&elsewhere).expect("the named path holds the rows"),
            std::fs::read(plain.join("windows-every-set.tsv")).expect("as the default path does")
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A spec with no form for every set fails before a table is started, and a table `every-set` that fails on its own is what the run reports, once the configurations are filed. When a configuration fails too, the run reports the configuration.
    #[test]
    fn what_a_run_reports_when_the_table_every_set_fails() {
        let mut refused = every_set::fixture::letters();
        let gate = every_set::fixture::family(&["qsTea"]);
        refused[2].policy = vec![(
            "refuse",
            vec![every_set::fixture::rule(
                "refuse",
                &[("left", &gate), ("feature", "\"ss05\"")],
                &[("entry", "\"x-height\"")],
            )],
        )];
        let root = scratch("fan-out-tables-every-set-fails");
        let asked = || Some(EverySetRequest::default());
        let error = beside_every_set(
            &every_set::fixture::index_of(&refused),
            &["default"],
            &root,
            1,
            asked(),
        )
        .expect_err("the record has no form for every set");
        assert!(error.starts_with("every-set: "), "{error}");
        assert!(!root.exists(), "no table was started");

        let index = every_set::fixture::index_of(&every_set::fixture::letters());
        block_settlement(&root, every_set::TOKEN);
        let error = beside_every_set(&index, &["default"], &root, 1, asked())
            .expect_err("its table's path is blocked");
        assert!(error.starts_with("every-set: "), "{error}");
        table_files(&root, "default");

        block_settlement(&root.join("both"), every_set::TOKEN);
        block_settlement(&root.join("both"), "default");
        let error = beside_every_set(&index, &["default"], &root.join("both"), 1, asked())
            .expect_err("both paths are blocked");
        assert!(error.starts_with("default: "), "{error}");
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A failure of the table `every-set` names the letters and the sets that are on: over [`labels_collide_but_under_ss03`], where the configuration of ss03 builds and the text with ss03 off does not.
    #[test]
    fn a_failure_of_the_table_every_set_names_letters_and_sets() {
        let root = scratch("fan-out-tables-every-set-says");
        let unlock = every_set::fixture::unlock("ss05", None, Some("x-height"), None);
        let index = labels_collide(&[&unlock]);
        let asked = Some(EverySetRequest::default());
        let error = beside_every_set(&index, &["ss03"], &root, 1, asked)
            .expect_err("a text with ss03 off reaches the collision");
        assert!(!error.contains('@'), "{error}");
        assert!(
            error.starts_with("every-set: window [\"qsTea\"") && error.ends_with(" (with ss05 on)"),
            "{error}"
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A configuration that panics takes the build down with its panic, and the table `every-set` is not carried to its end first: a feature no symbol table holds panics as the configuration starts.
    #[test]
    fn a_configuration_that_panics_stops_the_table_every_set() {
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let root = scratch("fan-out-tables-every-set-panic");
        let mut other = crate::model::Interner::default();
        let foreign = (0..10_000)
            .map(|name| other.intern(&name.to_string()))
            .last()
            .expect("ten thousand names were interned");
        let configs = [Configuration {
            token: "default",
            features: vec![foreign],
        }];
        let panicked = std::panic::catch_unwind(AssertUnwindSafe(|| {
            run_tables(
                &index,
                &configs,
                DEFAULT_MODES,
                &root,
                INPUTS,
                1,
                Report::timed(false),
                MemoSharing::default(),
                &[],
                &[],
                Some(EverySetRequest::default()),
            )
        }));
        assert!(panicked.is_err(), "the panic is the build's");
        assert!(!root.join("settlement-every-set.tsv").exists());
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A failure a configuration returns, late in its own build, stops the table `every-set` as a panic does.
    #[test]
    fn a_configuration_that_fails_stops_the_table_every_set() {
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let root = scratch("fan-out-tables-every-set-stops");
        block_settlement(&root, "default");
        let asked = Some(EverySetRequest::default());
        let error = beside_every_set(&index, &["default"], &root, 1, asked)
            .expect_err("its table's path is blocked");
        assert!(error.starts_with("default: "), "{error}");
        assert!(!root.join("settlement-every-set.tsv").exists());
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The table `every-set` enumerates under the ceilings the build was given.
    #[test]
    fn the_table_every_set_holds_its_memos_to_the_builds_ceilings() {
        let sharing = MemoSharing {
            memo_ceilings: MemoCeilings::new(1 << 9, 1 << 8).expect("the shards take it"),
            trace_ceiling: TraceCeiling::new(1 << 10, false).expect("the shards take it"),
            ..MemoSharing::default()
        };
        assert_ne!(sharing.trace_ceiling, MemoAccess::default().trace_ceiling);
        assert_ne!(sharing.memo_ceilings, MemoAccess::default().memo_ceilings);
        let access = every_set_access(&sharing, Arc::default());
        assert_eq!(access.trace_ceiling, sharing.trace_ceiling);
        assert_eq!(access.memo_ceilings, sharing.memo_ceilings);
        assert!(access.stop.is_some());
    }

    /// Previous rows for the table `every-set` leave its window file the rows that differ from them.
    #[test]
    fn the_table_every_set_files_only_the_rows_that_differ_from_its_previous_ones() {
        let index = every_set::fixture::index_of(&every_set::fixture::letters());
        let root = scratch("fan-out-tables-every-set-previous");
        let build = |outdir: &Path, previous: Vec<row_merge::PriorPart>| {
            let asked = EverySetRequest {
                previous,
                windows: None,
            };
            beside_every_set(&index, &["default"], outdir, 1, Some(asked)).expect("it builds");
            std::fs::read_to_string(outdir.join("windows-every-set.tsv")).expect("the rows")
        };
        let whole = build(&root.join("whole"), Vec::new());
        let lines: Vec<&str> = whole.lines().collect();
        let kept: String = lines[3..].iter().map(|row| format!("{row}\n")).collect();
        let path = root.join("previous.tsv");
        std::fs::write(&path, kept).expect("the previous rows are writable");
        let part = row_merge::PriorPart {
            path: path.to_str().expect("a scratch path is text").to_owned(),
            rows: (lines.len() - 3) as u64,
        };
        assert_eq!(
            build(&root.join("merged"), vec![part]),
            format!("{}\n+\t{}\n", lines[0], lines[2])
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The combinations of the fixtures' sets that have no table of their own.
    const COMBINATIONS: [&str; 10] = [
        "ss03+ss04",
        "ss03+ss07",
        "ss04+ss05",
        "ss04+ss07",
        "ss05+ss07",
        "ss03+ss04+ss05",
        "ss03+ss04+ss07",
        "ss03+ss05+ss07",
        "ss04+ss05+ss07",
        "ss03+ss04+ss05+ss07",
    ];

    /// The configurations `tokens` name, over `index`.
    fn requested(index: &SpecIndex, tokens: &[&'static str]) -> Vec<Configuration<'static>> {
        tokens
            .iter()
            .map(|token| Configuration {
                token,
                features: token
                    .split('+')
                    .filter(|set| *set != "default")
                    .map(|set| index.sym_of(set).expect("the fixture mentions the set"))
                    .collect(),
            })
            .collect()
    }

    /// Holds the combinations `tokens` to the table `every-set` under `outdir`, over the texts of up to `max_length` letters.
    fn held_to_every_set(
        index: &SpecIndex,
        tokens: &[&'static str],
        outdir: &Path,
        max_length: usize,
    ) -> Result<Vec<replay::Report>, CheckError> {
        run_configs_replay(
            index,
            &requested(index, tokens),
            DEFAULT_MODES,
            Settlements {
                directory: outdir,
                sha256: &[],
            },
            ReplayRules::EverySet,
            replay::TextSet::all(max_length),
            2,
            Report::timed(false),
        )
        .map(|answers| answers.into_iter().map(|answer| answer.report).collect())
    }

    /// ·It exits at the x-height before any letter, any letter and then ·May, and at the baseline before any other text, and ·Pea has a form of its own under ss04 and another under ss03 and ss04 together. Neither of those two has windows of its own before the ·Pea of `default`, and each answers another one of `default`'s windows before `·May·Pea` wrongly: from that window alone, one folds a rule that joins ·It at the x-height there and the other a rule with the same slots that joins it at the baseline. The round over such rules gives each the other's window, and both read the letter after ·Pea.
    #[test]
    fn two_configurations_that_shorten_their_rules_to_one_key_are_given_the_window_that_parts_them()
    {
        use every_set::fixture::{Letter, unlock};
        let any = fixtures::names(&["qsIt", "qsMay", "qsPea"]);
        let third = fixtures::condition(&[("family", &fixtures::names(&["qsMay"]))]);
        let second = fixtures::condition(&[("family", &any), ("then", &third)]);
        let first = fixtures::condition(&[("family", &any), ("then", &second)]);
        let mut it = Letter::new("qsIt", &[], &["baseline", "x-height"]);
        it.policy = vec![(
            "prefer",
            vec![every_set::fixture::rule(
                "prefer",
                &[("right", &first)],
                &[("cell", r#"{"exit":"x-height"}"#)],
            )],
        )];
        let may = Letter::new("qsMay", &["baseline", "x-height"], &[]);
        let mut pea = Letter::new("qsPea", &["baseline", "x-height"], &[]);
        pea.unlocks = vec![
            unlock("ss04", None, None, None),
            unlock("ss03", None, None, None),
        ];
        let index = every_set::fixture::index_of(&[it, may, pea]);
        let configs = requested(&index, &["default", "ss04", "ss03+ss04"]);
        let root = scratch("one-key-two-outcomes");
        run_configs_tables(
            &index,
            &configs,
            DEFAULT_MODES,
            &root,
            INPUTS,
            2,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect("the tables build");
        for answer in run_configs_replay(
            &index,
            &configs,
            DEFAULT_MODES,
            Settlements {
                directory: &root,
                sha256: &[],
            },
            ReplayRules::Own,
            replay::TextSet::all(6),
            2,
            Report::timed(false),
        )
        .expect("the rules agree with the engine")
        {
            assert!(answer.report.texts > 0);
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The one table answers every combination as the original spec settles it, those with no table of their own among them. A wrong rule that only a text under ss03 and ss04 reaches is found by their combination, whose texts of four letters are the only ones to hold its window, and by no configuration that has a table, in a message that names letters and no copy.
    #[test]
    fn a_wrong_answer_only_a_combination_reads_is_found() {
        const BUILT: [&str; 6] = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let root = scratch("replay-every-set");
        beside_every_set(
            &index,
            &["default"],
            &root,
            1,
            Some(EverySetRequest::default()),
        )
        .expect("the tables build");
        held_to_every_set(&index, &BUILT, &root, 4).expect("the table answers the six");
        let whole = held_to_every_set(&index, &COMBINATIONS, &root, 4).expect("and the ten");
        assert!(whole.iter().all(|report| report.texts > 0));

        let path = root.join("settlement-every-set.tsv");
        let table = std::fs::read_to_string(&path).expect("the build wrote it");
        let wrong = "qsPea\t-\tqsTea@ss03\tqsIt@ss04\t-\t-\tqsPea.wrong\t-\tfixture";
        let mut lines: Vec<&str> = table.lines().collect();
        lines.insert(2, wrong);
        std::fs::write(&path, lines.join("\n") + "\n").expect("the scratch table is writable");
        held_to_every_set(&index, &BUILT, &root, 4).expect("no built configuration reads it");
        for combination in COMBINATIONS {
            let reads = combination == "ss03+ss04";
            match held_to_every_set(&index, &[combination], &root, 4) {
                Ok(_) => assert!(!reads, "{combination} reads the rule"),
                Err(error) => {
                    let error = error.finding();
                    assert!(reads, "{combination}: {error}");
                    assert!(error.starts_with(combination), "{error}");
                    assert!(error.contains("replay disagreement"), "{error}");
                    assert!(!error.contains('@'), "{error}");
                }
            }
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// A combination walks the texts that name a letter of each of its sets, and one with no such text, or over a spec with no table for every set, is refused.
    #[test]
    fn a_combination_walks_the_texts_that_are_its_own() {
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let root = scratch("replay-every-set-texts");
        beside_every_set(
            &index,
            &["default"],
            &root,
            1,
            Some(EverySetRequest::default()),
        )
        .expect("the tables build");
        let symbols = replay::alphabet(&index)
            .expect("the fixture has an alphabet")
            .len() as u64;
        let texts = |tokens: &[&'static str]| -> Vec<u64> {
            held_to_every_set(&index, tokens, &root, 2)
                .expect("the table answers them")
                .into_iter()
                .map(|report| {
                    assert_eq!(report.texts + report.skipped, symbols + symbols * symbols);
                    report.texts
                })
                .collect()
        };
        assert_eq!(texts(&["default"]), [symbols + symbols * symbols]);
        let one = 1 + 2 * symbols - 1;
        assert_eq!(texts(&["ss03", "ss03+ss05"]), [one, one]);
        assert_eq!(texts(&["ss03+ss04", "ss03+ss04+ss05"]), [2, 2]);

        let mut quiet = every_set::fixture::busy_letters();
        for letter in &mut quiet {
            letter.unlocks.retain(|unlock| !unlock.contains("ss07"));
        }
        quiet[0].unlocks = vec![every_set::fixture::unlock("ss03", None, None, Some("ss07"))];
        let index = every_set::fixture::index_of(&quiet);
        let error = held_to_every_set(&index, &["ss03+ss07"], &root, 2)
            .expect_err("ss07 is no letter's set");
        assert!(
            matches!(&error, CheckError::Error(message) if message.contains("ss07")),
            "{error}"
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// Every rule of the table `every-set` fires on its certificate, a text whose copies agree on every set, and a certificate that belongs to another rule is a failure told in letters and sets.
    #[test]
    fn the_rules_of_the_table_every_set_fire_on_their_certificates() {
        let index = every_set::fixture::index_of(&every_set::fixture::busy_letters());
        let root = scratch("witness-every-set");
        beside_every_set(
            &index,
            &["default"],
            &root,
            1,
            Some(EverySetRequest::default()),
        )
        .expect("the tables build");
        let windows = std::fs::read_to_string(root.join("windows-every-set.tsv"))
            .expect("the build wrote the windows");
        let head: serde_json::Value = serde_json::from_str(
            windows
                .lines()
                .next()
                .and_then(|line| line.split_once('\t'))
                .expect("a head line")
                .1,
        )
        .expect("the head is JSON");
        let mut certificates: Vec<String> = head["certificates"]
            .as_array()
            .expect("the head lists them")
            .iter()
            .map(|tokens| {
                let tokens: Vec<&str> = tokens
                    .as_array()
                    .expect("a certificate is a list")
                    .iter()
                    .map(|token| token.as_str().expect("of tokens"))
                    .collect();
                tokens.join("\t")
            })
            .collect();
        let held = |certificates: &[String]| {
            let path = root.join("certificates.tsv");
            std::fs::write(&path, certificates.join("\n") + "\n").expect("the scratch is writable");
            run_every_set_witness(
                &index,
                DEFAULT_MODES,
                Settlements {
                    directory: &root,
                    sha256: &[],
                },
                &path,
                Report::timed(false),
            )
            .expect("the check runs")
            .report
        };
        let whole = held(&certificates);
        assert_eq!(whole.failures, Vec::<String>::new());
        assert_eq!(
            (whole.rules, whole.witnessed),
            (certificates.len(), certificates.len())
        );
        let mixes = |certificate: &String| {
            let copies: HashSet<&str> = certificate
                .split('\t')
                .filter(|token| *token == "qsTea" || token.starts_with("qsTea@"))
                .collect();
            copies.len() > 1
        };
        assert!(
            !certificates.iter().any(mixes),
            "a certificate mixes copies"
        );
        assert_eq!(head["passed_over"], 0);
        let configuration = std::fs::read_to_string(root.join("windows-default.tsv"))
            .expect("the build wrote the windows");
        assert!(!configuration.contains("\"passed_over\""));

        let place = certificates
            .iter()
            .position(|certificate| certificate.starts_with("qsTea@ss05"))
            .expect("a rule of ·Tea under ss05");
        certificates[place] = "qsPea".to_owned();
        certificates[place + 1] = "qsTea@ss03_ss05\tqsTea@ss05".to_owned();
        let short = held(&certificates);
        assert!(!short.failures.is_empty());
        for failure in &short.failures {
            assert!(failure.starts_with("every-set rule "), "{failure}");
            assert!(!failure.contains('@'), "{failure}");
        }
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The table `every-set` replays on its own thread alone while configurations are being built, and on the build's whole width beside it once they are filed.
    #[test]
    fn the_table_every_set_takes_the_threads_the_configurations_give_back() {
        for (width, after) in [(0, 2), (1, 2), (4, 5)] {
            let spare = SpareThreads {
                width,
                free: AtomicBool::new(false),
            };
            assert_eq!(spare.with_own(), 1);
            spare.free.store(true, Ordering::Relaxed);
            assert_eq!(spare.with_own(), after);
        }
    }

    /// A failure among the configurations, or a panic, sets the flag the enumeration reads and refuses the table `every-set` its next slot; a success leaves both alone.
    #[test]
    fn a_failed_configuration_stops_the_table_every_set() {
        type End = fn(StopEverySet<'_>);
        let ends: [(End, bool); 3] = [
            (|watch| watch.disarm(), false),
            (|watch| drop(watch), true),
            (
                |watch| {
                    let panicked = std::panic::catch_unwind(AssertUnwindSafe(move || {
                        let _watch = watch;
                        std::panic::resume_unwind(Box::new("a configuration panicked"));
                    }));
                    assert!(panicked.is_err());
                },
                true,
            ),
        ];
        for (end, stopped) in ends {
            let (stop, board) = (AtomicBool::new(false), Board::new(1, 1));
            end(StopEverySet {
                flag: &stop,
                board: &board,
                armed: true,
            });
            assert_eq!(stop.load(Ordering::Relaxed), stopped);
            assert_eq!(board.take_slot().is_err(), stopped);
        }
    }

    /// An enumeration whose stop flag is set ends with an error instead of its product.
    #[test]
    fn a_stopped_enumeration_ends_at_its_next_item() {
        let index = every_set::fixture::index_of(&every_set::fixture::letters());
        let configs = configurations_of(&index, &["default"]);
        let run = |stopped: bool| {
            let access = MemoAccess {
                stop: Some(Arc::new(AtomicBool::new(stopped))),
                ..MemoAccess::default()
            };
            enumerate_config_tables(
                &index,
                &configs[0],
                DEFAULT_MODES,
                Report::timed(false),
                access,
            )
            .map(|_| ())
        };
        assert_eq!(run(false), Ok(()));
        let error = run(true).expect_err("the flag stops it");
        assert!(
            error.contains("another table of this build failed"),
            "{error}"
        );
    }

    /// A `default` whose enumeration fails while configurations enumerate from scratch beside it halts the board, so they stop instead of waiting at the rendezvous for it, and the run reports `default`'s error: over [`labels_collide_but_under_ss03`], where `ss03` alone closes, at the width that starts it beside `default`.
    #[test]
    fn a_default_that_fails_beside_configurations_from_scratch_is_what_the_run_reports() {
        let index = labels_collide_but_under_ss03();
        let root = scratch("fan-out-tables-default-fails-beside");
        run_configs_tables(
            &index,
            &configurations_of(&index, &["ss03"]),
            DEFAULT_MODES,
            &root.join("ss03-alone"),
            INPUTS,
            8,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect("ss03 closes on its own");
        let error = run_configs_tables(
            &index,
            &configurations(&index),
            DEFAULT_MODES,
            &root.join("beside"),
            INPUTS,
            8,
            Report::timed(false),
            beside_default(),
            &[],
            &[],
        )
        .expect_err("default's labels collide");
        assert!(
            error.starts_with(&format!("{}: window ", TOKENS[0])),
            "the error names the configuration that failed: {error}"
        );
        assert!(
            error.contains("reached from two left states sharing one label"),
            "and the collision it failed on: {error}"
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// If `default`'s second half fails while the wave runs, the run reports `default`'s error. When only `default` is blocked, the error names the file it failed on. When every configuration is blocked, the run reports `default`'s error instead of the delta's, whether or not the delta was claimed before the stop. `a_lead_runs_beside_the_worker_that_claims_while_it_does` checks that the lead overlaps the workers; this test checks only which error the run returns.
    #[test]
    fn a_default_that_fails_during_the_wave_is_what_the_run_reports() {
        let index = fixtures::mini();
        let configs = configurations(&index);
        let root = scratch("fan-out-tables-blocked");
        let alone = root.join("default-alone");
        block_settlement(&alone, TOKENS[0]);
        let error = run_configs_tables(
            &index,
            &configs,
            DEFAULT_MODES,
            &alone,
            INPUTS,
            2,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect_err("a directory in the settlement table's place is not writable");
        assert!(
            error.starts_with(&format!("{}: ", TOKENS[0])),
            "the error names the configuration that failed: {error}"
        );
        assert!(
            error.contains(&format!("settlement-{}.tsv", TOKENS[0])),
            "and the file it failed on: {error}"
        );
        let every = root.join("every-configuration");
        for token in TOKENS {
            block_settlement(&every, token);
        }
        let error = run_configs_tables(
            &index,
            &configs,
            DEFAULT_MODES,
            &every,
            INPUTS,
            2,
            Report::timed(false),
            MemoSharing::default(),
            &[],
            &[],
        )
        .expect_err("no configuration can write its settlement table");
        assert!(
            error.starts_with(&format!("{}: ", TOKENS[0])),
            "default's word wins over a delta that failed beside it: {error}"
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The wave's worklist over the permuting set: `ss03`, the delta that unlocks `qsMay`, comes first with position 2, and the delta that unlocks nothing follows with position 1. `default` is not in it, and each entry holds its unlocking runes.
    #[test]
    fn the_delta_worklist_is_claimed_heaviest_first() {
        let index = fixtures::mini();
        let configs = permuting(&index);
        let work = delta_worklist(&index, &configs, 0);
        let placed: Vec<(usize, &str)> = work
            .iter()
            .map(|(listed, work)| (*listed, work.config.token))
            .collect();
        assert_eq!(placed, [(2, "ss03"), (1, "ss09")]);
        let may = fixtures::sym(&index, "qsMay");
        assert_eq!(work[0].1.unlocking.len(), 1);
        assert!(work[0].1.unlocking.contains(&may));
        assert!(work[1].1.unlocking.is_empty());
    }

    /// `default` keeps its memo and publishes its verdicts, once for each distinct unlocking-rune set among the deltas that read its memo, in worklist order, only while some delta reads it. When none does, as when every delta enumerates from scratch beside it, it keeps no memo and publishes nothing. `ss08` and `ss09` unlock nothing, so beside `ss03` the three deltas make two sets.
    #[test]
    fn default_keeps_its_memo_and_publishes_its_verdicts_only_for_the_deltas_over_it() {
        let index = fixtures::mini();
        let configs = configurations_of(&index, &["default", "ss09", "ss03", "ss08"]);
        let work = delta_worklist(&index, &configs, 0);
        let may = fixtures::sym(&index, "qsMay");
        assert_eq!(
            verdict_groups(&work),
            [HashSet::from_iter([may]), HashSet::default()]
        );
        assert!(verdict_groups(&work[work.len()..]).is_empty());
        let sharing = MemoSharing::default();
        let read = default_access(&sharing, &work);
        assert!(read.keep_memo);
        assert_eq!(read.publish_verdicts, verdict_groups(&work));
        let unread = default_access(&sharing, &work[work.len()..]);
        assert!(!unread.keep_memo, "a memo no delta reads is released");
        assert!(unread.publish_verdicts.is_empty());
    }

    /// A build starts deltas from scratch beside `default` in whole tiers of equal unlocking-rune count. Over `default`, `ss03`, which unlocks `qsMay`, and two deltas that unlock nothing, the worklist is `ss03` then the two tied ones: up to one entry takes `ss03`, up to two still takes only `ss03` because the second would split the tie, and three or more take every delta.
    #[test]
    fn the_deltas_started_from_scratch_are_whole_tiers_of_the_worklist() {
        let index = fixtures::mini();
        let configs = configurations_of(&index, &["default", "ss03", "ss09", "ss08"]);
        let work = delta_worklist(&index, &configs, 0);
        let taken: Vec<usize> = (0..=5).map(|most| scratch_tiers(&work, most)).collect();
        assert_eq!(taken, [0, 1, 1, 3, 3, 3]);
    }

    /// A failing item's error is reported at the position the item carries, not the order it was claimed in. The test uses a barrier instead of relying on timing: over a worklist listed out of order, each item fails only after both items reach the barrier, so both are claimed before either failure stops claiming, whichever of the three workers claims them. The run reports the position-1 item's error although the position-3 item was claimed first.
    #[test]
    fn a_failing_item_is_reported_at_the_position_it_carries() {
        let work = [(3, "ss03"), (1, "ss09")];
        let met = std::sync::Barrier::new(2);
        let error = claim_positions(&work, 3, |token: &&str| {
            met.wait();
            Err::<(), _>(format!("{token}: blocked"))
        })
        .expect_err("both items fail");
        assert_eq!(error, "ss09: blocked");
    }

    /// A table write whose bytes come out the same leaves the file alone, so it keeps its inode and modification time. Other bytes of the same length, and a missing file, are written, and a link to the null device at the path, as `memory_series.route` puts at both table paths, is written through and stays a link.
    #[test]
    fn a_table_write_leaves_a_table_whose_bytes_come_out_the_same_in_place() {
        use std::os::unix::fs::MetadataExt;
        let outdir = scratch("write-text");
        std::fs::create_dir_all(&outdir).expect("the scratch directory is makeable");
        let identity = |path: &Path| {
            let metadata = std::fs::metadata(path).expect("the table is there");
            (metadata.ino(), metadata.mtime(), metadata.mtime_nsec())
        };
        let table = outdir.join("settlement-default.tsv");
        write_text(&table, "rule one\n").expect("a missing table is written");
        let written = identity(&table);
        std::thread::sleep(Duration::from_millis(10));
        write_text(&table, "rule one\n").expect("an unchanged table is left in place");
        assert_eq!(identity(&table), written);
        write_text(&table, "rule two\n").expect("a changed table is written");
        assert_eq!(
            std::fs::read_to_string(&table).expect("readable"),
            "rule two\n"
        );
        assert_ne!(identity(&table), written);
        let linked = outdir.join("joins-default.tsv");
        std::os::unix::fs::symlink("/dev/null", &linked).expect("a link can stand at a table path");
        write_text(&linked, "join\n").expect("a link to the null device is written through");
        assert!(
            std::fs::symlink_metadata(&linked)
                .expect("the link is there")
                .file_type()
                .is_symlink()
        );
        std::fs::remove_dir_all(&outdir).expect("the scratch directory is removable");
    }

    /// A changed table is a new file under the old name, so another name of the old one keeps its text; the staging file of a killed write, and even a link standing in its place, is replaced and not written through; and a table that cannot be staged stays as it was.
    #[test]
    fn a_table_write_replaces_the_table_whole() {
        let outdir = scratch("write-text-whole");
        std::fs::create_dir_all(&outdir).expect("the scratch directory is makeable");
        let read = |path: &Path| std::fs::read_to_string(path).expect("readable");
        let table = outdir.join("settlement-default.tsv");
        let staging = outdir.join("settlement-default.tsv.partial");
        let held = outdir.join("held");
        write_text(&table, "rule one\n").expect("a missing table is written");
        assert!(!staging.exists(), "the staging file took the table's name");
        std::fs::hard_link(&table, &held).expect("a table can have another name");
        std::fs::write(&staging, "rule t").expect("a killed write leaves a short file");
        write_text(&table, "rule two\n").expect("a changed table is written");
        assert_eq!(
            (read(&table), read(&held)),
            ("rule two\n".to_owned(), "rule one\n".to_owned())
        );
        assert!(!staging.exists());

        std::fs::write(&staging, "rule t").expect("a killed write leaves a short file");
        write_text(&table, "rule two\n").expect("an unchanged table is left in place");
        assert!(!staging.exists(), "an unchanged table takes it away too");

        std::os::unix::fs::symlink(&held, &staging).expect("a link can stand at the staging name");
        write_text(&table, "rule three\n").expect("a changed table is written");
        assert_eq!(
            (read(&table), read(&held)),
            ("rule three\n".to_owned(), "rule one\n".to_owned())
        );
        assert!(std::fs::symlink_metadata(&table).expect("there").is_file());

        std::fs::create_dir(&staging).expect("a directory can stand at the staging name");
        let error = write_text(&table, "rule four\n").expect_err("nothing can be staged");
        assert!(
            error.contains("settlement-default.tsv.partial: "),
            "{error}"
        );
        assert_eq!(read(&table), "rule three\n");
        std::fs::remove_dir(&staging).expect("the directory is empty");

        std::fs::write(&staging, "rule five\n").expect("the staging file is writable");
        let occupied = outdir.join("occupied");
        std::fs::create_dir(&occupied).expect("a directory can stand at a table's name");
        take_name(&staging, &occupied).expect_err("a file cannot replace a directory");
        assert!(!staging.exists(), "a failed rename leaves no staging file");
        std::fs::remove_dir_all(&outdir).expect("the scratch directory is removable");
    }

    /// The board's slots go to tickets in order and never more than its width at once: three threads asking with tickets 2, 1 and 0 on a one-slot board hold it in ticket order, each releasing before the next takes it.
    #[test]
    fn the_board_grants_its_slots_in_ticket_order_and_no_wider() {
        let board = Board::new(3, 1);
        let held = std::sync::Mutex::new(Vec::new());
        let inside = AtomicUsize::new(0);
        std::thread::scope(|scope| {
            for ticket in [2, 1, 0] {
                let (board, held, inside) = (&board, &held, &inside);
                scope.spawn(move || {
                    board
                        .take_turn(ticket)
                        .ok()
                        .expect("nothing halts the board");
                    assert_eq!(inside.fetch_add(1, Ordering::SeqCst), 0, "one slot");
                    held.lock().expect("unpoisoned").push(ticket);
                    std::thread::sleep(Duration::from_millis(5));
                    inside.fetch_sub(1, Ordering::SeqCst);
                    board.give_slot();
                });
            }
        });
        assert_eq!(*held.lock().expect("unpoisoned"), [0, 1, 2]);
    }

    /// A thread that ends without its tables, by an error or a panic, halts the board through its watch, so the threads waiting at the rendezvous or for a slot return instead of hanging, and the run reports the earliest-listed configuration's own failure, never the halt the others saw.
    #[test]
    fn a_failure_releases_every_waiting_thread_and_is_what_the_run_reports() {
        let board = Board::new(3, 1);
        let ended: Vec<(usize, Result<TableAnswer, Stop>)> = std::thread::scope(|scope| {
            let board = &board;
            let waiting = scope.spawn(move || {
                let mut watch = Watch { board, armed: true };
                let met = board.meet();
                watch.armed = met.is_ok();
                (
                    0,
                    met.map(|()| TableAnswer {
                        digest: String::new(),
                        windows_bytes: 0,
                        timed: Vec::new(),
                    }),
                )
            });
            let queued = scope.spawn(move || {
                let mut watch = Watch { board, armed: true };
                board.take_slot().ok().expect("the slot is free");
                let again = board.take_slot();
                watch.armed = again.is_ok();
                (
                    1,
                    again.map(|()| TableAnswer {
                        digest: String::new(),
                        windows_bytes: 0,
                        timed: Vec::new(),
                    }),
                )
            });
            let failing = scope.spawn(move || {
                let _watch = Watch { board, armed: true };
                std::thread::sleep(Duration::from_millis(5));
                (2, Err(Stop::Failed("ss05: blocked".to_owned())))
            });
            joined(vec![waiting, queued, failing])
        });
        assert!(matches!(ended[0].1, Err(Stop::Halted)));
        assert!(matches!(ended[1].1, Err(Stop::Halted)));
        assert_eq!(
            settle_ends(ended, 3).expect_err("one configuration failed"),
            "ss05: blocked"
        );
    }
}
