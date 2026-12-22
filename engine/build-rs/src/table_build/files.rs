//! The files of a table build's directory: which names are a configuration's ([`config_table_files`], [`stale_table_files`]), that none of them is a file the run reads or two of them one file ([`own_files`]), and the table-reuse record over them ([`reusable_tables`], [`restamped_lines`], [`pending_record`], [`settle`]).

use std::collections::{BTreeMap, BTreeSet};
use std::fs::Metadata;
use std::os::fd::AsFd as _;
use std::os::unix::fs::MetadataExt as _;
use std::path::{Path, PathBuf};

use serde_json::Value;

use super::request::{Lines, Pending, REUSE_FORMAT, is_sha256, line_of, unique_json};
use super::watch::Failure;
use crate::pyjson::{self, Json};
use crate::tables;
use crate::windows_parts::{
    self, Error, FileId, HEAD_FILE_STAGING_SUFFIX, Head, INPUTS_STAMP, STAGING_SUFFIX,
    TABLE_DIGEST_STAMP,
};

/// `run_build.TABLE_REUSE_FILENAME`.
pub const REUSE_FILENAME: &str = "table-reuse.json";

pub fn settlement_path(directory: &Path, config: &str) -> PathBuf {
    directory.join(format!("settlement-{config}.tsv"))
}

pub fn joins_path(directory: &Path, config: &str) -> PathBuf {
    directory.join(format!("joins-{config}.tsv"))
}

fn digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit())
}

/// The configuration a table file's name names, `run_build._TABLE_FILE` over ASCII digits: a settlement or join table, a head file or its staging file, a windows head, or a part of its rows, each with or without the staging suffix. `None` for any other name.
pub fn table_file_config(name: &str) -> Option<&str> {
    let named = |config: &'_ str| !config.is_empty();
    for prefix in ["settlement-", "joins-"] {
        if let Some(config) = name
            .strip_prefix(prefix)
            .and_then(|rest| rest.strip_suffix(".tsv"))
        {
            return Some(config).filter(|config| named(config));
        }
    }
    let rest = name.strip_prefix("windows-")?;
    if let Some(config) = rest
        .strip_suffix(HEAD_FILE_STAGING_SUFFIX)
        .unwrap_or(rest)
        .strip_suffix(".head.json.gz")
    {
        return Some(config).filter(|config| named(config));
    }
    let (config, part) = rest.rsplit_once(".tsv.gz.")?;
    let part = part.strip_suffix(STAGING_SUFFIX).unwrap_or(part);
    let is_part = part == "head"
        || part.strip_suffix(".base").is_some_and(digits)
        || part
            .strip_suffix(".delta")
            .and_then(|stem| stem.split_once('.'))
            .is_some_and(|(generation, number)| digits(generation) && digits(number));
    Some(config).filter(|config| is_part && named(config))
}

/// The names in `directory` that are Unicode, sorted; every name this module looks for is ASCII.
fn names_in(directory: &Path) -> Result<Vec<String>, String> {
    let at = |error: std::io::Error| format!("{}: {error}", directory.display());
    let mut names = Vec::new();
    for entry in std::fs::read_dir(directory).map_err(at)? {
        names.extend(entry.map_err(at)?.file_name().into_string().ok());
    }
    names.sort();
    Ok(names)
}

/// `run_build.config_table_files` over the directory's `names`: the names one configuration's table files have, its settlement and join tables, its windows head and head file, the head file's staging name, every part a readable head lists, and every other file named for it, whether or not each is there.
fn config_table_files(
    directory: &Path,
    names: &[String],
    config: &str,
) -> Result<Vec<String>, String> {
    let output = windows_parts::windows_output(config);
    let head_file = format!("windows-{config}.head.json.gz");
    let mut files = vec![
        format!("settlement-{config}.tsv"),
        format!("joins-{config}.tsv"),
        windows_parts::head_name(&output),
        head_file.clone(),
        head_file + HEAD_FILE_STAGING_SUFFIX,
    ];
    match windows_parts::read_head(directory, &output) {
        Ok(Some(head)) => files.extend(head.parts().map(|part| part.name.clone())),
        Ok(None) | Err(Error::Head(_)) => {}
        Err(error) => return Err(error.to_string()),
    }
    let stray: Vec<String> = names
        .iter()
        .filter(|name| {
            name.starts_with(&format!("{output}."))
                && table_file_config(name) == Some(config)
                && !files.contains(name)
        })
        .cloned()
        .collect();
    files.extend(stray);
    Ok(files)
}

/// `run_build.stale_table_files`: the table files under `directory` named for a configuration `settlement` does not hold, which a build deletes. Only names the directory lists as they are spelled here are among them, and none whose configuration differs from one of `settlement`'s in case alone, which on a volume that folds case may be that configuration's own file; the Python's takes both.
pub fn stale_table_files(directory: &Path, settlement: &[String]) -> Result<Vec<PathBuf>, String> {
    let names = names_in(directory)?;
    let stale: BTreeSet<&str> = names
        .iter()
        .filter_map(|name| table_file_config(name))
        .filter(|config| {
            !settlement
                .iter()
                .any(|held| held.eq_ignore_ascii_case(config))
        })
        .collect();
    let mut files = Vec::new();
    for config in stale {
        for name in config_table_files(directory, &names, config)? {
            if names.contains(&name) {
                files.push(directory.join(name));
            }
        }
    }
    Ok(files)
}

/// Deletes each settlement and join table of `configs` that has another name as well, a hard-linked copy of the directory's or a snapshot's: the kernel writes these files in place, so it would write the other name's too, and with the name gone it makes a file of its own.
pub fn part_from_links(directory: &Path, configs: &[String]) -> Result<(), String> {
    for config in configs {
        for path in [
            settlement_path(directory, config),
            joins_path(directory, config),
        ] {
            if std::fs::symlink_metadata(&path).is_ok_and(|meta| meta.nlink() > 1) {
                remove(&path)?;
            }
        }
    }
    Ok(())
}

/// Deletes the head file of each of `configs`, which the build does just before its kernel starts. The kernel writes the settlement and join tables in place, so from then until a configuration's commit the tables on disk are no build's, and a head without the head file it records reads as missing tables. The head and its parts stay, for the build's own segment and for the next one's.
pub fn withdraw_head_files(directory: &Path, configs: &[String]) -> Result<(), String> {
    for config in configs {
        remove(&windows_parts::windows_head_file(directory, config))?;
    }
    Ok(())
}

/// `run_build._reuse_files`: every table file `configs` have on disk under `directory`.
fn reuse_files(directory: &Path, configs: &[String]) -> Result<Vec<String>, String> {
    let names = names_in(directory)?;
    let mut files = Vec::new();
    for config in configs {
        files.extend(
            config_table_files(directory, &names, config)?
                .into_iter()
                .filter(|name| directory.join(name).is_file()),
        );
    }
    Ok(files)
}

/// Deletes `path` when it is there.
pub fn remove(path: &Path) -> Result<(), String> {
    match std::fs::remove_file(path) {
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
            Err(format!("{}: {error}", path.display()))
        }
        _ => Ok(()),
    }
}

/// `run_build.retract_table_reuse`: deletes the table-reuse record, and the staging file a stopped settle left of one.
pub fn retract_reuse(directory: &Path) -> Result<(), String> {
    let record = directory.join(REUSE_FILENAME);
    remove(&record)?;
    remove(&windows_parts::staging_path(&record))
}

/// A file the run reads or holds open, by what names it, its path and what was found there.
pub struct Held<'a> {
    pub what: &'a str,
    pub path: &'a str,
    /// `None` for a file that is not there yet, the relink lock's before the first build.
    pub meta: Option<Metadata>,
    /// Whether the run writes it, so that it may be no other file here.
    written: bool,
}

impl<'a> Held<'a> {
    pub fn read(what: &'a str, path: &'a str, meta: Option<Metadata>) -> Self {
        Self {
            what,
            path,
            meta,
            written: false,
        }
    }

    pub fn written(what: &'a str, path: &'a str, meta: Option<Metadata>) -> Self {
        Self {
            written: true,
            ..Self::read(what, path, meta)
        }
    }
}

/// Why [`own_files`] refuses a run.
#[derive(Debug)]
pub enum Refused {
    /// A file the run reads or writes for itself, or one of its own streams, is another file of the run's.
    Run(String),
    /// What stands in the directory is not a table build's: a link, no regular file, or one file under two names.
    Tables(String),
}

impl Refused {
    pub fn message(self) -> String {
        match self {
            Self::Run(message) | Self::Tables(message) => message,
        }
    }
}

/// `path` with every link followed as far as it leads to something there, and the rest as it is spelled.
fn resolved(path: &Path) -> PathBuf {
    std::fs::canonicalize(path).unwrap_or_else(|_| match (path.parent(), path.file_name()) {
        (Some(parent), Some(name)) if parent.as_os_str().is_empty() => {
            resolved(Path::new(".")).join(name)
        }
        (Some(parent), Some(name)) => resolved(parent).join(name),
        _ => path.to_owned(),
    })
}

/// Holds the run to the rule that every file it writes is a file of its own, before it writes any: no name the run may write or delete under `directory` (a table file's, whatever its configuration, the record's, or a staging name of either) leads to a file in `held`, to the process's own stdout or stderr, or to the file another of them leads to, and none that stands there is a link or anything but a regular file. Nor is a file in `held` that the run writes, or a stream of its own that is a file, another file in `held`; the two streams may be one. A path in `held` that is a link to nothing is refused, since what the run makes may be what it leads to. A directory that is not there yet is known by where it will be. Names are compared in lower case, so two that one volume takes for one file are refused on every volume; what stands at a name is told by its device and inode, however the caller spelled the way to it. A staging name is left to its writer, which unlinks what is there and makes its own.
pub fn own_files(directory: &Path, held: &[Held<'_>]) -> Result<(), Refused> {
    let there = std::fs::canonicalize(directory).is_ok();
    let place = resolved(directory);
    // A directory that is not there has no spelling of its own yet to compare with.
    let in_place = |parent: &Path| {
        parent == place || (!there && parent.as_os_str().eq_ignore_ascii_case(&place))
    };
    let is_output = |name: &str| {
        let name = name.to_ascii_lowercase();
        table_file_config(&name).is_some()
            || name.strip_suffix(STAGING_SUFFIX).unwrap_or(&name) == REUSE_FILENAME
    };
    let mut known: BTreeMap<(u64, u64), String> = BTreeMap::new();
    for file in held {
        let path = Path::new(file.path);
        let parent = path
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        // Linux shows a pipe at `/dev/fd/<n>` as a link whose target is no path, and it opens all the same.
        if path.is_symlink() && !path.exists() {
            return Err(Refused::Run(format!(
                "{} names {}, a link to nothing",
                file.what, file.path
            )));
        }
        // As the path is spelled and with every link followed: either may be a name the run writes.
        let spelled = path.file_name().map(|name| resolved(parent).join(name));
        for reached in [spelled, std::fs::canonicalize(path).ok()]
            .into_iter()
            .flatten()
        {
            let name = reached.file_name().and_then(|name| name.to_str());
            if reached.parent().is_some_and(in_place) && name.is_some_and(is_output) {
                return Err(Refused::Run(format!(
                    "{} names {}, a name the table build writes in that directory",
                    file.what, file.path
                )));
            }
        }
        if let Some(meta) = file.meta.as_ref().filter(|meta| meta.is_file()) {
            let name = format!("{} ({})", file.what, file.path);
            if let Some(other) = known.insert((meta.dev(), meta.ino()), name.clone())
                && file.written
            {
                return Err(Refused::Run(format!("{name} and {other} are one file")));
            }
        }
    }
    let (stdout, stderr) = (std::io::stdout(), std::io::stderr());
    let mut streams = Vec::new();
    for (what, stream) in [("stdout", stdout.as_fd()), ("stderr", stderr.as_fd())] {
        let meta = stream
            .try_clone_to_owned()
            .and_then(|stream| std::fs::File::from(stream).metadata())
            .map_err(|error| Refused::Run(format!("{what}: {error}")))?;
        if !meta.is_file() {
            continue;
        }
        if let Some(other) = known.get(&(meta.dev(), meta.ino())) {
            return Err(Refused::Run(format!(
                "the run's own {what} and {other} are one file"
            )));
        }
        streams.push(((meta.dev(), meta.ino()), format!("the run's own {what}")));
    }
    known.extend(streams);
    if !there {
        return Ok(());
    }
    let mut tables = BTreeSet::new();
    // Told once no file of the run's own is found among them, since a settle answers over it.
    let mut refused = None;
    for name in names_in(directory).map_err(Refused::Tables)? {
        if !is_output(&name)
            || name.ends_with(STAGING_SUFFIX)
            || name.ends_with(HEAD_FILE_STAGING_SUFFIX)
        {
            continue;
        }
        let path = directory.join(&name);
        let meta = match std::fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
            Err(error) => {
                return Err(Refused::Tables(format!("{}: {error}", path.display())));
            }
        };
        if !meta.is_file() {
            refused.get_or_insert(format!(
                "{} is not a regular file, where the table build writes or deletes a file of its own",
                path.display()
            ));
            continue;
        }
        let file = (meta.dev(), meta.ino());
        let second_name = !tables.insert(file);
        if let Some(other) = known.insert(file, format!("the table file {name}")) {
            let message = format!("{} and {other} are one file", path.display());
            if !second_name {
                return Err(Refused::Run(message));
            }
            refused.get_or_insert(message);
        }
    }
    refused.map_or(Ok(()), |message| Err(Refused::Tables(message)))
}

/// What a re-stamp starts from.
#[derive(Debug)]
pub struct Reusable {
    /// Each configuration's table digest, in the order asked for.
    pub digests: Vec<String>,
    /// The SHA-256 of each table file, by name, each held to the file.
    pub files: BTreeMap<String, String>,
    /// Which file each of those names led to as it was hashed, for the re-stamp's routes ([`windows_parts::Route::restamped`]).
    pub found: BTreeMap<String, FileId>,
}

/// `run_build._reusable_tables`: each configuration's table digest from the table-reuse record under `directory` when its key is `lines`, the table files on disk are the ones it names, each still holds the SHA-256 it records, each windows head records the digest it holds, and each part's SHA-256 is the one its head records; otherwise the reason the kernel runs. The last is this driver's own: a head whose parts are not the ones it lists is one its next reader refuses, whatever the record says. A stop is looked for between two files.
pub fn reusable_tables(
    directory: &Path,
    lines: &Lines,
    configs: &[String],
    check: &dyn Fn() -> Result<(), Failure>,
) -> Result<Result<Reusable, String>, Failure> {
    let raw = match tables::read_regular(&directory.join(REUSE_FILENAME)) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(Err("no green build recorded the tables on disk".to_owned()));
        }
        Err(_) => return Ok(Err(format!("{REUSE_FILENAME} does not read"))),
    };
    let Ok(record) = unique_json(&raw) else {
        return Ok(Err(format!("{REUSE_FILENAME} does not read")));
    };
    if record.get("format").and_then(Value::as_str) != Some(REUSE_FORMAT) {
        return Ok(Err(format!(
            "{REUSE_FILENAME} is not an {REUSE_FORMAT} record"
        )));
    }
    let (Some(Value::Object(recorded)), Some(Value::Object(digests)), Some(Value::Object(files))) = (
        record.get("lines"),
        record.get("digests"),
        record.get("files"),
    ) else {
        return Ok(Err(format!(
            "{REUSE_FILENAME} does not hold a key, digests and files"
        )));
    };
    let names: BTreeSet<&str> = lines
        .iter()
        .map(|(name, _)| name.as_str())
        .chain(recorded.keys().map(String::as_str))
        .collect();
    let moved: Vec<&str> = names
        .into_iter()
        .filter(|name| {
            let held = lines.iter().find(|(line, _)| line == name);
            // The value whole: a line that is no string is another line, not a missing one.
            recorded.get(*name) != held.map(|(_, line)| Value::from(line.as_str())).as_ref()
        })
        .collect();
    if !moved.is_empty() {
        return Ok(Err(format!(
            "the key moved since the last green build: {}",
            moved.join(", ")
        )));
    }
    let held: Option<Vec<String>> = configs
        .iter()
        .map(|config| {
            digests
                .get(config)
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .collect();
    let Some(held) = held.filter(|held| {
        digests.len() == configs.len() && held.iter().all(|digest| is_sha256(digest))
    }) else {
        return Ok(Err(format!(
            "{REUSE_FILENAME} records the digests of other configurations"
        )));
    };
    let on_disk: BTreeSet<String> = reuse_files(directory, configs)?.into_iter().collect();
    if on_disk.len() != files.len() || !on_disk.iter().all(|name| files.contains_key(name)) {
        return Ok(Err(
            "the table files on disk are not the ones the last green build left".to_owned(),
        ));
    }
    let (mut hashed, mut identities) = (BTreeMap::new(), BTreeMap::new());
    for (name, digest) in files {
        check()?;
        match windows_parts::hashed_file(&directory.join(name)) {
            Ok((found, file)) if digest.as_str() == Some(found.as_str()) => {
                hashed.insert(name.clone(), found);
                identities.insert(name.clone(), file);
            }
            Ok(_) => {
                return Ok(Err(format!(
                    "{name} is not the file the last green build left"
                )));
            }
            Err(_) => return Ok(Err(format!("{name} does not read"))),
        }
    }
    for (config, digest) in configs.iter().zip(&held) {
        let Ok(head) = windows_parts::windows_head(directory, config) else {
            return Ok(Err(format!("{config}'s windows head does not read")));
        };
        if head.stamps.get(TABLE_DIGEST_STAMP).and_then(Value::as_str) != Some(digest) {
            return Ok(Err(format!(
                "{config}'s windows head records another table digest"
            )));
        }
        if let Some(part) = head
            .parts()
            .find(|part| files.get(&part.name).and_then(Value::as_str) != Some(&part.sha256))
        {
            return Ok(Err(format!(
                "{config}'s windows head records another {}",
                part.name
            )));
        }
    }
    Ok(Ok(Reusable {
        digests: held,
        files: hashed,
        found: identities,
    }))
}

/// `run_build._restamped_heads`: each configuration's windows head beside its head file's line re-stamped with `inputs`, all of them before a pass that reuses its tables writes anything.
pub fn restamped_lines(
    directory: &Path,
    configs: &[String],
    inputs: &str,
) -> Result<Vec<(Head, Vec<u8>)>, String> {
    configs
        .iter()
        .map(|config| {
            let (head, line) = windows_parts::read_head_line(directory, config)
                .map_err(|error| error.to_string())?;
            let Some(stamped) = head.stamps.get(INPUTS_STAMP).and_then(Value::as_str) else {
                return Err(format!("{config}'s windows head records no stamp"));
            };
            let line = windows_parts::restamped_head_line(&line, config, stamped, inputs)
                .map_err(|error| error.to_string())?;
            Ok((head, line))
        })
        .collect()
}

/// The record a build whose heads are `committed` hands over for its caller to settle once its run is green: the key, each configuration's digest, and the SHA-256 of every table file on disk. A part's is its head's, which this pass verified or wrote; every other file is hashed, and a settlement or join table must be the one the build `checked` before its first commit, by the SHA-256 of what was read there. A directory that holds any other table file of theirs is refused, and so is one whose files are not `reused`'s, the ones a pass that ran no kernel checked before it re-stamped them, but for the heads and the head files it wrote: a file changed since that check is not one the green run it was checked against vouches for.
pub fn pending_record(
    directory: &Path,
    lines: &Lines,
    committed: &[(String, String, Head)],
    checked: &[(String, String)],
    reused: Option<&BTreeMap<String, String>>,
) -> Result<Pending, String> {
    let configs: Vec<String> = committed
        .iter()
        .map(|(config, _, _)| config.clone())
        .collect();
    let mut files = Vec::new();
    for name in reuse_files(directory, &configs)? {
        let part = committed
            .iter()
            .flat_map(|(_, _, head)| head.parts())
            .find(|part| part.name == name);
        let digest = match part {
            Some(part) => part.sha256.clone(),
            None if name.contains(".tsv.gz.") && !name.ends_with(".head") => {
                return Err(format!(
                    "{name} is on disk and no head of this build lists it"
                ));
            }
            None => windows_parts::file_sha256(&directory.join(&name))
                .map_err(|error| error.to_string())?,
        };
        files.push((name, digest));
    }
    if let Some(reused) = reused {
        let kept = |name: &str| !name.ends_with(".head") && !name.ends_with(".head.json.gz");
        let found: BTreeMap<&str, &str> = files
            .iter()
            .map(|(name, digest)| (name.as_str(), digest.as_str()))
            .collect();
        let moved = reused
            .iter()
            .filter(|(name, _)| kept(name))
            .find(|(name, digest)| found.get(name.as_str()) != Some(&digest.as_str()))
            .map(|(name, _)| name.as_str())
            .or_else(|| {
                let mut names = found.keys().filter(|name| kept(name));
                names.find(|name| !reused.contains_key(**name)).copied()
            });
        if let Some(name) = moved {
            return Err(format!(
                "{name} is not the file this build checked before it reused the tables"
            ));
        }
    }
    if let Some((name, _)) = checked.iter().find(|file| !files.contains(file)) {
        return Err(format!(
            "{name} is not the file this build checked before it committed its heads"
        ));
    }
    Ok(Pending {
        lines: lines.clone(),
        digests: committed
            .iter()
            .map(|(config, digest, _)| (config.clone(), digest.clone()))
            .collect(),
        files,
    })
}

impl Pending {
    pub fn json(&self) -> Json {
        let object = |lines: &Lines| {
            Json::Object(
                lines
                    .iter()
                    .map(|(name, value)| (name.clone(), Json::str(value)))
                    .collect(),
            )
        };
        Json::Object(vec![
            ("format".to_owned(), Json::str(REUSE_FORMAT)),
            ("lines".to_owned(), object(&self.lines)),
            ("digests".to_owned(), object(&self.digests)),
            ("files".to_owned(), object(&self.files)),
        ])
    }

    /// The record's text: `json.dumps(record, indent=1)` and a newline, as `run_build.settle_table_reuse` writes it.
    pub fn text(&self) -> String {
        pyjson::indented(&self.json(), 1) + "\n"
    }
}

/// Why a settle writes no record over a directory that is not as the build left it.
pub fn not_the_builds(what: &str) -> String {
    format!(
        "the table files are not the ones the build left — table-reuse record not written: {what}"
    )
}

/// Why a settle writes no record, as `run_build.settle_table_reuse` words its warning past `run_build: green, but `; or that the record may be written.
pub fn settle(directory: &Path, pending: &Pending, current: &Lines) -> Result<(), String> {
    let line = |lines: &Lines, name: &str| line_of(lines, name).to_owned();
    if pending
        .lines
        .iter()
        .any(|(name, value)| name != "spec" && line(current, name) != *value)
    {
        return Err(
            "the table build's code moved while it ran — table-reuse record not written".to_owned(),
        );
    }
    let unread = |error: String| {
        format!("the table files did not read — table-reuse record not written: {error}")
    };
    let configs: Vec<String> = pending
        .digests
        .iter()
        .map(|(config, _)| config.clone())
        .collect();
    let changed = |what: String| not_the_builds(&what);
    let on_disk = reuse_files(directory, &configs).map_err(unread)?;
    let named: BTreeSet<&String> = pending.files.iter().map(|(name, _)| name).collect();
    if let Some(name) = on_disk.iter().find(|name| !named.contains(name)) {
        return Err(changed(format!("{name} is new")));
    }
    for (name, digest) in &pending.files {
        if !on_disk.contains(name) {
            return Err(changed(format!("{name} is gone")));
        }
        let found = windows_parts::file_sha256(&directory.join(name))
            .map_err(|error| unread(error.to_string()))?;
        if found != *digest {
            return Err(changed(format!("{name} holds other bytes")));
        }
    }
    for (config, digest) in &pending.digests {
        for needed in [
            settlement_path(directory, config),
            joins_path(directory, config),
        ] {
            if !needed.is_file() {
                return Err(changed(format!("{} is missing", needed.display())));
            }
        }
        let head = windows_parts::read_head_line(directory, config)
            .map(|(head, _)| head)
            .map_err(|error| unread(error.to_string()))?;
        if head.stamps.get(TABLE_DIGEST_STAMP).and_then(Value::as_str) != Some(digest) {
            return Err(changed(format!(
                "{config}'s windows head records another table digest"
            )));
        }
        if head.parts().any(|part| {
            !pending
                .files
                .contains(&(part.name.clone(), part.sha256.clone()))
        }) {
            return Err(changed(format!(
                "{config}'s windows head lists a part the build did not leave"
            )));
        }
    }
    Ok(())
}
