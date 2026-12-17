//! The `--lifeline=<path>` a writing subcommand takes ([`crate::review_corpus`], [`crate::snapshot`], [`crate::accept_sweep`], [`crate::accept_apply`]): the read end of a pipe whose write end the caller holds open for as long as it waits on this process, a descriptor it passed down and names as `/dev/fd/<n>`. [`watch`] reads it from a thread of its own; when every write end is closed, which the kernel does for a caller that ends by any signal, SIGKILL among them, the read sees the end of the file and the process stops at once with [`EXIT`], so nothing is finished for a caller that is gone. The caller writes nothing on the pipe; anything written to it is read and passed over. A process given a lifeline also takes SIGINT, SIGTERM and SIGHUP as its lifeline closing ([`crate::stop_signal`]): a terminal's Ctrl-C, which reaches the whole foreground group, a closed terminal window and a stop sent to the process stop it the same way, never by the signal's default disposition in the middle of a write.
//!
//! A writer whose output must land whole or not at all names its staging directory ([`stage`]) and holds the watcher off while it commits ([`hold`]), marking the commit done before it lets go ([`committed`]): the watcher waits for a commit under way to finish, then deletes the staging directory still named, if any, and the lock file beside it ([`lock_path`]), and its last line says whether the process stopped before the commit or after it, before the process exits. A writer with more to write once its commit is done says so before the commit ([`finish_after_commit`]): a stop that finds that commit done then ends nothing; the writer finishes and the process ends as the writer ends it, its answer written and its own exit status, and the watcher's line says why it waited.
//!
//! **The commit lock and its one rule.** The commit lock ([`hold`]) is the only lock here. The writer holds it across each commit (a rename, `current` and the prune in [`crate::snapshot`]; a rename in [`crate::accept_sweep`] and [`crate::review_corpus`]) and across a take's cleanup after it; the watcher holds it only to read which side of the commit the writer is on and, before the commit, to delete the staging directory. No thread that holds it waits for another thread: the watcher either ends the process holding it, before the commit or after one with nothing to finish, or lets go of it before it waits for the writer to finish. So the writer may take it again after a commit, as a take's cleanup does, and is held up at most while the watcher reads the flags.

use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};

/// How the process exits when its lifeline closes or a stop signal arrives.
pub const EXIT: i32 = 3;

/// What the line of a stop after a commit that the writer finishes ([`finish_after_commit`]) begins with, in place of `ams-sweep: `, since it is no error: `engine/review/snapshot_exec.py` (`FINISHING_PREFIX`) waits longer for a binary that says it.
pub const FINISHING: &str = "finishing: ";

/// How many times the watcher tries to delete the staging directory, 10 ms apart: a file the writer was creating as the directory was renamed can still land in it once, and the deletion that meets it fails and is tried again.
const DELETE_ATTEMPTS: usize = 100;

/// The staging directory the watcher deletes before it ends the process, behind the lock a commit holds.
static STAGED: Mutex<Option<PathBuf>> = Mutex::new(None);

/// Whether the writer's commit is done ([`committed`]), which the watcher reads holding the commit lock.
static COMMITTED: AtomicBool = AtomicBool::new(false);

/// Whether the writer finishes once its commit is done ([`finish_after_commit`]), which no stop undoes.
static FINISHES: AtomicBool = AtomicBool::new(false);

/// Says, before the commit, that the writer has work to finish once its commit is done, so a stop after the commit ends nothing and the process ends as the writer ends it: the accept's pointer and store after its take ([`crate::accept_apply`]). A stop before the commit still ends the process at once, with nothing committed.
pub fn finish_after_commit() {
    FINISHES.store(true, Ordering::SeqCst);
}

/// Marks the writer's commit done, under the commit lock `held` ([`hold`]), so a stop after it says the output landed.
pub fn committed(_held: &MutexGuard<'static, Option<PathBuf>>) {
    COMMITTED.store(true, Ordering::SeqCst);
}

/// The lock commit holds, so the watcher neither ends the process inside it nor deletes what it renames.
pub fn hold() -> MutexGuard<'static, Option<PathBuf>> {
    STAGED.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Names the staging directory the watcher deletes if the caller goes before the writer commits, or none.
pub fn stage(directory: Option<PathBuf>) {
    *hold() = directory;
}

/// The lock file beside a staging directory, `<directory>.lock`, which the writer that made the directory holds locked for its life ([`crate::snapshot`] says why).
pub fn lock_path(directory: &Path) -> PathBuf {
    let mut path = directory.as_os_str().to_owned();
    path.push(".lock");
    PathBuf::from(path)
}

/// Watches the lifeline at `path` and the stop signals, as the module docstring says: SIGINT, SIGTERM and SIGHUP are blocked first, in this thread, before any other starts, then the lifeline is opened and read from a thread of its own, and the signals waited for on another. Either ending stops the process ([`stop`]), whose last line on stderr names `subcommand`, what stopped it, and what it leaves: `before` when it stopped before the writer's commit, `after` when after it ([`committed`]), or, for a writer that finishes after its commit ([`finish_after_commit`]), what it finishes before it ends. An unopenable path is the caller's error.
pub fn watch(
    path: &str,
    subcommand: &'static str,
    before: &'static str,
    after: &'static str,
) -> Result<(), String> {
    let stops = crate::stop_signal::block()?;
    let mut lifeline =
        std::fs::File::open(path).map_err(|error| format!("--lifeline={path}: {error}"))?;
    std::thread::spawn(move || {
        let mut buffer = [0u8; 64];
        while matches!(lifeline.read(&mut buffer), Ok(read) if read > 0) {}
        stop(
            subcommand,
            "the lifeline closed, so the caller is gone",
            before,
            after,
        );
    });
    std::thread::spawn(move || {
        let signal = crate::stop_signal::wait(&stops);
        stop(subcommand, &format!("{signal} arrived"), before, after);
    });
    Ok(())
}

/// Stops the process: takes the commit lock ([`hold`]), which waits for a commit under way. After a commit, for a writer that finishes after it ([`finish_after_commit`]), it lets go of the lock, writes its line to stderr, which begins [`FINISHING`] in place of `ams-sweep: `, since it is no error, and names the subcommand and what stopped it and says the writer finishes first, and waits for the writer to end the process. Otherwise, holding the lock, so no commit begins: it renames the staged directory to its name and `.gone`, so the writer, which names each file it writes by its path under the staging directory's name, starts nothing more in it, deletes it, trying again while a file the writer had begun to create lands in it ([`DELETE_ATTEMPTS`]), deletes the lock file beside it, writes its line to stderr as far as it can, `before` or `after` as the commit stands, since stderr is most likely a pipe to a caller that is gone and a failed write must not keep the thread from ending the process, and exits with [`EXIT`].
fn stop(subcommand: &str, cause: &str, before: &str, after: &str) -> ! {
    let staged = hold();
    if COMMITTED.load(Ordering::SeqCst) && FINISHES.load(Ordering::SeqCst) {
        drop(staged);
        let _ = std::io::stderr()
            .write_all(format!("{FINISHING}{subcommand}: {cause}; {after}\n").as_bytes());
        loop {
            std::thread::park();
        }
    }
    let line = last_line(subcommand, cause, before, after);
    if let Some(directory) = staged.as_ref() {
        let mut doomed = directory.clone().into_os_string();
        doomed.push(".gone");
        let doomed = PathBuf::from(doomed);
        let deleted = if std::fs::rename(directory, &doomed).is_ok() {
            doomed
        } else {
            directory.clone()
        };
        for _ in 0..DELETE_ATTEMPTS {
            match std::fs::remove_dir_all(&deleted) {
                Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
                _ => break,
            }
        }
        let _ = std::fs::remove_file(lock_path(directory));
    }
    let _ = std::io::stderr().write_all(line.as_bytes());
    std::process::exit(EXIT);
}

/// The line [`stop`] writes last: the subcommand, what stopped it, and `before` or `after` as the writer's commit stands ([`committed`]).
fn last_line(subcommand: &str, cause: &str, before: &str, after: &str) -> String {
    let leaves = if COMMITTED.load(Ordering::SeqCst) {
        after
    } else {
        before
    };
    format!("ams-sweep: {subcommand}: {cause}; {leaves}\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The last line says the state the process stopped in: before the writer marks its commit done, what a stop before the commit leaves, and after it, what the commit wrote.
    #[test]
    fn the_last_line_names_the_state_the_commit_left() {
        let line = || last_line("snapshot-take", "SIGHUP arrived", "as it was", "installed");
        assert_eq!(
            line(),
            "ams-sweep: snapshot-take: SIGHUP arrived; as it was\n"
        );
        committed(&hold());
        assert_eq!(
            line(),
            "ams-sweep: snapshot-take: SIGHUP arrived; installed\n"
        );
        COMMITTED.store(false, Ordering::SeqCst);
    }
}
