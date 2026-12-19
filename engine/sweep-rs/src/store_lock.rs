//! The locks the review control plane takes, as `engine/review/store_lock.py` takes them, on the same files, so a Python writer and this crate's exclude each other while both run: the verdict store's lock, an exclusive `flock` on `<store>.lock` beside the store ([`lock_path_for`]), which every writer of the store holds (the review server around each save, without waiting; the land and the accept, waiting), and the artifact cycle's pass lock, `var/cycle/pass.lock` under the checkout, whose holder writes its pid into it, which the readiness check asks after ([`holder`]). [`hold`] takes a lock as `store_lock.hold_flock` does with no time limit, the way the land and the accept take it: it makes the file and its directory when they are missing, opens it for reading and writing, and takes the lock at once, or says it waits and waits for it. The lock belongs to the open file, so it goes when the [`Held`] it returns is dropped, or when the process ends by any means, `kill -9` included. [`holder`] says who holds a lock without taking it, as `store_lock.holder` does: it takes a shared lock without waiting and drops it at once, and while another holds the lock answers the first 32 bytes of the file, trimmed, or `unknown`.
//!
//! `flock` is a call into the C library, which is `unsafe`; this module, [`crate::stop_signal`], [`crate::peak`], [`crate::rename_swap`], [`crate::sweep_proc`] and [`crate::hb`] are the only ones that allow it, behind functions that are safe to call.

#![allow(unsafe_code)]

use std::fs::{self, File, OpenOptions};
use std::os::fd::AsRawFd as _;
use std::os::unix::fs::{FileExt as _, OpenOptionsExt as _};
use std::path::{Path, PathBuf};

/// The verdict store's lock file, `<store>.lock` beside it, `store_lock.lock_path_for`.
pub fn lock_path_for(store: &Path) -> PathBuf {
    crate::atomic::staging_path(store, "", ".lock")
}

/// The line a writer says when it must wait for the verdict store's lock, `store_lock.announce_wait`'s.
pub fn announce_wait(lock_path: &Path) -> String {
    format!(
        "waiting for the verdict store's lock ({}); another writer holds it",
        lock_path.display()
    )
}

/// A lock this process holds, released when it is dropped.
#[derive(Debug)]
pub struct Held {
    _file: File,
}

/// One `flock` call on `file`, retried while a signal interrupts it; `Ok(false)` when a call that does not wait finds the lock held.
fn flock(file: &File, operation: libc::c_int) -> Result<bool, String> {
    loop {
        // SAFETY: `flock` reads only the descriptor it is given, which `file` keeps open for the call.
        let status = unsafe { libc::flock(file.as_raw_fd(), operation) };
        if status == 0 {
            return Ok(true);
        }
        let error = std::io::Error::last_os_error();
        match error.raw_os_error() {
            Some(libc::EINTR) => {}
            Some(libc::EWOULDBLOCK) if operation & libc::LOCK_NB != 0 => return Ok(false),
            _ => return Err(error.to_string()),
        }
    }
}

/// Takes the exclusive lock on `path`, as the module docstring says, waiting for it without end; when another holds it, `on_wait` is called once before the wait.
pub fn hold(path: &Path, on_wait: &mut dyn FnMut()) -> Result<Held, String> {
    if let Some(parent) = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
    {
        fs::create_dir_all(parent).map_err(|error| format!("{}: {error}", parent.display()))?;
    }
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o644)
        .open(path)
        .map_err(|error| format!("{}: {error}", path.display()))?;
    let io = |error: String| format!("{}: {error}", path.display());
    if !flock(&file, libc::LOCK_EX | libc::LOCK_NB).map_err(io)? {
        on_wait();
        flock(&file, libc::LOCK_EX).map_err(io)?;
    }
    Ok(Held { _file: file })
}

/// Who holds the lock on `path`, as the module docstring says: `None` while it is free or the file is missing.
pub fn holder(path: &Path) -> Option<String> {
    let file = File::open(path).ok()?;
    match flock(&file, libc::LOCK_SH | libc::LOCK_NB) {
        Ok(false) => {
            let mut buffer = [0u8; 32];
            let read = file.read_at(&mut buffer, 0).unwrap_or(0);
            let text = String::from_utf8_lossy(&buffer[..read]).trim().to_owned();
            Some(if text.is_empty() {
                "unknown".to_owned()
            } else {
                text
            })
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/store-lock")
            .join(name);
        let _ = fs::remove_dir_all(&directory);
        fs::create_dir_all(&directory).expect("a scratch directory");
        directory
    }

    /// Two holders in one process exclude each other, since the lock belongs to the open file: a second take says it waits, once, and gets the lock once the first is dropped; `holder` names what the holder wrote into the file, `unknown` for nothing, and nothing once the lock is free.
    #[test]
    fn a_lock_excludes_a_second_holder_until_it_is_dropped() {
        let directory = scratch("exclude");
        let store = directory.join("nested/verdicts-autosave.json");
        let lock = lock_path_for(&store);
        assert_eq!(lock, directory.join("nested/verdicts-autosave.json.lock"));
        let first = hold(&lock, &mut || panic!("the lock is free")).expect("free");
        assert_eq!(holder(&lock), Some("unknown".to_owned()));
        fs::write(&lock, "4242\n").expect("the pid is written");
        assert_eq!(holder(&lock), Some("4242".to_owned()));
        let (said, waited) = std::sync::mpsc::channel();
        let (took, taken) = std::sync::mpsc::channel();
        let second = {
            let lock = lock.clone();
            std::thread::spawn(move || {
                let held = hold(&lock, &mut || said.send(()).expect("sent")).expect("taken");
                took.send(()).expect("sent");
                drop(held);
            })
        };
        waited
            .recv_timeout(Duration::from_secs(5))
            .expect("the second holder says it waits");
        assert!(
            taken.recv_timeout(Duration::from_millis(300)).is_err(),
            "the second holder ran past the first"
        );
        drop(first);
        taken
            .recv_timeout(Duration::from_secs(5))
            .expect("the second holder takes the lock");
        second.join().expect("the second holder ends");
        assert_eq!(holder(&lock), None);
        assert_eq!(holder(&directory.join("missing.lock")), None);
        assert_eq!(
            announce_wait(&lock),
            format!(
                "waiting for the verdict store's lock ({}); another writer holds it",
                lock.display()
            )
        );
    }
}
