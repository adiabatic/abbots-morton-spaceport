//! The land, `ams-sweep land --autosave FILE --run-dir DIR --corpus DIR [--staged DIR --live DIR [--keep-discard]] [--now=STAMP]`, which moves a pass's corpus into place and carries the verdict store onto it: the artifact cycle's land step, which runs it in a session of its own and waits for it (`artifact_cycle._do_land`), with the arguments `engine/review/landing.py`'s `land_argv` writes. This module is its specification, step for step.
//!
//! **Beside a listening review server.** A corpus-changing pass builds its corpus beside the served one, at `engine/out/review.next`, or promotes a staged one, and the land moves it into place and carries the store onto it in one short section under the store's lock ([`crate::store_lock`]), which the review server takes for each save (`serve.receive_autosave_locked`). A save the server applies before the land takes the lock is in the store the land reads; one made while the land holds it gets a retryable 503 and waits in the tab's outbox; one made after it reaches the carried store, and a tab that saves on the old corpus's stamp has its save carried onto the store by unit id (rule 2 in `engine/review/verdict_store.py`'s docstring). A land killed between the swap and the store's write leaves the new corpus served beside a store on the old stamp, which the next save stamped for the served corpus carries onto it in the same way (rule 3 there), as the next pass's land does. Under the lock a tree is only ever renamed, never deleted.
//!
//! **The land.** The alphabet switch refuses it first, as `spec_load.small_alphabet_refusal("the land")` words it: while `AMS_RUNES` is set and `AMS_CYCLE_RUN` is not `fault-kit`, the land prints the refusal on stderr and exits 1. It reads the corpus's manifest (`manifest.json` under `--corpus`): its `generated_at`, the new stamp, and its `human_unit_ids`. It takes the store's lock ([`crate::store_lock`]), waiting without saying so, and then blocks SIGINT, SIGTERM and SIGHUP until the section ends ([`crate::stop_signal::hold_off`]). It reads the store whole ([`crate::verdict_store::read_store`]), which is small: it holds the verdicts made since the last accept, on the served corpus's human units. A store on another stamp than the new one is carried onto it by unit id ([`crate::verdict_store::carry`]): a verdict whose unit the new corpus still has, its content unchanged and so its id, stays, a skip is dropped and leaves a tombstone, its note, if it has one, going to the orphan document with `reason: skip`, a verdict off the new corpus's human units goes to the orphan document of the stamp it was made on (`var/verdict-orphans/<stamp>.json`), which no pass refuses over, and a tombstone stays on the new corpus's human units alone. When the carry sends records to the orphan document, that document is read whole, before anything moves; one the carry sends nothing to is neither read nor written. The corpus those verdicts were made on is deleted once the land is over, so each record it sends there says what its unit showed, read from the live tree's shards before the swap ([`crate::verdict_store::shown_units`]): the notation, row key, code points, configurations and summary of its fragment. The live tree can be of another stamp than the store, after a land killed between the swap and the store's write, and a unit id names the same unit in every corpus. A land with no swap has no such tree, and a live tree of another stamp may not hold the unit, and a record then names its unit alone; a tree that does not read leaves it so too, with a line on stderr, and stops nothing. With `--staged` and `--live`, the two trees are swapped ([`exchange_dirs`]) and the swapped-out tree renamed to a discard name beside the live one ([`move_to_discard`]); then the orphan document is written when the carry added to it, and the carried store over the live one. The lock is let go and the signals unblocked, and the swapped-out tree is deleted, or with `--keep-discard` left for the caller, which tells the open tabs to move before it deletes the tree, and named in the report. A store with no file, and one already on the new stamp, as on a promotion of a corpus built for it, are left as they are. `--now=STAMP` is the time every write stamps (`exported_at`, an orphan's `recorded_at`, a skip's tombstone with no `at`), for the tests; without it each is the time of the write, as `verdict_store.now_stamp` gives it.
//!
//! **What it writes and says.** The report, `land-report.json` under `--run-dir` (`landing.REPORT_NAME`, which the cycle reads), made first, is the report as `json.dumps(report, indent=1)` writes it and a newline, written through `land-report.json.tmp`: `{landed, reason, old_stamp, new_stamp, carried, records, orphaned, skips_dropped, discard, locked_s}`, where `records` counts the verdicts the store holds after the land, `orphaned` those it sent to the orphan document, a skip's note not counted, `skips_dropped` the skips it dropped, `discard` the swapped-out tree left for the caller, and `locked_s` the seconds the lock was held, rounded to three places. Then one line: `landed the corpus and carried the store onto <stamp>: N verdicts, N orphaned, N skips dropped`, or `landed <the corpus|nothing> on <stamp>; the store's N verdicts stay as they are`, and `[t] land-locked <s>s`; an aborted land says `land aborted: <reason>; nothing moved` and exits 1.
//!
//! **What aborts it** with nothing moved, a report naming the reason, and exit 1: a store holding a record `verdict_store.well_formed` refuses; a store this crate does not read ([`crate::verdict_store::Refusal::Unread`]), which the review server takes for no store or reads as a verdict store out of the writers' shape, the reason saying which and what mends it in the words the readiness check's store row uses ([`crate::verdict_store::Refused`]); an orphan document the carry adds records to that does not read whole ([`crate::verdict_store::read_orphans`]); and a manifest that does not read, whose `generated_at` is not a string, or whose `human_unit_ids` is not a list of strings. The cycle reports such a land as its land step's failure, with the reason, and the corpus it built stays beside the served one: the next pass promotes it when it still reproduces that pass's inputs (`artifact_cycle.promotable_corpus`), and otherwise builds a new one, and either lands once the store reads. `--staged` without `--live`, or the reverse, and `--keep-discard` without them are usage errors, exit 2. A failure to read, write or rename once the section has begun exits 1 with the error and writes no report: one between the swap and the store's write leaves the new corpus served beside a store on the old stamp, which the next save carries, as above.

use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

use crate::pyform::{self, Dups, Json};
use crate::store_lock;
use crate::verdict_store::{self, Carried, Orphan, ReadError, Refusal};

/// The report's file name under `--run-dir`, `landing.REPORT_NAME`.
pub const REPORT_NAME: &str = "land-report.json";

/// The alphabet switch, its run marker and the fault kit's run value, `spec_load.RUNES_ENV`, `CYCLE_RUN_ENV` and `FAULT_KIT_RUN`.
const RUNES_ENV: &str = "AMS_RUNES";
const CYCLE_RUN_ENV: &str = "AMS_CYCLE_RUN";
const FAULT_KIT_RUN: &str = "fault-kit";

/// The usage line of `land`.
pub const USAGE: &str = "ams-sweep land --autosave FILE --run-dir DIR --corpus DIR [--staged DIR --live DIR [--keep-discard]] [--now=STAMP]";

/// `spec_load.small_alphabet_refusal(what)`: why `what` refuses while the alphabet switch is set outside the fault kit, or `None`.
pub fn small_alphabet_refusal(what: &str) -> Option<String> {
    let runes = std::env::var_os(RUNES_ENV)?;
    if std::env::var_os(CYCLE_RUN_ENV).is_some_and(|run| run == FAULT_KIT_RUN) {
        return None;
    }
    Some(format!(
        "{what} refuses: {RUNES_ENV} is set ({}), which narrows the alphabet, and only the fault kit ({CYCLE_RUN_ENV}={FAULT_KIT_RUN}) builds a small alphabet, in a tree of its own; unset {RUNES_ENV} to run {what} on the whole alphabet",
        crate::pystr::repr(&runes.to_string_lossy())
    ))
}

/// A path as Python's `str(Path(text))` writes it: repeated slashes made one, `.` components dropped, no trailing slash, `.` for nothing, and a leading pair of slashes kept.
pub fn py_path(text: &str) -> PathBuf {
    let root = if text.starts_with("//") && !text.starts_with("///") {
        "//"
    } else if text.starts_with('/') {
        "/"
    } else {
        ""
    };
    let parts: Vec<&str> = text
        .split('/')
        .filter(|part| !part.is_empty() && *part != ".")
        .collect();
    let joined = format!("{root}{}", parts.join("/"));
    PathBuf::from(if joined.is_empty() {
        ".".to_owned()
    } else {
        joined
    })
}

/// What `land` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan {
    pub autosave: PathBuf,
    pub run_dir: PathBuf,
    pub corpus: PathBuf,
    pub swap: Option<(PathBuf, PathBuf)>,
    pub keep_discard: bool,
    pub now: Option<String>,
}

/// Reads `land`'s arguments, each option as `--name value` or `--name=value` and none twice, returning `None` on a usage error.
pub fn plan(rest: &[String]) -> Option<Plan> {
    let mut values: [Option<String>; 6] = Default::default();
    let names = [
        "--autosave",
        "--run-dir",
        "--corpus",
        "--staged",
        "--live",
        "--now",
    ];
    let mut keep_discard = false;
    let mut arguments = rest.iter();
    while let Some(argument) = arguments.next() {
        if argument == "--keep-discard" {
            if keep_discard {
                return None;
            }
            keep_discard = true;
            continue;
        }
        let (name, inline) = match argument.split_once('=') {
            Some((name, value)) => (name, Some(value.to_owned())),
            None => (argument.as_str(), None),
        };
        let at = names.iter().position(|known| *known == name)?;
        let value = match inline {
            Some(value) => value,
            None if name == "--now" => return None,
            None => arguments.next()?.clone(),
        };
        if value.is_empty() || values[at].replace(value).is_some() {
            return None;
        }
    }
    let [autosave, run_dir, corpus, staged, live, now] = values;
    let swap = match (staged, live) {
        (Some(staged), Some(live)) => Some((py_path(&staged), py_path(&live))),
        (None, None) if !keep_discard => None,
        _ => return None,
    };
    if now.as_ref().is_some_and(|now| !is_stamp(now)) {
        return None;
    }
    Some(Plan {
        autosave: py_path(&autosave?),
        run_dir: py_path(&run_dir?),
        corpus: py_path(&corpus?),
        swap,
        keep_discard,
        now,
    })
}

/// Whether `text` is a time as `verdict_store.now_stamp` writes one, `YYYY-MM-DDTHH:MM:SSZ`.
fn is_stamp(text: &str) -> bool {
    text.len() == 20
        && text.bytes().enumerate().all(|(at, byte)| match at {
            4 | 7 => byte == b'-',
            10 => byte == b'T',
            13 | 16 => byte == b':',
            19 => byte == b'Z',
            _ => byte.is_ascii_digit(),
        })
}

/// The time a write stamps: the plan's `--now`, or the time of the write.
fn now(fixed: Option<&str>) -> String {
    fixed.map_or_else(crate::snapshot::utc_now, str::to_owned)
}

/// What a land did, which its report holds.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct LandResult {
    pub landed: bool,
    pub reason: String,
    pub old_stamp: Option<String>,
    pub new_stamp: Option<String>,
    pub carried: bool,
    pub records: usize,
    pub orphaned: usize,
    pub skips_dropped: usize,
    pub discard: Option<String>,
    pub locked_s: f64,
}

impl LandResult {
    fn aborted(reason: String) -> Self {
        Self {
            reason,
            ..Self::default()
        }
    }

    /// The report's bytes, `json.dumps(result.as_dict(), indent=1)` and a newline.
    pub fn report(&self) -> String {
        let mut text = Json::Map(vec![
            ("landed".into(), Json::Bool(self.landed)),
            ("reason".into(), Json::str(&self.reason)),
            ("old_stamp".into(), Json::opt_str(self.old_stamp.as_deref())),
            ("new_stamp".into(), Json::opt_str(self.new_stamp.as_deref())),
            ("carried".into(), Json::Bool(self.carried)),
            ("records".into(), Json::int(self.records)),
            ("orphaned".into(), Json::int(self.orphaned)),
            ("skips_dropped".into(), Json::int(self.skips_dropped)),
            ("discard".into(), Json::opt_str(self.discard.as_deref())),
            (
                "locked_s".into(),
                Json::Float(pyform::round3(self.locked_s)),
            ),
        ])
        .dumps(true, Some(1));
        text.push('\n');
        text
    }
}

/// The corpus's stamp and human unit ids, read strictly as the module docstring says.
fn read_manifest(corpus: &Path) -> Result<(String, BTreeSet<String>), String> {
    let path = corpus.join("manifest.json");
    let raw = fs::read(&path).map_err(|error| format!("{}: {error}", path.display()))?;
    let manifest = pyform::parse(&raw, Dups::Refuse)
        .map_err(|error| format!("{} does not read: {error}", path.display()))?;
    let Some(stamp) = manifest.get("generated_at").and_then(Json::as_str) else {
        return Err(format!(
            "{} names no `generated_at` string, so no store can be stamped for it",
            path.display()
        ));
    };
    let ids = manifest
        .get("human_unit_ids")
        .and_then(Json::as_list)
        .and_then(|ids| ids.iter().map(Json::as_str).collect::<Option<Vec<&str>>>());
    let Some(ids) = ids else {
        return Err(format!(
            "{}'s `human_unit_ids` is not a list of strings, so the land cannot tell which verdicts stay",
            path.display()
        ));
    };
    Ok((
        stamp.to_owned(),
        ids.into_iter().map(str::to_owned).collect(),
    ))
}

/// Swaps the trees at `staged` and `live`: one swap call where the platform has one and the file system takes it ([`crate::rename_swap::swap`]), and otherwise three renames through `<live>.superseded`, a leftover there first renamed to a discard name; the cycle's `recover_superseded_corpus` finishes the renames of a land that dies between them.
pub fn exchange_dirs(staged: &Path, live: &Path) -> Result<(), String> {
    exchange_dirs_by(staged, live, crate::rename_swap::swap)
}

/// [`exchange_dirs`] with the swap call `swap`, which a test replaces with one that answers as a file system that refuses the call does.
fn exchange_dirs_by(
    staged: &Path,
    live: &Path,
    swap: impl FnOnce(&Path, &Path) -> std::io::Result<bool>,
) -> Result<(), String> {
    let shown = |error: std::io::Error| format!("{}: {error}", staged.display());
    match swap(staged, live) {
        Ok(true) => return Ok(()),
        Ok(false) => {}
        Err(error)
            if matches!(
                error.raw_os_error(),
                Some(libc::ENOTSUP | libc::EINVAL | libc::ENOSYS)
            ) => {}
        Err(error) => return Err(shown(error)),
    }
    let superseded = sibling(live, ".superseded");
    if superseded.exists() {
        move_to_discard(&superseded, live);
    }
    fs::rename(live, &superseded).map_err(|error| format!("{}: {error}", live.display()))?;
    if let Err(error) = fs::rename(staged, live) {
        let _ = fs::rename(&superseded, live);
        return Err(shown(error));
    }
    fs::rename(&superseded, staged).map_err(|error| format!("{}: {error}", superseded.display()))
}

/// `<path><suffix>` beside `path`, as Python's `path.with_name(f"{path.name}{suffix}")`.
fn sibling(path: &Path, suffix: &str) -> PathBuf {
    crate::atomic::staging_path(path, "", suffix)
}

/// Renames `tree` to the first free discard name beside `live`, `<live>.discard` and then `<live>.discard-<n>`, the names `landing.discard_paths` finds, and returns the path to delete: `tree` itself when it cannot be renamed there.
pub fn move_to_discard(tree: &Path, live: &Path) -> PathBuf {
    let mut discard = sibling(live, ".discard");
    let mut number = 0;
    while discard.exists() {
        number += 1;
        discard = sibling(live, &format!(".discard-{number}"));
    }
    match fs::rename(tree, &discard) {
        Ok(()) => discard,
        Err(_) => tree.to_path_buf(),
    }
}

/// Gives each of `orphans` what the corpus at `live` shows for its unit, when that corpus holds it.
fn say_what_they_showed(orphans: &mut [Orphan], live: &Path) {
    let units: BTreeSet<&str> = orphans.iter().map(|orphan| orphan.unit.as_str()).collect();
    match verdict_store::shown_units(live, &units) {
        Ok(mut shown) => {
            for orphan in orphans {
                orphan.shown = shown.remove(&orphan.unit);
            }
        }
        Err(error) => eprintln!(
            "ams-sweep: land: {error}; the verdicts this land sets aside name their units alone"
        ),
    }
}

/// How many of `orphans` are verdicts whose unit is gone.
fn orphaned(orphans: &[Orphan]) -> usize {
    let gone = orphans.iter().filter(|orphan| orphan.reason == "orphan");
    gone.count()
}

/// Lands the corpus the plan names, as the module docstring says. An `Err` is a failure once the section has begun, after which no report is written.
pub fn land(plan: &Plan) -> Result<LandResult, String> {
    let (new_stamp, human) = match read_manifest(&plan.corpus) {
        Ok(read) => read,
        Err(reason) => {
            return Ok(LandResult::aborted(format!(
                "{reason}, and the land refuses a corpus whose manifest it cannot read for its stamp and human units"
            )));
        }
    };
    let fixed = plan.now.as_deref();
    let lock = store_lock::lock_path_for(&plan.autosave);
    let held = store_lock::hold(&lock, &mut || {})?;
    let signals = crate::stop_signal::hold_off()?;
    let started = Instant::now();
    let name = format!("the store {}", plan.autosave.display());
    let found = match verdict_store::read_store(&plan.autosave, &name) {
        Ok(found) => found,
        Err(ReadError::Refused(refusal)) => {
            let found = fs::read(&plan.autosave).unwrap_or_default();
            let tail = verdict_store::Refused::of(&refusal, &found, &name).tail(&refusal);
            return Ok(LandResult::aborted(match refusal {
                Refusal::Malformed(message) => format!(
                    "{message}, and the land refuses a store holding such a record so that it never lands one; {tail}"
                ),
                Refusal::Unread(message) => format!(
                    "{message}, and the land refuses a store it does not read so that it never carries one onto a new corpus; {tail}"
                ),
            }));
        }
        Err(ReadError::Io(error)) => return Err(error),
    };
    let old_stamp = found.as_ref().map(|store| store.stamp.clone());
    let found_records = found.as_ref().map_or(0, |store| store.records.len());
    let mut moved: Option<(Carried, Option<verdict_store::OrphanDoc>)> = None;
    if let Some(store) = found.filter(|store| store.stamp != new_stamp) {
        let mut carried =
            verdict_store::carry(store.records, store.cleared, &human, &mut || now(fixed));
        let mut orphans = None;
        if !carried.orphans.is_empty() {
            match verdict_store::read_orphans(
                &verdict_store::orphans_dir_for(&plan.autosave),
                &store.stamp,
            ) {
                Ok(read) => orphans = Some(read),
                Err(reason) => {
                    return Ok(LandResult::aborted(format!(
                        "{reason}; the land refuses to add to it, so that it never drops a record kept there"
                    )));
                }
            }
            if let Some((_, live)) = &plan.swap {
                say_what_they_showed(&mut carried.orphans, live);
            }
        }
        moved = Some((carried, orphans));
    }
    let mut swapped_out: Option<PathBuf> = None;
    if let Some((staged, live)) = &plan.swap {
        exchange_dirs(staged, live)?;
        swapped_out = Some(move_to_discard(staged, live));
    }
    if let Some((carried, orphans)) = moved.as_mut() {
        if let Some(orphans) = orphans.as_mut()
            && let Some(bytes) = orphans.append(&carried.orphans, &now(fixed))
        {
            orphans.write(&bytes)?;
        }
        verdict_store::write_store(
            &plan.autosave,
            &new_stamp,
            &carried.records,
            &carried.cleared,
            &now(fixed),
        )?;
    }
    let locked_s = started.elapsed().as_secs_f64();
    drop(signals);
    drop(held);
    let mut discard = None;
    if let Some(tree) = swapped_out {
        if plan.keep_discard {
            discard = Some(tree.display().to_string());
        } else {
            let _ = fs::remove_dir_all(&tree);
        }
    }
    let records = moved
        .as_ref()
        .map_or(found_records, |(carried, _)| carried.records.len());
    Ok(LandResult {
        landed: true,
        reason: String::new(),
        old_stamp,
        new_stamp: Some(new_stamp),
        carried: moved.is_some(),
        records,
        orphaned: moved
            .as_ref()
            .map_or(0, |(carried, _)| orphaned(&carried.orphans)),
        skips_dropped: moved
            .as_ref()
            .map_or(0, |(carried, _)| carried.dropped.len()),
        discard,
        locked_s,
    })
}

/// Runs `land` from its arguments and returns the exit status.
pub fn main(rest: &[String]) -> ExitCode {
    if let Some(refusal) = small_alphabet_refusal("the land") {
        eprintln!("{refusal}");
        return ExitCode::from(1);
    }
    let Some(plan) = plan(rest) else {
        eprintln!("usage: {USAGE}");
        return ExitCode::from(2);
    };
    match land(&plan).and_then(|result| report(&plan, &result).map(|()| result)) {
        Ok(result) => {
            let lines = if !result.landed {
                println!("land aborted: {}; nothing moved", result.reason);
                return ExitCode::from(1);
            } else if result.carried {
                format!(
                    "landed {} and carried the store onto {}: {} verdicts, {} orphaned, {} skips dropped",
                    what(&plan),
                    result.new_stamp.as_deref().unwrap_or_default(),
                    result.records,
                    result.orphaned,
                    result.skips_dropped
                )
            } else {
                format!(
                    "landed {} on {}; the store's {} verdicts stay as they are",
                    what(&plan),
                    result.new_stamp.as_deref().unwrap_or_default(),
                    result.records
                )
            };
            println!("{lines}");
            println!("[t] land-locked {:.1}s", result.locked_s);
            ExitCode::SUCCESS
        }
        Err(error) => {
            eprintln!("ams-sweep: land: {error}");
            ExitCode::from(1)
        }
    }
}

fn what(plan: &Plan) -> &'static str {
    if plan.swap.is_some() {
        "the corpus"
    } else {
        "nothing"
    }
}

/// Writes the report under the plan's run directory, made first.
fn report(plan: &Plan, result: &LandResult) -> Result<(), String> {
    fs::create_dir_all(&plan.run_dir)
        .map_err(|error| format!("{}: {error}", plan.run_dir.display()))?;
    let path = plan.run_dir.join(REPORT_NAME);
    crate::atomic::write(
        &path,
        &crate::atomic::staging_path(&path, "", ".tmp"),
        result.report().as_bytes(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strings(arguments: &[&str]) -> Vec<String> {
        arguments
            .iter()
            .map(|argument| (*argument).to_owned())
            .collect()
    }

    /// The cycle's two argument lists read, in either option form, with paths written as Python writes them; a repeated option, a swap half given, a discard kept with no swap and a malformed time are usage errors.
    #[test]
    fn the_arguments_read_as_the_cycle_writes_them() {
        assert_eq!(
            plan(&strings(&[
                "--autosave",
                "/r//verdicts-autosave.json",
                "--run-dir=/r/var/cycle/x/",
                "--corpus",
                "./engine/out/review",
                "--staged",
                "/r/engine/out/review.next",
                "--live",
                "/r/engine/out/review",
                "--keep-discard"
            ])),
            Some(Plan {
                autosave: "/r/verdicts-autosave.json".into(),
                run_dir: "/r/var/cycle/x".into(),
                corpus: "engine/out/review".into(),
                swap: Some((
                    "/r/engine/out/review.next".into(),
                    "/r/engine/out/review".into()
                )),
                keep_discard: true,
                now: None,
            })
        );
        let base = ["--autosave", "a", "--run-dir", "r", "--corpus", "c"];
        assert!(plan(&strings(&base)).is_some_and(|plan| plan.swap.is_none()));
        for extra in [
            &["--staged", "s"][..],
            &["--live", "l"],
            &["--keep-discard"],
            &["--corpus", "d"],
            &["--now=2026-12-17"],
            &["--now", "2026-12-17T11:53:22Z"],
            &["x"],
            &["--autosav", "a"],
        ] {
            let mut arguments = strings(&base);
            arguments.extend(strings(extra));
            assert_eq!(plan(&arguments), None, "{extra:?}");
        }
        let mut timed = strings(&base);
        timed.push("--now=2026-12-17T11:53:22Z".into());
        assert_eq!(
            plan(&timed).and_then(|plan| plan.now).as_deref(),
            Some("2026-12-17T11:53:22Z")
        );
        assert_eq!(py_path("//a/./b//"), PathBuf::from("//a/b"));
        assert_eq!(py_path("./"), PathBuf::from("."));
    }

    /// Two corpus trees under a test's own directory, `review.next` holding `new` and `review` holding `old`.
    fn trees(name: &str) -> (PathBuf, PathBuf, PathBuf) {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/land")
            .join(name);
        let _ = fs::remove_dir_all(&root);
        let staged = root.join("review.next");
        let live = root.join("review");
        for (tree, marker) in [(&staged, "new"), (&live, "old")] {
            fs::create_dir_all(tree).unwrap();
            fs::write(tree.join("units-000.json"), marker).unwrap();
        }
        (root, staged, live)
    }

    fn marker(tree: &Path) -> String {
        fs::read_to_string(tree.join("units-000.json")).unwrap()
    }

    /// A file system that refuses the swap call (`ENOTSUP`, `EINVAL` or `ENOSYS`), or a platform with none, gets the three renames through `<live>.superseded`: the live path holds the staged tree, the staged path the old one, and no `.superseded` is left; a leftover `.superseded` beside the live tree is first renamed to a discard name, never deleted. Any other error of the call is the land's, with nothing moved.
    #[test]
    fn a_refused_swap_call_falls_back_to_the_three_renames() {
        for refusal in [libc::ENOTSUP, libc::EINVAL, libc::ENOSYS] {
            let (root, staged, live) = trees(&format!("refused-{refusal}"));
            exchange_dirs_by(&staged, &live, |_, _| {
                Err(std::io::Error::from_raw_os_error(refusal))
            })
            .unwrap();
            assert_eq!(
                (marker(&live), marker(&staged)),
                ("new".into(), "old".into())
            );
            assert!(!sibling(&live, ".superseded").exists());
            let _ = fs::remove_dir_all(&root);
        }
        let (root, staged, live) = trees("none");
        let leftover = sibling(&live, ".superseded");
        fs::create_dir_all(&leftover).unwrap();
        fs::write(leftover.join("units-000.json"), "leftover").unwrap();
        exchange_dirs_by(&staged, &live, |_, _| Ok(false)).unwrap();
        assert_eq!(
            (marker(&live), marker(&staged)),
            ("new".into(), "old".into())
        );
        assert!(!leftover.exists());
        assert_eq!(marker(&sibling(&live, ".discard")), "leftover");
        let _ = fs::remove_dir_all(&root);
        let (root, staged, live) = trees("denied");
        let denied = exchange_dirs_by(&staged, &live, |_, _| {
            Err(std::io::Error::from_raw_os_error(libc::EACCES))
        });
        assert!(denied.is_err());
        assert_eq!(
            (marker(&live), marker(&staged)),
            ("old".into(), "new".into())
        );
        let _ = fs::remove_dir_all(&root);
    }

    /// An aborted land's report and a landed one's, as `json.dumps(report, indent=1)` writes them.
    #[test]
    fn the_report_writes_as_python_writes_it() {
        assert_eq!(
            LandResult::aborted("the store é".into()).report(),
            "{\n \"landed\": false,\n \"reason\": \"the store \\u00e9\",\n \"old_stamp\": null,\n \"new_stamp\": null,\n \"carried\": false,\n \"records\": 0,\n \"orphaned\": 0,\n \"skips_dropped\": 0,\n \"discard\": null,\n \"locked_s\": 0.0\n}\n"
        );
        let landed = LandResult {
            landed: true,
            old_stamp: Some("A".into()),
            new_stamp: Some("B".into()),
            carried: true,
            records: 1,
            orphaned: 2,
            skips_dropped: 3,
            discard: Some("/r/engine/out/review.discard".into()),
            locked_s: 0.012_345,
            ..LandResult::default()
        };
        assert!(landed.report().ends_with(
            "\"discard\": \"/r/engine/out/review.discard\",\n \"locked_s\": 0.012\n}\n"
        ));
    }
}
