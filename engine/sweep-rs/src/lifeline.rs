//! The `--lifeline=<path>` a writing subcommand takes ([`crate::review_corpus`], [`crate::snapshot`], [`crate::accept_sweep`]): the read end of a pipe whose write end the caller holds open for as long as it waits on this process, a descriptor it passed down and names as `/dev/fd/<n>`. [`watch`] reads it from a thread of its own; when every write end is closed, which the kernel does for a caller that ends by any signal, SIGKILL among them, the read sees the end of the file and the process exits at once with [`EXIT`], so nothing is finished for a caller that is gone. The caller writes nothing on the pipe; anything written to it is read and passed over.
//!
//! A writer whose output must land whole or not at all names its staging directory ([`stage`]) and holds the watcher off while it commits ([`hold`]): the watcher waits for a commit under way to finish, then deletes the staging directory still named, if any, before the process exits.

use std::io::{Read as _, Write as _};
use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};

/// How the process exits when its lifeline closes.
pub const EXIT: i32 = 3;

/// How many times the watcher tries to delete the staging directory, 10 ms apart: a file the writer was creating as the directory was renamed can still land in it once, and the deletion that meets it fails and is tried again.
const DELETE_ATTEMPTS: usize = 100;

/// The staging directory the watcher deletes before it ends the process, behind the lock a commit holds.
static STAGED: Mutex<Option<PathBuf>> = Mutex::new(None);

/// The lock a commit holds, so the watcher neither ends the process inside it nor deletes what it renames.
pub fn hold() -> MutexGuard<'static, Option<PathBuf>> {
    STAGED.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Names the staging directory the watcher deletes if the caller goes before the writer commits, or none.
pub fn stage(directory: Option<PathBuf>) {
    *hold() = directory;
}

/// Opens the lifeline at `path` and watches it from a thread of its own, as the module docstring says. When it closes, the thread takes the commit lock ([`hold`]), renames the staged directory to its name and `.gone`, so the writer, which names each file it writes by its path under the staging directory's name, starts nothing more in it, deletes it, trying again while a file the writer had begun to create lands in it ([`DELETE_ATTEMPTS`]), writes `line` to stderr as far as it can, since stderr is most likely a pipe to the caller that is gone and a failed write must not keep the thread from ending the process, and exits with [`EXIT`]. An unopenable path is the caller's error.
pub fn watch(path: &str, line: &'static str) -> Result<(), String> {
    let mut lifeline =
        std::fs::File::open(path).map_err(|error| format!("--lifeline={path}: {error}"))?;
    std::thread::spawn(move || {
        let mut buffer = [0u8; 64];
        while matches!(lifeline.read(&mut buffer), Ok(read) if read > 0) {}
        let staged = hold();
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
        }
        let _ = std::io::stderr().write_all(line.as_bytes());
        std::process::exit(EXIT);
    });
    Ok(())
}
