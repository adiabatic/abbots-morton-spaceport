//! The `--lifeline=<path>` a writing subcommand takes ([`crate::review_corpus`], [`crate::snapshot`], [`crate::accept_sweep`]): the read end of a pipe whose write end the caller holds open for as long as it waits on this process, a descriptor it passed down and names as `/dev/fd/<n>`. [`watch`] reads it from a thread of its own; when every write end is closed, which the kernel does for a caller that ends by any signal, SIGKILL among them, the read sees the end of the file and the process stops at once with [`EXIT`], so nothing is finished for a caller that is gone. The caller writes nothing on the pipe; anything written to it is read and passed over. A process given a lifeline also takes SIGINT, SIGTERM and SIGHUP as its lifeline closing ([`crate::stop_signal`]): a terminal's Ctrl-C, which reaches the whole foreground group, a closed terminal window and a stop sent to the process stop it the same way, never by the signal's default disposition in the middle of a write.
//!
//! A writer whose output must land whole or not at all names its staging directory ([`stage`]) and holds the watcher off while it commits ([`hold`]), marking the commit done before it lets go ([`committed`]): the watcher waits for a commit under way to finish, then deletes the staging directory still named, if any, and the lock file beside it ([`lock_path`]), and its last line says whether the process stopped before the commit or after it, before the process exits.

use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard, PoisonError};

/// How the process exits when its lifeline closes or a stop signal arrives.
pub const EXIT: i32 = 3;

/// How many times the watcher tries to delete the staging directory, 10 ms apart: a file the writer was creating as the directory was renamed can still land in it once, and the deletion that meets it fails and is tried again.
const DELETE_ATTEMPTS: usize = 100;

/// The staging directory the watcher deletes before it ends the process, behind the lock a commit holds.
static STAGED: Mutex<Option<PathBuf>> = Mutex::new(None);

/// Whether the writer's commit is done ([`committed`]), which the watcher reads holding the commit lock.
static COMMITTED: AtomicBool = AtomicBool::new(false);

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

/// Watches the lifeline at `path` and the stop signals, as the module docstring says: SIGINT, SIGTERM and SIGHUP are blocked first, in this thread, before any other starts, then the lifeline is opened and read from a thread of its own, and the signals waited for on another. Either ending stops the process ([`stop`]), whose last line on stderr names `subcommand`, what stopped it, and what it leaves: `before` when it stopped before the writer's commit, `after` when after it ([`committed`]). An unopenable path is the caller's error.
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

/// Stops the process: takes the commit lock ([`hold`]), renames the staged directory to its name and `.gone`, so the writer, which names each file it writes by its path under the staging directory's name, starts nothing more in it, deletes it, trying again while a file the writer had begun to create lands in it ([`DELETE_ATTEMPTS`]), deletes the lock file beside it, writes its line to stderr as far as it can, `before` or `after` as the commit stands, since stderr is most likely a pipe to a caller that is gone and a failed write must not keep the thread from ending the process, and exits with [`EXIT`].
fn stop(subcommand: &str, cause: &str, before: &str, after: &str) -> ! {
    let staged = hold();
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
