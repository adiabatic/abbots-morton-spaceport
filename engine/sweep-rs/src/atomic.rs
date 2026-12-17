//! The crate's one way to replace a file whole: [`replace`] fills a staging file beside it, flushes it, with `durable` also forces it to disk (`fsync`, which Rust's `sync_all` makes a full flush on macOS), and renames it over the file, so a reader, a failure or a kill meets the old content or all of the new, never part of it. A step that fails removes the staging file and leaves the old file as it was, for every writer here, `current` and the accept sweep's record among them, where the writers they replaced left a failed staging file behind; and its message names both the staging file and the file it replaces ([`replace_bytes`] for a writer whose fill is bytes; a writer with a fill of its own words its fill's failures itself). The rename itself is the caller's to make when it must happen under a lock ([`replace_committed`]), as the accept sweep's record and the corpus's manifest are renamed under the lifeline's commit lock ([`crate::lifeline::hold`]). Its writers: the verdict store, its orphan documents, the land's report, the tracked pointer and the store the accept keeps, all durable ([`crate::verdict_store`], [`crate::land`], [`crate::accept_apply`]); the snapshot home's `current` ([`crate::snapshot`]); the accept sweep's record ([`crate::accept_sweep`]); and the corpus's shards, fonts and manifest ([`crate::review_corpus`]), which make no `fsync`, as Python's writers of them make none.

use std::io::Write as _;
use std::path::{Path, PathBuf};

/// `<prefix><name><suffix>` beside `path`, the staging file a writer names for it: `<name>.tmp`, as the review server's store writer names its (`verdict_store.write_store`), `.<name>.partial`, as `snapshot.write_pointer` names its, or `<name>.partial`.
pub fn staging_path(path: &Path, prefix: &str, suffix: &str) -> PathBuf {
    let name = path
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    path.with_file_name(format!("{prefix}{name}{suffix}"))
}

/// Replaces `path` whole through `staging` with what `fill` writes, its directory made first, as the module docstring says, and returns the bytes written.
pub fn replace(
    path: &Path,
    staging: &Path,
    durable: bool,
    fill: impl FnOnce(&mut std::fs::File) -> Result<(), String>,
) -> Result<u64, String> {
    replace_committed(path, staging, durable, fill, |staging, path| {
        std::fs::rename(staging, path)
    })
}

/// [`replace`] with the rename made by `commit`, which the caller makes under its lock.
pub fn replace_committed(
    path: &Path,
    staging: &Path,
    durable: bool,
    fill: impl FnOnce(&mut std::fs::File) -> Result<(), String>,
    commit: impl FnOnce(&Path, &Path) -> std::io::Result<()>,
) -> Result<u64, String> {
    if let Some(parent) = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
    {
        std::fs::create_dir_all(parent)
            .map_err(|error| format!("{}: {error}", parent.display()))?;
    }
    let outcome = (|| {
        let shown = |error: std::io::Error| {
            format!(
                "{}, staged for {}: {error}",
                staging.display(),
                path.display()
            )
        };
        let mut file = std::fs::File::create(staging).map_err(shown)?;
        fill(&mut file)?;
        file.flush().map_err(shown)?;
        if durable {
            file.sync_all().map_err(shown)?;
        }
        drop(file);
        let written = std::fs::metadata(staging).map_err(shown)?.len();
        commit(staging, path).map_err(|error| {
            format!(
                "renaming {} to {}: {error}",
                staging.display(),
                path.display()
            )
        })?;
        Ok(written)
    })();
    if outcome.is_err() {
        let _ = std::fs::remove_file(staging);
    }
    outcome
}

/// [`replace`] with `bytes`, a failure to write them naming the staging file and the file it replaces.
pub fn replace_bytes(
    path: &Path,
    staging: &Path,
    durable: bool,
    bytes: &[u8],
) -> Result<(), String> {
    replace_bytes_committed(path, staging, durable, bytes, |staging, path| {
        std::fs::rename(staging, path)
    })
}

/// [`replace_bytes`] with the rename made by `commit`, as [`replace_committed`] makes it.
pub fn replace_bytes_committed(
    path: &Path,
    staging: &Path,
    durable: bool,
    bytes: &[u8],
    commit: impl FnOnce(&Path, &Path) -> std::io::Result<()>,
) -> Result<(), String> {
    replace_committed(
        path,
        staging,
        durable,
        |file| {
            file.write_all(bytes).map_err(|error| {
                format!(
                    "{}, staged for {}: {error}",
                    staging.display(),
                    path.display()
                )
            })
        },
        commit,
    )
    .map(|_| ())
}

/// [`replace_bytes`], durable.
pub fn write(path: &Path, staging: &Path, bytes: &[u8]) -> Result<(), String> {
    replace_bytes(path, staging, true, bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A replace that fails leaves the old file and no staging file, a rename that fails naming both the staging file and the file it would replace; one that succeeds leaves the new bytes and no staging file.
    #[test]
    fn a_replace_lands_whole_or_not_at_all() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-scratch/atomic");
        let _ = std::fs::remove_dir_all(&directory);
        let path = directory.join("nested/file.json");
        let staging = staging_path(&path, "", ".tmp");
        assert_eq!(staging, directory.join("nested/file.json.tmp"));
        write(&path, &staging, b"old").expect("written");
        let failed = replace(&path, &staging, true, |file| {
            file.write_all(b"half").map_err(|error| error.to_string())?;
            Err("the fill failed".to_owned())
        });
        assert_eq!(failed, Err("the fill failed".to_owned()));
        assert_eq!(std::fs::read(&path).unwrap(), b"old");
        assert!(!staging.exists());
        write(&path, &staging, b"new").expect("written");
        assert_eq!(std::fs::read(&path).unwrap(), b"new");
        assert!(!staging.exists());
        assert_eq!(
            staging_path(&path, ".", ".partial"),
            directory.join("nested/.file.json.partial")
        );
        let taken = directory.join("taken");
        std::fs::create_dir_all(taken.join("inside")).unwrap();
        let staged = staging_path(&taken, "", ".tmp");
        let refused = write(&taken, &staged, b"x").unwrap_err();
        assert!(
            refused.starts_with(&format!(
                "renaming {} to {}: ",
                staged.display(),
                taken.display()
            )),
            "{refused}"
        );
        assert!(!staged.exists());
        let blocked = staging_path(&path, "", ".blocked");
        std::fs::create_dir_all(&blocked).unwrap();
        let refused = write(&path, &blocked, b"newer").unwrap_err();
        assert!(
            refused.starts_with(&format!(
                "{}, staged for {}: ",
                blocked.display(),
                path.display()
            )),
            "{refused}"
        );
        assert_eq!(std::fs::read(&path).unwrap(), b"new");
    }
}
