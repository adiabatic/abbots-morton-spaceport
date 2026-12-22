//! The writer of a settlement configuration's windows rows and head file, as `engine/pipeline/row_delta.py` and the head-file half of `engine/pipeline/table.py` write them and `run_build.build_tables` drives them: the library of this crate's table build driver ([`crate::table_build`]).
//!
//! **What is on disk.** `row_delta`'s module docstring states the segment format and `table`'s the head file; in brief, for the output `windows-<config>.tsv.gz` ([`windows_output`]) a directory holds the head `<output>.head`, one JSON document ([`Head::document`]) that names every part with its size and SHA-256 on disk, its rows and their unpacked bytes; the base `<output>.<gen>.base`, a whole payload gzipped; segments `<output>.<gen>.<n>.delta`, each a header line ([`segment_header`]) and the rows that differ, gzipped; and the head file `windows-<config>.head.json.gz`, the payload's head line gzipped, whose name, size and SHA-256 the head's `head_file` stamp records beside the build's `inputs` stamp and the table's `table_digest`.
//!
//! **Held to the Python writer.** Every head document is the text `json.dumps(…, indent=1)` writes and a newline, every part and head file unpacks to the bytes the Python writer's unpack to, and its gzip header is `GzipFile`'s ([`gz`]). The packed bytes are `miniz_oxide`'s and not zlib's, so what differs is each part's and head file's packed bytes, and with them the `size` and `sha256` the head records for each. `engine/build-rs/tests/fixtures/make_windows_parts_fixtures.py` runs scripted passes through the Python writer, and the tests here run the same passes and compare.
//!
//! **A pass over one configuration** runs in this order, and [`Step`] names the points between two changes to the directory:
//!
//! 1. [`route_of`] deletes the staging files a killed writer left ([`remove_staging`]), reads the head ([`read_head`]), deletes the parts it does not list ([`remove_unlisted`]), and opens every part it lists, checking each one's size, SHA-256 and header lines ([`open_parts`], [`parts_read`]). The route is a segment over a head whose parts all read, and otherwise a base: `first` with no head, `unusable` with a head or a part that does not read.
//! 2. [`claim_folds`] turns the routes whose fold is due ([`fold_due`]) into bases, at most one a pass ([`FoldClaims`]) unless an output is at its overrun ([`fold_forced`]).
//! 3. [`take_windows`] reads the payload: it stages the head line as the head file under a `.tmp` name ([`stage_head_file`]) and writes the base, or the segment when some row differs, through a `.partial` file renamed to the part's name ([`write_part`]), which no head lists yet.
//! 4. [`pack_config`] stages the head as a `.partial` file, checks what it is about to publish (below), renames the staged head file into place and then the staged head over the old one. The head's rename is the commit point, and the parts the head does not list, a superseded generation's among them, are deleted after it. A pass that reuses its tables stages its re-stamped head line ([`restamped_head_line`]) with [`stage_restamp`] in place of steps 1 to 3 and commits the same way.
//!
//! A pass that fails before its commit point is given up with [`Route::discard`], which deletes the files the pass itself created and has not published, each only while its name still names it.
//!
//! **A route's states.** A [`Route`] carries one pass of one configuration, once, and [`Route::state`] says how far it is. A call its state does not allow is refused with a message that names the state, and changes nothing.
//!
//! - [`RouteState::Planned`], from [`route_of`] or [`Route::restamped`]: [`claim_folds`], [`take_windows`], [`stage_restamp`] and `discard`. [`claim_folds`] refuses a route from [`Route::restamped`], which writes no row.
//! - [`RouteState::Taken`], once [`take_windows`] or [`stage_restamp`] returns: [`pack_config`] and `discard`. A second payload is refused, so a head never joins one payload's part to another's head line, and so is a fold, since the part is written for the route it was taken under. An empty payload also leaves the route here, with nothing staged, which [`pack_config`] refuses to commit.
//! - [`RouteState::Failed`], once a take, a commit or a re-stamp fails, for any reason, a panic among them: `discard` alone. A take that fails partway may have staged the head line of rows it never wrote. A commit that is refused is not tried again on the same route, though one refused before its first rename has changed nothing: whatever refused it, a part that is another's or a disk that is full, is the next pass's to plan over.
//! - [`RouteState::Committed`], from the moment the head is in place, whatever fails after it: nothing, and `discard` deletes nothing.
//! - [`RouteState::Discarded`]: `discard` alone, which deletes only what an earlier call failed to.
//!
//! **What is the driver's to do.** The module cannot see these, so a driver keeps to them:
//!
//! - It holds one live route a configuration, over a directory no other pass writes.
//! - It makes its routes after any step that replaces part files, a clone or a restore of the directory among them, since a copy of a part is another file and the commit refuses it.
//! - It compares [`Taken::received`] with the count the kernel wrote before it calls [`pack_config`]: a payload that ends early reads as a whole one.
//! - On any error it calls `discard` on every route, which every state allows.
//! - It reads [`Route::state`] before it takes an error from [`pack_config`] to mean that nothing is written: a superseded part that cannot be deleted fails the call after the head is in place, and the route is then [`RouteState::Committed`].
//!
//! A writer stopped at any [`Step`] leaves a head that lists only whole parts: the previous head with its parts, or the new one. Both files the commit renames are whole before either moves, so a write that fails, for want of disk space say, leaves the previous head file and head in place, and the two renames are all that lies between the old state and the new. Between them the head file on disk is not the one the head records, so [`read_head_line`] refuses it as `table._head_file_bytes` does and the tables read as a missing build, while the rows still read through the head; the format names one head file a configuration, so the two renames cannot be one. A pass stopped there, or whose second rename fails, leaves the directory so. The next pass removes whatever a stopped one left. Nothing is synced to the disk before a rename, as the Python writer syncs nothing, so the guarantee is against a stopped process, not against a power loss.
//!
//! **Staging files.** Every file this module makes is made by [`create_new`], which fails when the name is taken and follows no link. A staging name of the format's, which a killed writer may have left as anything, a link to a part among them, is unlinked first ([`create_staging`]), so nothing is written through it. A write that fails deletes its staging file, and so does a part's, a head's or a claim record's rename; the head file's staging file is the route's from the take on, and stays for `discard` when the commit fails.
//!
//! **What a commit checks.** Before either rename, [`pack_config`] holds the directory to what the pass knows of it, and a commit that finds a difference publishes nothing and deletes nothing. The head in place is the one the pass was planned over, which [`take_windows`] checks too, before it stages anything and again once the part's rows are read, just before the part takes its name. Every file the commit publishes is the one the pass knows by that name: the staged head file and the part as this pass wrote them, and each part of the prior head as the plan verified it, or, for a re-stamp, as the reuse check hashed it ([`Route::restamped`]), at the size the head records. A file is known by its device, its inode, its size and the time it was last written ([`FileId`]), since hashing a base again would read gigabytes. So a part that is removed, renamed over, or rewritten is found, and what is not found is a writer that rewrites one in place and leaves its size and its time as they were. The checks and the renames after them are separate calls, so they catch a pass that ran between this one's steps and not one that runs at the same moment: this module takes no lock, and the driver runs one pass over a directory at a time, as the cycle's pass lock has it.
//!
//! **The fold claim.** Under a cycle's run ([`CYCLE_RUN_ENV`]) the pass's one fold is claimed in the cycle's directory, which the caller names. The claim record is `row_delta.claim_fold`'s file ([`FOLD_CLAIM_NAME`], `{"run": …, "output": …}`), which a Python writer of the same pass reads and writes; a record of this run decides the claim. Without one, a writer here makes the run's claim by linking a file it has written whole to a name only this run uses (the record's name, a dot and sixteen hexadecimal digits of the run's SHA-256), which fails when the name exists, so of any number of writers here exactly one holds the pass's fold, and the rest read the holder from that file. The holder then writes the record and deletes other runs' claims; a holder stopped before it writes the record leaves that to the next writer here that reads its claim, which writes the record for the holder whenever the record is not this run's. Each writer offers the claim and stages the record under names of its own (the run's claim's name, its process and a count, and the next count where a file has the name, since a killed writer of the same process number may have left its offer linked to the claim) and renames the record whole, so the holder and the writers that write the record for it never share a staging file and a reader finds the record whole at every moment; a writer killed between staging and renaming leaves that file, which the next run's holder deletes with the run's claim. The record of another run is the usual state when a run starts, and the files do not tell an earlier run's record from a later one's, so a writer of an earlier run that is still running when a later run has claimed would write its own run's record back over the later one's, as a late `row_delta.claim_fold` does; the cycle's pass lock keeps two runs from overlapping. `row_delta.claim_fold` reads the record and renames a new one over it, which two Python writers can both do; a Python writer is held to a claim made here once the record is in place.
//!
//! **Stricter than the Python reader.** [`parse_head`] takes only counts where `row_delta.parse_head` takes whatever `int()` takes, and only strings for a part's name and digest; a head, a segment's header and a claim are read with `serde_json`, which refuses what `json.loads` takes and no writer writes (a byte-order mark, `NaN`, a lone surrogate); a number a head or a header is held to must be written as an integer, where Python's `==` also takes `1.0` or `true` for 1; a segment's header line is read up to [`HEADER_LINE_LIMIT`] bytes; a count is at most 2^63 - 1, the highest this writer writes back, and this writer refuses a pass, before it stages anything, whose head would carry a generation or a content past it; a head file is unpacked whole by `crate::gzip`, which refuses a member no writer writes, where `table.read_head_line` reads its first line and no more; and [`GzReader`] refuses a second member or any byte after the first, which Python's reader reads on through, though no writer writes either. Each makes a head, a part or a head file that no writer wrote unusable here. For a part or a head file that costs a new base or a kernel run and nothing else. A head this reader refuses is treated as `run_build._route_of` treats one that does not parse: every part of the output is deleted at the plan, before the new base is written, and the head stays in place until the commit replaces it, so until then a head of that kind that the Python reader does read (one with `"content": 0.0`, say) lists parts that are gone, and a pass stopped in between leaves it so for the next pass to replace. A part's name pattern takes ASCII digits where `\d` takes any decimal digit, so a file named with another script's digits is left where the Python writer deletes it.
//!
//! **Memory.** A payload streams through: [`take_windows`] holds the head line, megabytes, as the Python reader does, and beyond it the caller's read buffer, a deflate state and one buffer of packed bytes ([`gz`]); [`open_parts`] hashes a part through a fixed buffer.

mod gz;

use std::collections::BTreeMap;
use std::fs::{File, Metadata};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::os::unix::fs::{MetadataExt as _, OpenOptionsExt as _};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::pyjson::{self, Json};
use crate::tables;

pub use gz::{GzReader, GzWriter};

/// `row_delta.HEAD_FORMAT`.
pub const HEAD_FORMAT: &str = "ams-row-delta-head/1";
/// `row_delta.SEGMENT_FORMAT`.
pub const SEGMENT_FORMAT: &str = "ams-row-delta-segment/1";
/// `row_delta.MERGE_KEY`, the one way parts merge.
pub const MERGE_KEY: &str = "key";
/// `row_delta.SEGMENT_CAP`: the segments at which an output's fold is due whatever their size.
pub const SEGMENT_CAP: usize = 16;
/// `row_delta.FOLD_OVERRUN`: the segments past its cap at which an output folds whether or not it holds the pass's fold.
pub const FOLD_OVERRUN: usize = 5;
/// `row_delta.CYCLE_RUN_ENV`: the variable that names the artifact cycle's run, which every process of a pass inherits.
pub const CYCLE_RUN_ENV: &str = "AMS_CYCLE_RUN";
/// `output_sink.OUTPUT_COUNTS_ENV`: the variable that names the artifact cycle's counts file for its pass.
pub const OUTPUT_COUNTS_ENV: &str = "AMS_OUTPUT_COUNTS";
/// `output_sink.STAGING_SUFFIX`.
pub const STAGING_SUFFIX: &str = ".partial";
/// `cycle_paths.FOLD_CLAIM_NAME`: the claim record's name in the cycle's directory.
pub const FOLD_CLAIM_NAME: &str = "fold-claim.json";
/// `table.WINDOWS_FORMAT`.
pub const WINDOWS_FORMAT: &str = "ams-windows/3";
/// `table.WINDOWS_COLUMNS`.
pub const WINDOWS_COLUMNS: [&str; 7] = [
    "input",
    "left",
    "lookahead1",
    "lookahead2",
    "lookahead3",
    "lookahead4",
    "outcome",
];
/// `table.WINDOWS_COLUMN_LINE`: a payload's second line.
pub const WINDOWS_COLUMN_LINE: &[u8] =
    b"input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\n";
/// `table.WINDOWS_MARKER`: a head line's opening.
pub const WINDOWS_MARKER: &[u8] = b"# ams-windows/3\t";
/// The stamps a windows head carries (`table.INPUTS_STAMP`, `TABLE_DIGEST_STAMP`, `HEAD_FILE_STAMP`).
pub const INPUTS_STAMP: &str = "inputs";
pub const TABLE_DIGEST_STAMP: &str = "table_digest";
pub const HEAD_FILE_STAMP: &str = "head_file";
/// What `run_build._head_file_staging` adds to a head file's name for its staging name.
pub const HEAD_FILE_STAGING_SUFFIX: &str = ".tmp";
/// The most bytes of a segment's first line a header check reads; a header line is about a hundred.
pub const HEADER_LINE_LIMIT: u64 = 1 << 16;
/// The bytes a part is hashed and a head line skipped through.
const CHUNK: usize = 1 << 18;

/// What a writer or a reader here refuses, by the class the Python raises.
#[derive(Debug)]
pub enum Error {
    /// `row_delta.HeadError`: a head or one of its parts that cannot be trusted.
    Head(String),
    /// A `ValueError` that is no `HeadError`.
    Value(String),
    /// An `OSError`, with what it was raised over: a path, or a payload.
    Io { what: String, error: std::io::Error },
}

impl Error {
    fn io(path: &Path, error: std::io::Error) -> Self {
        Self::Io {
            what: path.display().to_string(),
            error,
        }
    }

    /// Whether this is the refusal of a file that is not there, Python's `FileNotFoundError`.
    pub fn is_missing(&self) -> bool {
        matches!(self, Self::Io { error, .. } if error.kind() == std::io::ErrorKind::NotFound)
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Head(message) | Self::Value(message) => out.write_str(message),
            Self::Io { what, error } => write!(out, "{what}: {error}"),
        }
    }
}

/// Which file a name or a handle leads to and how that file stood: its device and inode, its size, and the time it was last written, in seconds and nanoseconds. The module docstring says what a commit holds by it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileId {
    device: u64,
    inode: u64,
    size: u64,
    written: (i64, i64),
}

impl FileId {
    fn of(found: &Metadata) -> Self {
        Self {
            device: found.dev(),
            inode: found.ino(),
            size: found.size(),
            written: (found.mtime(), found.mtime_nsec()),
        }
    }

    /// The file a reader of `path` opens, or `None` when there is none.
    pub fn at(path: &Path) -> Result<Option<Self>, Error> {
        match std::fs::metadata(path) {
            Ok(found) => Ok(Some(Self::of(&found))),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(Error::io(path, error)),
        }
    }
}

/// Deletes `path` when it is there, and returns whether it was.
fn remove_if_there(path: &Path) -> Result<bool, Error> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(Error::io(path, error)),
    }
}

/// Deletes `path` when it is still `file` itself, neither another file nor a link, and returns whether it was.
fn remove_own(path: &Path, file: FileId) -> Result<bool, Error> {
    match std::fs::symlink_metadata(path) {
        Ok(found) if FileId::of(&found) == file => remove_if_there(path),
        Ok(_) => Ok(false),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(false),
        Err(error) => Err(Error::io(path, error)),
    }
}

/// Makes a file at `path`, where nothing may be, and opens it for writing: the one way this module makes a file.
fn create_new(path: &Path) -> std::io::Result<File> {
    File::options().write(true).create_new(true).open(path)
}

/// Makes the staging file `path`, once whatever has the name is unlinked. Only a killed writer leaves anything there.
fn create_staging(path: &Path) -> Result<File, Error> {
    remove_if_there(path)?;
    create_new(path).map_err(|error| Error::io(path, error))
}

/// `result`, the outcome of a step over the staging file `staging`, which is deleted when the step failed.
fn or_unstaged<T>(staging: &Path, result: Result<T, Error>) -> Result<T, Error> {
    if result.is_err() {
        let _ = std::fs::remove_file(staging);
    }
    result
}

/// Writes `bytes` into the staging file `staging`, open as `file`.
fn write_staged(staging: &Path, mut file: File, bytes: &[u8]) -> Result<(), Error> {
    or_unstaged(
        staging,
        file.write_all(bytes)
            .map_err(|error| Error::io(staging, error)),
    )
}

/// Renames the staging file `staging` over `target`.
fn rename_staged(staging: &Path, target: &Path) -> Result<(), Error> {
    or_unstaged(
        staging,
        std::fs::rename(staging, target).map_err(|error| Error::io(target, error)),
    )
}

/// The points of a pass between two changes to the directory, in the order a pass reaches them, at which the tests stop a writer as a kill would. Outside the tests reaching one does nothing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Step {
    /// One staging file a killed writer left is deleted ([`remove_staging`]).
    StagingRemoved,
    /// One part no head lists is deleted before the pass writes ([`remove_unlisted`]).
    UnlistedRemoved,
    /// The claim record is read and holds no claim of this run; the run's claim is not made yet ([`FoldClaims::claim`]).
    ClaimRead,
    /// The file a writer offers as the run's claim is written whole, under a name of its own.
    ClaimOffered,
    /// The run's claim is made: the offered file is linked to the run's name, and still under its own.
    ClaimLinked,
    /// The claim record's staging file is whole.
    ClaimRecordStaged,
    /// The claim record names this run's holder.
    ClaimRecorded,
    /// The head file's staging file exists and holds its gzip header alone.
    HeadFileStaging,
    /// The head file's staging file is whole.
    HeadFileStaged,
    /// A part's staging file exists and holds its gzip header alone.
    PartStaging,
    /// A part's staging file is whole.
    PartFilled,
    /// A part is under its own name, which no head lists.
    PartRenamed,
    /// The head's staging file is whole.
    HeadStaged,
    /// The head file is in place and the head still records the one before it.
    HeadFileRenamed,
    /// The head is in place: the commit point.
    HeadRenamed,
    /// One part the committed head does not list is deleted.
    SupersededRemoved,
    /// One file a pass that is given up created is deleted ([`Route::discard`]).
    Discarded,
}

#[cfg(not(test))]
fn reached(_step: Step) {}

#[cfg(test)]
fn reached(step: Step) {
    tests::hook::reached(step);
}

fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write as _;
    let mut text = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        let _ = write!(text, "{byte:02x}");
    }
    text
}

/// `repr` of a JSON value as Python holds it after `json.loads`, for the messages that quote one.
fn py_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_owned(),
        Value::Bool(true) => "True".to_owned(),
        Value::Bool(false) => "False".to_owned(),
        Value::Number(number) => number.to_string(),
        Value::String(text) => pyjson::repr_text(text),
        Value::Array(items) => {
            let items: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", items.join(", "))
        }
        Value::Object(members) => {
            let members: Vec<String> = members
                .iter()
                .map(|(key, item)| format!("{}: {}", pyjson::repr_text(key), py_repr(item)))
                .collect();
            format!("{{{}}}", members.join(", "))
        }
    }
}

/// `str` of a JSON value as Python holds it, a string as itself, for the messages that write one into a sentence.
fn py_str(value: Option<&Value>) -> String {
    match value {
        None => "None".to_owned(),
        Some(Value::String(text)) => text.clone(),
        Some(other) => py_repr(other),
    }
}

/// `value` as `json.dumps` writes it with its default separators, on one line: `, ` between items and `: ` after a key.
fn dumps(value: &Json) -> String {
    fn push(out: &mut String, value: &Json) {
        match value {
            Json::List(items) => {
                out.push('[');
                for (position, item) in items.iter().enumerate() {
                    if position > 0 {
                        out.push_str(", ");
                    }
                    push(out, item);
                }
                out.push(']');
            }
            Json::Object(members) => {
                out.push('{');
                for (position, (key, item)) in members.iter().enumerate() {
                    if position > 0 {
                        out.push_str(", ");
                    }
                    pyjson::push_string(out, key);
                    out.push_str(": ");
                    push(out, item);
                }
                out.push('}');
            }
            scalar => pyjson::push_compact(out, scalar),
        }
    }
    let mut out = String::new();
    push(&mut out, value);
    out
}

/// The highest count a head records: the highest this writer writes as `json.dumps` writes an integer.
const LAST_COUNT: u64 = i64::MAX as u64;

fn int(value: u64) -> Result<Json, Error> {
    i64::try_from(value)
        .map(Json::Int)
        .map_err(|_| Error::Value(format!("{value} is past what a head records")))
}

/// The count `value` holds, when it holds one a head records: an integer from 0 through [`LAST_COUNT`].
fn count_in(value: &Value) -> Option<u64> {
    value.as_i64().and_then(|count| u64::try_from(count).ok())
}

/// The count after `count`, for the generation or the content (`what`) a later head records. It is refused past [`LAST_COUNT`], where [`parse_head`] refuses it, so no head is written that this reader does not read.
fn following(count: u64, what: &str) -> Result<u64, Error> {
    count
        .checked_add(1)
        .filter(|next| *next <= LAST_COUNT)
        .ok_or_else(|| Error::Value(format!("no {what} follows {count} in a head")))
}

/// A JSON value read from a head as the value `json.dumps` writes back. A number that is no integer of 64 bits is refused, since its text would be Python's to choose; no writer puts one in a head.
fn python_json(value: &Value) -> Result<Json, Error> {
    Ok(match value {
        Value::Null => Json::Null,
        Value::Bool(flag) => Json::Bool(*flag),
        Value::Number(number) => Json::Int(number.as_i64().ok_or_else(|| {
            Error::Value(format!(
                "a head's stamps hold the number {number}, which no writer writes"
            ))
        })?),
        Value::String(text) => Json::str(text),
        Value::Array(items) => Json::List(
            items
                .iter()
                .map(python_json)
                .collect::<Result<Vec<Json>, Error>>()?,
        ),
        Value::Object(members) => Json::Object(
            members
                .iter()
                .map(|(key, item)| Ok((key.clone(), python_json(item)?)))
                .collect::<Result<Vec<(String, Json)>, Error>>()?,
        ),
    })
}

/// `row_delta.head_name`.
pub fn head_name(output: &str) -> String {
    format!("{output}.head")
}

/// `row_delta.base_name`.
pub fn base_name(output: &str, generation: u64) -> String {
    format!("{output}.{generation}.base")
}

/// `row_delta.segment_name`.
pub fn segment_name(output: &str, generation: u64, number: usize) -> String {
    format!("{output}.{generation}.{number}.delta")
}

/// `row_delta.head_path`.
pub fn head_path(directory: &Path, output: &str) -> PathBuf {
    directory.join(head_name(output))
}

/// One part as the head lists it (`row_delta.Part`): its file name, its size and SHA-256 on disk, its rows and their unpacked bytes.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Part {
    pub name: String,
    pub size: u64,
    pub sha256: String,
    pub rows: u64,
    pub rows_bytes: u64,
}

impl Part {
    fn json(&self) -> Result<Json, Error> {
        Ok(Json::Object(vec![
            ("name".to_owned(), Json::str(&self.name)),
            ("size".to_owned(), int(self.size)?),
            ("sha256".to_owned(), Json::str(&self.sha256)),
            ("rows".to_owned(), int(self.rows)?),
            ("rows_bytes".to_owned(), int(self.rows_bytes)?),
        ]))
    }

    /// `row_delta.Part.parse`, with each field held to its kind: a name and a digest are strings, the rest counts through [`LAST_COUNT`].
    fn parse(document: Option<&Value>) -> Result<Self, Error> {
        let Some(Value::Object(fields)) = document else {
            return Err(Error::Head(format!(
                "a head lists a part as {}",
                py_repr(document.unwrap_or(&Value::Null))
            )));
        };
        let field = |key: &str| {
            fields.get(key).ok_or_else(|| {
                Error::Head(format!(
                    "a head lists a part it does not describe: KeyError({})",
                    pyjson::repr_text(key)
                ))
            })
        };
        let text = |key: &str| match field(key)? {
            Value::String(text) => Ok(text.clone()),
            other => Err(Error::Head(format!(
                "a head lists a part whose {key} is {}",
                py_repr(other)
            ))),
        };
        let count = |key: &str| {
            let value = field(key)?;
            count_in(value).ok_or_else(|| {
                Error::Head(format!(
                    "a head lists a part whose {key} is {}",
                    py_repr(value)
                ))
            })
        };
        Ok(Self {
            name: text("name")?,
            size: count("size")?,
            sha256: text("sha256")?,
            rows: count("rows")?,
            rows_bytes: count("rows_bytes")?,
        })
    }
}

/// One output's head (`row_delta.Head`). `stamps` holds what the head's `stamps` object holds, in its order.
#[derive(Clone, Debug, PartialEq)]
pub struct Head {
    pub output: String,
    pub generation: u64,
    pub content: u64,
    pub stamps: Map<String, Value>,
    pub base: Part,
    pub segments: Vec<Part>,
    pub merge: String,
}

impl Head {
    /// The base and then the segments, as `row_delta.Head.parts` lists them.
    pub fn parts(&self) -> impl Iterator<Item = &Part> {
        std::iter::once(&self.base).chain(&self.segments)
    }

    /// `row_delta.Head.segment_rows_bytes`.
    pub fn segment_rows_bytes(&self) -> u64 {
        self.segments
            .iter()
            .fold(0, |sum, part| sum.saturating_add(part.rows_bytes))
    }

    /// The head file's text: `json.dumps(head.document(), indent=1)` and a newline, as `row_delta.commit` writes it.
    pub fn document(&self) -> Result<String, Error> {
        let segments = self
            .segments
            .iter()
            .map(Part::json)
            .collect::<Result<Vec<Json>, Error>>()?;
        let document = Json::Object(vec![
            ("format".to_owned(), Json::str(HEAD_FORMAT)),
            ("output".to_owned(), Json::str(&self.output)),
            ("generation".to_owned(), int(self.generation)?),
            ("content".to_owned(), int(self.content)?),
            (
                "stamps".to_owned(),
                python_json(&Value::Object(self.stamps.clone()))?,
            ),
            ("base".to_owned(), self.base.json()?),
            ("segments".to_owned(), Json::List(segments)),
            ("merge".to_owned(), Json::str(&self.merge)),
        ]);
        Ok(pyjson::indented(&document, 1) + "\n")
    }
}

/// `row_delta.with_segment`: `head` with `part` as its next segment, its stamps replaced and its content moved.
pub fn with_segment(head: &Head, part: Part, stamps: Map<String, Value>) -> Result<Head, Error> {
    let mut segments = head.segments.clone();
    segments.push(part);
    Ok(Head {
        stamps,
        segments,
        content: following(head.content, "content")?,
        ..head.clone()
    })
}

/// `row_delta.parse_head`: the head `raw` holds, which must be `output`'s. The module docstring says where this reader is the stricter.
pub fn parse_head(raw: &[u8], output: &str) -> Result<Head, Error> {
    let name = head_name(output);
    let refuse = |message: String| Error::Head(format!("{name} {message}"));
    let document: Value =
        serde_json::from_slice(raw).map_err(|error| refuse(format!("does not parse: {error}")))?;
    let Some(document) = document
        .as_object()
        .filter(|document| document.get("format").and_then(Value::as_str) == Some(HEAD_FORMAT))
    else {
        return Err(refuse(format!("is not an {HEAD_FORMAT} head")));
    };
    if document.get("output").and_then(Value::as_str) != Some(output) {
        return Err(refuse(format!(
            "names the output {}",
            py_repr(document.get("output").unwrap_or(&Value::Null))
        )));
    }
    let (Some(Value::Object(stamps)), Some(Value::Array(segments))) =
        (document.get("stamps"), document.get("segments"))
    else {
        return Err(refuse("holds no stamps or no segment list".to_owned()));
    };
    // A generation or a content past the last count is refused by its name. One that is no count at all is refused in `row_delta.parse_head`'s words, which name the generation for either.
    let followed = |key: &str| match document.get(key).and_then(Value::as_u64) {
        Some(count) if count <= LAST_COUNT => Ok(count),
        Some(count) => Err(refuse(format!(
            "names the {key} {count}, past the last a head records"
        ))),
        None => Err(refuse("names no generation".to_owned())),
    };
    let (generation, content) = (followed("generation")?, followed("content")?);
    let merge = document.get("merge");
    if merge.and_then(Value::as_str) != Some(MERGE_KEY) {
        return Err(refuse(format!(
            "merges its parts by {}",
            py_repr(merge.unwrap_or(&Value::Null))
        )));
    }
    let head = Head {
        output: output.to_owned(),
        generation,
        content,
        stamps: stamps.clone(),
        base: Part::parse(document.get("base"))?,
        segments: segments
            .iter()
            .map(|part| Part::parse(Some(part)))
            .collect::<Result<Vec<Part>, Error>>()?,
        merge: MERGE_KEY.to_owned(),
    };
    if head.base.name != base_name(output, generation) {
        return Err(refuse(format!(
            "lists {} as generation {generation}'s base",
            head.base.name
        )));
    }
    for (index, part) in head.segments.iter().enumerate() {
        let number = index + 1;
        if part.name != segment_name(output, generation, number) {
            return Err(refuse(format!(
                "lists {} as segment {number} of generation {generation}",
                part.name
            )));
        }
    }
    Ok(head)
}

/// `row_delta.read_head`: the head of `output` under `directory`, or `None` when there is none.
pub fn read_head(directory: &Path, output: &str) -> Result<Option<Head>, Error> {
    let path = head_path(directory, output);
    match tables::read_regular(&path) {
        Ok(raw) => parse_head(&raw, output).map(Some),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(Error::io(&path, error)),
    }
}

/// The SHA-256 of everything `source` still holds, as lowercase hexadecimal, read through a fixed buffer.
fn sha256_of(source: &mut impl Read) -> std::io::Result<String> {
    let mut digest = sha2::Sha256::new();
    let mut buffer = vec![0u8; CHUNK];
    loop {
        match source.read(&mut buffer) {
            Ok(0) => return Ok(hex(&digest.finalize())),
            Ok(count) => digest.update(&buffer[..count]),
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
}

/// `row_delta.file_sha256`.
pub fn file_sha256(path: &Path) -> Result<String, Error> {
    tables::open_regular(path)
        .and_then(|mut file| sha256_of(&mut file))
        .map_err(|error| Error::io(path, error))
}

/// The parts one head lists, each open at its start (`row_delta.OpenParts`): `handles[0]` is the base and `handles[n]` segment `n`. An open handle outlives a later writer's delete of its file.
#[derive(Debug)]
pub struct OpenParts {
    pub handles: Vec<File>,
    /// Each part's file as it stood before it was read, in the same order.
    files: Vec<FileId>,
}

/// `row_delta.open_parts`: every part `head` lists, opened and checked against it, its size always and its SHA-256 with `sha256`. A part that is missing or differs is a [`Error::Head`].
pub fn open_parts(directory: &Path, head: &Head, sha256: bool) -> Result<OpenParts, Error> {
    let (mut handles, mut files) = (Vec::new(), Vec::new());
    for part in head.parts() {
        let path = directory.join(&part.name);
        let mut handle = match tables::open_regular(&path) {
            Ok(handle) => handle,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                return Err(Error::Head(format!("{} is missing", part.name)));
            }
            Err(error) => return Err(Error::io(&path, error)),
        };
        let file = handle
            .metadata()
            .map(|found| FileId::of(&found))
            .map_err(|error| Error::io(&path, error))?;
        if file.size != part.size {
            return Err(Error::Head(format!(
                "{} is not the {} bytes its head records",
                part.name, part.size
            )));
        }
        if sha256 {
            let digest = sha256_of(&mut handle).map_err(|error| Error::io(&path, error))?;
            if digest != part.sha256 {
                return Err(Error::Head(format!(
                    "{} does not hash to the sha256 its head records",
                    part.name
                )));
            }
            handle
                .seek(SeekFrom::Start(0))
                .map_err(|error| Error::io(&path, error))?;
        }
        handles.push(handle);
        files.push(file);
    }
    Ok(OpenParts { handles, files })
}

/// The SHA-256 of the file at `path`, and which file it was as its read began, so that a write during or after the read shows as another.
pub fn hashed_file(path: &Path) -> Result<(String, FileId), Error> {
    let mut file = tables::open_regular(path).map_err(|error| Error::io(path, error))?;
    let found = file.metadata().map_err(|error| Error::io(path, error))?;
    let digest = sha256_of(&mut file).map_err(|error| Error::io(path, error))?;
    Ok((digest, FileId::of(&found)))
}

/// What a write did, as `output_sink` counts it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    /// Written after the compare found other bytes or no file.
    Changed,
    /// Written with no compare.
    Written,
    /// Left in place.
    Kept,
}

impl Outcome {
    fn name(self) -> &'static str {
        match self {
            Self::Changed => "changed",
            Self::Written => "written",
            Self::Kept => "kept",
        }
    }
}

/// The pass's counts file, when there is one, to which each write here appends its line as `output_sink._count` does: `<outcome>\t<bytes>` and a newline, in one write opened for appending. It never creates the file, and a line that cannot be written is lost, never failing the write it counts.
#[derive(Clone, Debug, Default)]
pub struct Counts {
    path: Option<PathBuf>,
}

impl Counts {
    /// The file [`OUTPUT_COUNTS_ENV`] names, if it names one.
    pub fn from_env() -> Self {
        Self {
            path: std::env::var_os(OUTPUT_COUNTS_ENV)
                .filter(|path| !path.is_empty())
                .map(PathBuf::from),
        }
    }

    #[cfg(test)]
    pub fn at(path: &Path) -> Self {
        Self {
            path: Some(path.to_owned()),
        }
    }

    fn append(&self, line: &str) {
        let Some(path) = &self.path else {
            return;
        };
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .append(true)
            .custom_flags(libc::O_NONBLOCK)
            .open(path)
        {
            let _ = file.write_all(line.as_bytes());
        }
    }

    fn count(&self, outcome: Outcome, bytes: u64) {
        self.append(&format!("{}\t{bytes}\n", outcome.name()));
    }

    /// `output_sink.note_rewritten`: counts that `output` was rewritten whole outside a fold or a first build.
    pub fn note_rewritten(&self, output: &str) {
        self.append(&format!("rewritten\t{output}\n"));
    }
}

/// Where a file at `target` is staged: its name with [`STAGING_SUFFIX`] added.
pub fn staging_path(target: &Path) -> PathBuf {
    let mut name = target.file_name().unwrap_or_default().to_owned();
    name.push(STAGING_SUFFIX);
    target.with_file_name(name)
}

fn create_parent(target: &Path) -> Result<(), Error> {
    match target.parent() {
        Some(parent) if !parent.as_os_str().is_empty() => {
            std::fs::create_dir_all(parent).map_err(|error| Error::io(parent, error))
        }
        _ => Ok(()),
    }
}

/// What a write of `bytes` over `target` comes to, as `output_sink._compare` finds it: [`Outcome::Kept`] over a regular file that already holds them.
fn compared(target: &Path, bytes: &[u8]) -> Outcome {
    match std::fs::metadata(target) {
        Err(_) => Outcome::Changed,
        Ok(found) if !found.is_file() => Outcome::Written,
        Ok(found) if found.len() != bytes.len() as u64 => Outcome::Changed,
        Ok(_) => match std::fs::read(target) {
            Ok(held) if held == bytes => Outcome::Kept,
            _ => Outcome::Changed,
        },
    }
}

/// A file that hashes and counts what is written to it, so a writer learns a part's size and SHA-256 without reading it back (`row_delta._Counting`).
struct Counting {
    file: File,
    digest: sha2::Sha256,
    size: u64,
}

impl Counting {
    fn new(file: File) -> Self {
        Self {
            file,
            digest: sha2::Sha256::new(),
            size: 0,
        }
    }
}

impl Write for Counting {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        let count = self.file.write(data)?;
        self.digest.update(&data[..count]);
        self.size += count as u64;
        Ok(count)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.file.flush()
    }
}

/// The gzip stream a part's rows are written into ([`write_part`]).
pub struct PartStream {
    stream: GzWriter<Counting>,
    staging: PathBuf,
}

impl PartStream {
    pub fn write(&mut self, data: &[u8]) -> Result<(), Error> {
        self.stream
            .write_all(data)
            .map_err(|error| Error::io(&self.staging, error))
    }
}

/// `row_delta.write_part`: writes one part, `name` under `directory`, through its staging file renamed to its name, and returns its [`Part`]. `fill` writes the part's lines into a gzip stream and returns the rows and their unpacked bytes. The gzip header names `gzip_name`, by default the part's own name; an empty `gzip_name` names no file, as a windows base does. A `fill` or a write that fails removes the staging file and leaves no part.
#[cfg(test)]
pub fn write_part(
    directory: &Path,
    name: &str,
    gzip_name: Option<&str>,
    counts: &Counts,
    fill: impl FnOnce(&mut PartStream) -> Result<(u64, u64), Error>,
) -> Result<Part, Error> {
    write_part_file(directory, name, gzip_name, counts, fill).map(|(part, _)| part)
}

/// [`write_part`], with the file it wrote beside the part.
fn write_part_file(
    directory: &Path,
    name: &str,
    gzip_name: Option<&str>,
    counts: &Counts,
    fill: impl FnOnce(&mut PartStream) -> Result<(u64, u64), Error>,
) -> Result<(Part, FileId), Error> {
    let target = directory.join(name);
    create_parent(&target)?;
    let staging = staging_path(&target);
    let file = create_staging(&staging)?;
    let filled = (|| {
        let at = |error| Error::io(&staging, error);
        let stream = GzWriter::new(Counting::new(file), gzip_name.unwrap_or(name)).map_err(at)?;
        let mut stream = PartStream {
            stream,
            staging: staging.clone(),
        };
        reached(Step::PartStaging);
        let (rows, rows_bytes) = fill(&mut stream)?;
        let counting = stream.stream.finish().map_err(at)?;
        let file = FileId::of(&counting.file.metadata().map_err(at)?);
        reached(Step::PartFilled);
        let part = Part {
            name: name.to_owned(),
            size: counting.size,
            sha256: hex(&counting.digest.finalize()),
            rows,
            rows_bytes,
        };
        Ok((part, file))
    })();
    let (part, file) = or_unstaged(&staging, filled)?;
    rename_staged(&staging, &target)?;
    reached(Step::PartRenamed);
    counts.count(Outcome::Written, part.size);
    Ok((part, file))
}

/// `row_delta.segment_header`: a segment's header line, its format, output, generation and number, and how it merges.
pub fn segment_header(
    output: &str,
    generation: u64,
    number: usize,
    merge: &str,
) -> Result<Vec<u8>, Error> {
    let header = Json::Object(vec![
        ("format".to_owned(), Json::str(SEGMENT_FORMAT)),
        ("output".to_owned(), Json::str(output)),
        ("generation".to_owned(), int(generation)?),
        ("segment".to_owned(), Json::count(number)),
        ("merge".to_owned(), Json::str(merge)),
    ]);
    Ok((dumps(&header) + "\n").into_bytes())
}

/// `row_delta.check_segment_header`: holds a segment's header line to the head that lists it. A header that names another format, output, generation, number or merge is a [`Error::Head`].
pub fn check_segment_header(
    line: &[u8],
    output: &str,
    generation: u64,
    number: usize,
    merge: &str,
) -> Result<(), Error> {
    let header: Value = serde_json::from_slice(line)
        .map_err(|error| Error::Head(format!("segment {number} has no header: {error}")))?;
    let Some(header) = header
        .as_object()
        .filter(|header| header.get("format").and_then(Value::as_str) == Some(SEGMENT_FORMAT))
    else {
        return Err(Error::Head(format!(
            "segment {number} is not an {SEGMENT_FORMAT} segment"
        )));
    };
    if header.get("output").and_then(Value::as_str) != Some(output)
        || header.get("generation").and_then(Value::as_u64) != Some(generation)
        || header.get("segment").and_then(Value::as_u64) != Some(number as u64)
    {
        return Err(Error::Head(format!(
            "{output} lists segment {number} of generation {generation}, whose header names segment {} of generation {}",
            py_str(header.get("segment")),
            py_str(header.get("generation"))
        )));
    }
    if header.get("merge").and_then(Value::as_str) != Some(merge) {
        return Err(Error::Head(format!(
            "{output} merges by {merge}, and segment {number}'s header says it merges by {}",
            py_str(header.get("merge"))
        )));
    }
    Ok(())
}

/// `row_delta.fold_due`: whether the writer that finds `head` writes the next generation's base, once it holds the pass's fold. `cap` is the output's segment cap, [`SEGMENT_CAP`] for the windows rows.
pub fn fold_due(head: &Head, cap: usize) -> bool {
    !head.segments.is_empty()
        && (head.segment_rows_bytes() >= head.base.rows_bytes || head.segments.len() >= cap)
}

/// `row_delta.fold_forced`: whether `head` lists [`FOLD_OVERRUN`] segments past its cap, so its writer folds whether or not it holds the pass's fold.
pub fn fold_forced(head: &Head, cap: usize) -> bool {
    head.segments.len() >= cap.saturating_add(FOLD_OVERRUN)
}

/// The claim record's text, as `row_delta.claim_fold` writes it.
fn claim_text(run: &str, output: &str) -> String {
    dumps(&Json::Object(vec![
        ("run".to_owned(), Json::str(run)),
        ("output".to_owned(), Json::str(output)),
    ])) + "\n"
}

/// The output a claim file holds for `run`: `None` when the file is missing, does not parse or holds another run's claim, which each count as no claim, and otherwise the holder, itself `None` when the claim names no output.
fn read_claim(path: &Path, run: &str) -> Result<Option<Option<String>>, Error> {
    let raw = match tables::read_regular(path) {
        Ok(raw) => raw,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(Error::io(path, error)),
    };
    let Ok(Value::Object(held)) = serde_json::from_slice::<Value>(&raw) else {
        return Ok(None);
    };
    if held.get("run").and_then(Value::as_str) != Some(run) {
        return Ok(None);
    }
    Ok(Some(
        held.get("output")
            .and_then(Value::as_str)
            .map(str::to_owned),
    ))
}

/// How many hexadecimal digits of a run's SHA-256 name its claim.
const RUN_TOKEN_DIGITS: usize = 16;

/// The name only `run`'s claim takes in the cycle's directory.
fn run_claim_name(run: &str) -> String {
    let digest = hex(&sha2::Sha256::digest(run.as_bytes()));
    format!("{FOLD_CLAIM_NAME}.{}", &digest[..RUN_TOKEN_DIGITS])
}

/// Whether `name` is a run's claim, or a file a writer offered for one or staged its record in ([`FoldClaims::own_file`]), of a run other than the one `own` names.
fn is_other_run_claim(name: &str, own: &str) -> bool {
    let Some(rest) = name
        .strip_prefix(FOLD_CLAIM_NAME)
        .and_then(|rest| rest.strip_prefix('.'))
    else {
        return false;
    };
    let Some((token, after)) = rest.split_at_checked(RUN_TOKEN_DIGITS) else {
        return false;
    };
    let of_a_writer = || {
        after
            .strip_prefix('.')
            .and_then(|rest| rest.strip_suffix(STAGING_SUFFIX))
            .and_then(|rest| rest.split_once('.'))
            .is_some_and(|(process, count)| all_digits(process) && all_digits(count))
    };
    token
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        && (after.is_empty() || of_a_writer())
        && !own.ends_with(token)
}

static OFFERS: AtomicU64 = AtomicU64::new(0);

/// A pass's fold claims as one process makes them (`row_delta.claim_fold`): under a cycle's run, in the cycle's directory, as the module docstring says; outside one, held here, so the first output to claim holds the fold for this value's life.
#[derive(Debug)]
pub struct FoldClaims {
    directory: PathBuf,
    run: Option<String>,
    held: Option<String>,
}

impl FoldClaims {
    /// The claims of `run` in the cycle's directory `directory` (`cycle_paths.CYCLE_VAR`); an empty or absent run is no cycle.
    pub fn new(directory: &Path, run: Option<&str>) -> Self {
        Self {
            directory: directory.to_owned(),
            run: run.filter(|run| !run.is_empty()).map(str::to_owned),
            held: None,
        }
    }

    /// The claims of the run [`CYCLE_RUN_ENV`] names, if it names one, in the cycle's directory `directory`. The environment gives the run alone: the directory is the caller's to name, since this crate knows no repository root and a test points the cycle's directory elsewhere.
    pub fn from_env(directory: &Path) -> Self {
        let run = std::env::var(CYCLE_RUN_ENV).ok();
        Self::new(directory, run.as_deref())
    }

    /// Makes a file under a name no other writer takes, for the one this writer offers as the run's claim (`own_name`) and for the one it stages the record in: the holder and any writer that writes the record for it may each be between staging and renaming at once, and each renames a whole file of its own. A name that is taken is left as it is and the next count tried: what has it may be the claim itself, which an offer stays linked to when its writer is killed.
    fn own_file(&self, own_name: &str) -> Result<(PathBuf, File), Error> {
        loop {
            let path = self.directory.join(format!(
                "{own_name}.{}.{}{STAGING_SUFFIX}",
                std::process::id(),
                OFFERS.fetch_add(1, Ordering::Relaxed)
            ));
            match create_new(&path) {
                Ok(file) => return Ok((path, file)),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(error) => return Err(Error::io(&path, error)),
            }
        }
    }

    /// Puts `text` in place as the claim record, through a file of this writer's own.
    fn write_record(
        &self,
        record: &Path,
        own_name: &str,
        text: &str,
        counts: &Counts,
    ) -> Result<(), Error> {
        let (staging, file) = self.own_file(own_name)?;
        write_staged(&staging, file, text.as_bytes())?;
        reached(Step::ClaimRecordStaged);
        rename_staged(&staging, record)?;
        reached(Step::ClaimRecorded);
        counts.count(Outcome::Written, text.len() as u64);
        Ok(())
    }

    /// Claims the pass's one fold for `output` and returns whether `output` holds it.
    pub fn claim(&mut self, output: &str, counts: &Counts) -> Result<bool, Error> {
        let Some(run) = self.run.clone() else {
            let holder = self.held.get_or_insert_with(|| output.to_owned());
            return Ok(holder == output);
        };
        let record = self.directory.join(FOLD_CLAIM_NAME);
        if let Some(holder) = read_claim(&record, &run)? {
            return Ok(holder.as_deref() == Some(output));
        }
        reached(Step::ClaimRead);
        std::fs::create_dir_all(&self.directory)
            .map_err(|error| Error::io(&self.directory, error))?;
        let text = claim_text(&run, output);
        let own_name = run_claim_name(&run);
        let own = self.directory.join(&own_name);
        let (offered, file) = self.own_file(&own_name)?;
        write_staged(&offered, file, text.as_bytes())?;
        reached(Step::ClaimOffered);
        let linked = std::fs::hard_link(&offered, &own);
        if linked.is_ok() {
            reached(Step::ClaimLinked);
        }
        let _ = std::fs::remove_file(&offered);
        match linked {
            Ok(()) => {}
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                let Some(holder) = read_claim(&own, &run)? else {
                    return Err(Error::Value(format!(
                        "{} is not the claim of the run {}",
                        own.display(),
                        pyjson::repr_text(&run)
                    )));
                };
                // The holder writes the record once its claim is made. One stopped before that leaves the record to the next writer that reads its claim, so a Python writer of the run finds the holder too. The record of another run is written over, as the module docstring says.
                if let Some(held) = &holder
                    && read_claim(&record, &run)?.is_none()
                {
                    self.write_record(&record, &own_name, &claim_text(&run, held), counts)?;
                }
                return Ok(holder.as_deref() == Some(output));
            }
            Err(error) => return Err(Error::io(&own, error)),
        }
        self.write_record(&record, &own_name, &text, counts)?;
        let entries = std::fs::read_dir(&self.directory)
            .map_err(|error| Error::io(&self.directory, error))?;
        for entry in entries.flatten() {
            if entry
                .file_name()
                .to_str()
                .is_some_and(|name| is_other_run_claim(name, &own_name))
            {
                let _ = std::fs::remove_file(entry.path());
            }
        }
        Ok(true)
    }
}

fn all_digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit())
}

/// Whether `name` is a base's or a segment's name of `output`, `row_delta._part_pattern` over ASCII digits.
fn is_part_name(name: &str, output: &str) -> bool {
    let Some(rest) = name
        .strip_prefix(output)
        .and_then(|rest| rest.strip_prefix('.'))
    else {
        return false;
    };
    if let Some(generation) = rest.strip_suffix(".base") {
        return all_digits(generation);
    }
    rest.strip_suffix(".delta")
        .and_then(|stem| stem.split_once('.'))
        .is_some_and(|(generation, number)| all_digits(generation) && all_digits(number))
}

/// `row_delta.remove_matching`: deletes every file under `directory` whose name `matches`, in name order, and returns their names. `step` is reached after each delete.
fn remove_matching(
    directory: &Path,
    matches: impl Fn(&str) -> bool,
    step: Step,
) -> Result<Vec<String>, Error> {
    let at = |error| Error::io(directory, error);
    let mut names = Vec::new();
    for entry in std::fs::read_dir(directory).map_err(at)? {
        let name = entry.map_err(at)?.file_name();
        if let Some(name) = name.to_str().filter(|name| matches(name)) {
            names.push(name.to_owned());
        }
    }
    names.sort();
    for name in &names {
        remove_if_there(&directory.join(name))?;
        reached(step);
    }
    Ok(names)
}

fn remove_unlisted_at(
    directory: &Path,
    output: &str,
    head: Option<&Head>,
    step: Step,
) -> Result<Vec<String>, Error> {
    remove_matching(
        directory,
        |name| {
            is_part_name(name, output)
                && !head.is_some_and(|head| head.parts().any(|part| part.name == name))
        },
        step,
    )
}

/// `row_delta.remove_unlisted`: deletes every base and segment of `output` under `directory` that `head` does not list, all of them with no head, and returns their names. A staging file is no part and is left.
pub fn remove_unlisted(
    directory: &Path,
    output: &str,
    head: Option<&Head>,
) -> Result<Vec<String>, Error> {
    remove_unlisted_at(directory, output, head, Step::UnlistedRemoved)
}

/// `row_delta.remove_staging`: deletes every staging file of `output`'s parts and head under `directory` and returns their names. Only a writer killed while it filled one leaves it. A writer calls this before it writes anything of `output`, while no other writer of `output` runs.
pub fn remove_staging(directory: &Path, output: &str) -> Result<Vec<String>, Error> {
    let head = head_name(output);
    remove_matching(
        directory,
        |name| {
            name.strip_suffix(STAGING_SUFFIX)
                .is_some_and(|staged| staged == head || is_part_name(staged, output))
        },
        Step::StagingRemoved,
    )
}

/// `output_sink.replace_output(target, text)`: puts `text` at `target` through its staging file, made exclusively and renamed into place, and counts the write. `ready` is asked once the staging file is whole, just before the rename; a refusal of its own, or a write that fails, removes the staging file and leaves `target` as it was.
pub fn replace_file(
    target: &Path,
    text: &str,
    counts: &Counts,
    ready: impl FnOnce() -> Result<(), Error>,
) -> Result<(), Error> {
    let staging = staging_path(target);
    write_staged(&staging, create_staging(&staging)?, text.as_bytes())?;
    or_unstaged(&staging, ready())?;
    rename_staged(&staging, target)?;
    counts.count(Outcome::Written, text.len() as u64);
    Ok(())
}

/// A head's document ready for its place, as `output_sink.replace_output(…, keep_if_equal=True)` puts one there: staged whole beside it, or with nothing staged when the head in place already holds the text.
struct StagedHead {
    target: PathBuf,
    staging: Option<PathBuf>,
    outcome: Outcome,
    length: u64,
}

impl StagedHead {
    fn new(directory: &Path, output: &str, text: &str) -> Result<Self, Error> {
        let target = head_path(directory, output);
        let outcome = compared(&target, text.as_bytes());
        let staging = if outcome == Outcome::Kept {
            None
        } else {
            create_parent(&target)?;
            let staging = staging_path(&target);
            write_staged(&staging, create_staging(&staging)?, text.as_bytes())?;
            reached(Step::HeadStaged);
            Some(staging)
        };
        Ok(Self {
            target,
            staging,
            outcome,
            length: text.len() as u64,
        })
    }

    /// Renames the head into place, the commit point, after which the caller records the commit and then calls [`StagedHead::placed`].
    fn place(&self) -> Result<(), Error> {
        match &self.staging {
            Some(staging) => rename_staged(staging, &self.target),
            None => Ok(()),
        }
    }

    /// Reaches the step of a head renamed into place, and counts the write.
    fn placed(&self, counts: &Counts) {
        if self.staging.is_some() {
            reached(Step::HeadRenamed);
        }
        counts.count(self.outcome, self.length);
    }

    /// Deletes the staging file, for a commit that is refused.
    fn withdraw(&self) {
        if let Some(staging) = &self.staging {
            let _ = std::fs::remove_file(staging);
        }
    }
}

/// `row_delta.commit`: puts `head` in place, the commit point, unless the head there already holds its text, and then deletes the parts it does not list, an older generation's and any a failed pass left. Returns the names deleted. It takes `head` at its word, as `row_delta.commit` does; [`pack_config`] checks the files a head lists before it commits.
#[cfg(test)]
pub fn commit(directory: &Path, head: &Head, counts: &Counts) -> Result<Vec<String>, Error> {
    let staged = StagedHead::new(directory, &head.output, &head.document()?)?;
    staged.place()?;
    staged.placed(counts);
    remove_unlisted_at(directory, &head.output, Some(head), Step::SupersededRemoved)
}

/// `table.windows_output`: the name of one configuration's windows rows as an output in the segment format.
pub fn windows_output(config: &str) -> String {
    format!("windows-{config}.tsv.gz")
}

/// `table.windows_head_path`.
pub fn windows_head_path(directory: &Path, config: &str) -> PathBuf {
    head_path(directory, &windows_output(config))
}

fn head_file_name(config: &str) -> String {
    format!("windows-{config}.head.json.gz")
}

/// `table.windows_head_file`: one configuration's head file.
pub fn windows_head_file(directory: &Path, config: &str) -> PathBuf {
    directory.join(head_file_name(config))
}

/// `run_build._head_file_staging`: the name one configuration's head file is staged under, which every stamped build of the configuration writes again.
pub fn head_file_staging(directory: &Path, config: &str) -> PathBuf {
    directory.join(head_file_name(config) + HEAD_FILE_STAGING_SUFFIX)
}

/// `table.windows_head`: one configuration's windows head. With none it is the refusal of a missing file ([`Error::is_missing`]). A head that parses merges by key, the one merge [`parse_head`] takes.
pub fn windows_head(directory: &Path, config: &str) -> Result<Head, Error> {
    read_head(directory, &windows_output(config))?.ok_or_else(|| {
        Error::io(
            &windows_head_path(directory, config),
            std::io::Error::new(std::io::ErrorKind::NotFound, "no windows head"),
        )
    })
}

/// `table._head_file_bytes`: the head file `head`'s stamps name, checked against them by name, size and SHA-256. A head file that differs is one a build wrote and never committed a head over.
fn head_file_bytes(directory: &Path, config: &str, head: &Head) -> Result<Vec<u8>, Error> {
    let name = head_file_name(config);
    let Some(recorded) = head
        .stamps
        .get(HEAD_FILE_STAMP)
        .and_then(Value::as_object)
        .filter(|recorded| recorded.get("name").and_then(Value::as_str) == Some(name.as_str()))
    else {
        return Err(Error::Value(format!(
            "{} names no head file {name}",
            head_name(&windows_output(config))
        )));
    };
    let path = directory.join(&name);
    let raw = tables::read_regular(&path).map_err(|error| Error::io(&path, error))?;
    if recorded.get("size").and_then(Value::as_u64) != Some(raw.len() as u64)
        || recorded.get("sha256").and_then(Value::as_str)
            != Some(hex(&sha2::Sha256::digest(&raw)).as_str())
    {
        return Err(Error::Value(format!(
            "{name} is not the head file its head records: the build that wrote it never committed"
        )));
    }
    Ok(raw)
}

/// `table.read_head_line`: one configuration's windows head and its head file's line, the payload's head line, the head file checked against the name, size and SHA-256 the head's stamps record before it is unpacked.
pub fn read_head_line(directory: &Path, config: &str) -> Result<(Head, Vec<u8>), Error> {
    let head = windows_head(directory, config)?;
    let raw = head_file_bytes(directory, config, &head)?;
    let mut line = crate::gzip::gunzip(&raw)
        .map_err(|error| Error::Value(format!("{}: {error}", head_file_name(config))))?;
    if let Some(end) = line.iter().position(|byte| *byte == b'\n') {
        line.truncate(end + 1);
    }
    Ok((head, line))
}

/// `table.restamped_head_line`: `line`, one configuration's head line stamped `stamped`, stamped `inputs` instead, which is the line the kernel writes for the same table under `--inputs=<inputs>`, byte for byte. The kernel writes `config` and then `inputs` first, so the stamp has one place in the line; a line that does not open with this format's marker, `config` and `stamped` there is refused, and so is a value that is not printable ASCII without a quotation mark or a backslash, which JSON writes between quotation marks as it is.
pub fn restamped_head_line(
    line: &[u8],
    config: &str,
    stamped: &str,
    inputs: &str,
) -> Result<Vec<u8>, Error> {
    for value in [config, stamped, inputs] {
        if !value
            .bytes()
            .all(|byte| (b' '..=b'~').contains(&byte) && byte != b'"' && byte != b'\\')
        {
            return Err(Error::Value(format!(
                "{} is not a value the head line can be re-stamped with in place",
                pyjson::repr_text(value)
            )));
        }
    }
    let opening = |stamp: &str| {
        let mut opening = WINDOWS_MARKER.to_vec();
        opening.extend_from_slice(
            format!("{{\"config\":\"{config}\",\"inputs\":\"{stamp}\",").as_bytes(),
        );
        opening
    };
    let Some(rest) = line.strip_prefix(opening(stamped).as_slice()) else {
        return Err(Error::Value(format!(
            "the {config} head line does not open with its configuration and the stamp {}",
            pyjson::repr_text(stamped)
        )));
    };
    let mut restamped = opening(inputs);
    restamped.extend_from_slice(rest);
    Ok(restamped)
}

/// Reads through the next newline of `stream`, or `limit` bytes, or its end, whichever comes first, as `readline(limit)` does.
fn read_line(stream: &mut impl BufRead, limit: u64) -> std::io::Result<Vec<u8>> {
    let mut line = Vec::new();
    stream.take(limit).read_until(b'\n', &mut line)?;
    Ok(line)
}

/// `table.check_windows_header`: reads past a whole payload's head line and column line in `stream`, checking that the first begins with this format's marker and the second is the column line. The head line, megabytes of JSON, is skipped a buffer at a time and never held whole.
pub fn check_windows_header(stream: &mut impl BufRead, name: &str) -> Result<(), Error> {
    let at = |error| Error::Io {
        what: name.to_owned(),
        error,
    };
    let mut marker = Vec::new();
    stream
        .by_ref()
        .take(WINDOWS_MARKER.len() as u64)
        .read_to_end(&mut marker)
        .map_err(at)?;
    if marker != WINDOWS_MARKER {
        return Err(Error::Value(format!(
            "{name}: not a {WINDOWS_FORMAT} enumeration"
        )));
    }
    loop {
        let piece = read_line(stream, CHUNK as u64).map_err(at)?;
        if piece.is_empty() || piece.ends_with(b"\n") {
            break;
        }
    }
    let columns = read_line(stream, WINDOWS_COLUMN_LINE.len() as u64 + 1).map_err(at)?;
    if columns != WINDOWS_COLUMN_LINE {
        return Err(Error::Value(format!(
            "{name}: window columns are not {}",
            pyjson::repr_texts(&WINDOWS_COLUMNS)
        )));
    }
    Ok(())
}

/// The check of `run_build._header_checks` for one part of `head`, `number` 0 for the base, named `name`, and `n` for segment `n`: reads past the lines before the part's rows in its unpacked `stream` and refuses them unless they are what `head` expects, the base's head line's marker and its column line ([`check_windows_header`]), or a segment's header line ([`check_segment_header`]). The plan runs it over every part ([`parts_read`]) and a driver runs it again as it feeds a part's rows on, so no feed refuses a part the plan let through.
pub fn strip_header(
    stream: &mut impl BufRead,
    head: &Head,
    number: usize,
    name: &str,
) -> Result<(), Error> {
    if number == 0 {
        return check_windows_header(stream, name);
    }
    let line = read_line(stream, HEADER_LINE_LIMIT).map_err(|error| Error::Io {
        what: name.to_owned(),
        error,
    })?;
    check_segment_header(&line, &head.output, head.generation, number, &head.merge)
}

/// `run_build._parts_read`: whether every open part passes its header check (`run_build._header_checks`), each unpacking only the lines before its rows ([`strip_header`]). Every handle is left at its start. The plan runs it so that a part an earlier format wrote, which still hashes to its head, routes to a new base and fails no build.
pub fn parts_read(opened: &mut OpenParts, head: &Head) -> bool {
    let mut read = true;
    for (number, (handle, part)) in opened.handles.iter_mut().zip(head.parts()).enumerate() {
        let mut stream = BufReader::new(GzReader::new(&mut *handle));
        let passed = strip_header(&mut stream, head, number, &part.name).is_ok();
        drop(stream);
        let rewound = handle.seek(SeekFrom::Start(0)).is_ok();
        read = read && passed && rewound;
    }
    read
}

/// How a configuration's rows are written this pass (`run_build.SEGMENT_ROUTE`, `BASE_ROUTE`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RouteKind {
    /// The rows that differ from the prior head's, as its next segment; with none, the head alone.
    Segment,
    /// The whole payload, as the next generation's base.
    Base,
}

impl RouteKind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Segment => "segment",
            Self::Base => "base",
        }
    }
}

/// Why a route is a base (`run_build.WindowsRoute.reason`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BaseReason {
    /// No head.
    First,
    /// A head or a part that does not read, which the cycle reports as `rewritten whole`.
    Unusable,
    /// The prior head's fold is due and this configuration holds the pass's fold, or is at its overrun.
    Fold,
}

impl BaseReason {
    pub fn name(self) -> &'static str {
        match self {
            Self::First => "first",
            Self::Unusable => "unusable",
            Self::Fold => "fold",
        }
    }
}

/// A head file staged under its `.tmp` name, with the size and SHA-256 the head records for it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StagedHeadFile {
    pub path: PathBuf,
    pub size: u64,
    pub sha256: String,
    file: FileId,
}

/// How far a route's pass is, and with it which calls the route allows, as the module docstring lists them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RouteState {
    /// Nothing is taken.
    Planned,
    /// The payload is read to its end, and what the head is to list is written.
    Taken,
    /// A take, a commit or a re-stamp failed before the commit point.
    Failed,
    /// The head is in place.
    Committed,
    /// The pass is given up.
    Discarded,
}

/// One configuration's route through a pass (`run_build.WindowsRoute`): how its rows are written, decided from its head before anything is written, and what the pass has staged and written for it.
#[derive(Debug)]
pub struct Route {
    pub config: String,
    pub directory: PathBuf,
    pub kind: RouteKind,
    pub reason: Option<BaseReason>,
    /// The head the pass found, when it parsed.
    pub prior: Option<Head>,
    /// The prior head's parts, open, on the segment route, for the reader that merges against them.
    pub opened: Option<OpenParts>,
    /// Whether a fold comes at its overrun, without the pass's fold.
    pub forced: bool,
    /// Whether the route is a re-stamp's ([`Route::restamped`]).
    restamps: bool,
    pub staged: Option<StagedHeadFile>,
    pub part: Option<Part>,
    /// The file `part` was written as.
    part_file: Option<FileId>,
    /// On the segment route, the files of the prior head's parts, as the plan verified them or [`Route::restamped`] was given them, with none for a part it was given no file of.
    inherited: Vec<Option<FileId>>,
    /// The head this pass committed, from the moment it is in place ([`pack_config`]). The part the pass wrote is that head's from then on, and [`Route::discard`] deletes nothing.
    pub committed: Option<Head>,
    state: RouteState,
}

impl Route {
    fn new(config: &str, directory: &Path, kind: RouteKind, reason: Option<BaseReason>) -> Self {
        Self {
            config: config.to_owned(),
            directory: directory.to_owned(),
            kind,
            reason,
            prior: None,
            opened: None,
            forced: false,
            restamps: false,
            staged: None,
            part: None,
            part_file: None,
            inherited: Vec::new(),
            committed: None,
            state: RouteState::Planned,
        }
    }

    /// The route of a pass that reuses its tables and re-stamps `prior` ([`stage_restamp`]): a segment route that writes no row. A head of another configuration's output is refused. `found` is the file each part's name led to when the driver hashed it ([`hashed_file`]), and the commit refuses a part that is another file by then, is not among them or is not the size `prior` records.
    pub fn restamped(
        config: &str,
        directory: &Path,
        prior: Head,
        found: &BTreeMap<String, FileId>,
    ) -> Result<Self, Error> {
        let output = windows_output(config);
        if prior.output != output {
            return Err(Error::Value(format!(
                "{config}: a re-stamp of {output} was given the head of {}",
                prior.output
            )));
        }
        let inherited = prior
            .parts()
            .map(|part| found.get(&part.name).copied())
            .collect();
        Ok(Self {
            prior: Some(prior),
            inherited,
            restamps: true,
            ..Self::new(config, directory, RouteKind::Segment, None)
        })
    }

    pub fn output(&self) -> String {
        windows_output(&self.config)
    }

    pub fn state(&self) -> RouteState {
        self.state
    }

    /// The generation a base this pass writes opens: 0 with no prior head, and otherwise the one after the prior head's.
    fn next_generation(&self) -> Result<u64, Error> {
        match &self.prior {
            Some(prior) => following(prior.generation, "generation"),
            None => Ok(0),
        }
    }

    /// The generation and the content of the head this pass commits, given whether it writes a part: the prior head's own when a segment route writes none, its content moved when it writes a segment, and for a base the next generation and the content moved. A count [`parse_head`] would refuse is refused here, which [`take_windows`] asks before it stages anything.
    fn counts_after(&self, part: bool) -> Result<(u64, u64), Error> {
        match (self.kind, &self.prior) {
            (RouteKind::Segment, Some(prior)) if !part => Ok((prior.generation, prior.content)),
            (RouteKind::Segment, Some(prior)) => {
                Ok((prior.generation, following(prior.content, "content")?))
            }
            (_, prior) => Ok((
                self.next_generation()?,
                match prior {
                    Some(prior) => following(prior.content, "content")?,
                    None => 0,
                },
            )),
        }
    }

    /// Refuses a route that is not in the state `wanted`, by the state it is in: [`RouteState::Planned`] for a call that begins the pass's writes, [`RouteState::Taken`] for the commit.
    fn require(&self, wanted: RouteState) -> Result<(), Error> {
        if self.state == wanted {
            return Ok(());
        }
        let state = match self.state {
            RouteState::Planned => "is planned and has taken no payload to commit",
            RouteState::Taken => "has taken its payload and can only be committed or discarded",
            RouteState::Failed => "has failed and can only be discarded",
            RouteState::Committed => "has committed its head and writes no more",
            RouteState::Discarded => "is given up and writes no more",
        };
        Err(Error::Value(format!("{}: the pass {state}", self.config)))
    }

    /// Refuses a pass whose head in place is not the one it was planned over: another pass has committed since, and this one would take the name of a part that head lists, or delete its parts as superseded.
    fn check_prior(&self) -> Result<(), Error> {
        let output = self.output();
        let planned = match read_head(&self.directory, &output) {
            Ok(found) => found == self.prior,
            // A head that does not parse is the one a base over an unusable head replaces.
            Err(Error::Head(_)) => {
                self.prior.is_none() && self.reason == Some(BaseReason::Unusable)
            }
            Err(error) => return Err(error),
        };
        if planned {
            Ok(())
        } else {
            Err(Error::Head(format!(
                "{} is not the head this pass was planned over",
                head_name(&output)
            )))
        }
    }

    /// Refuses a commit of `head` over a file the pass does not know: `staged`, the part this pass wrote and each part of the prior head must be the files they were, and each part the size `head` records.
    fn check_files(&self, head: &Head, staged: &StagedHeadFile) -> Result<(), Error> {
        let check = |path: &Path, file: Option<FileId>, size: u64| {
            let found = FileId::at(path)?;
            if found == file && found.is_some_and(|found| found.size == size) {
                return Ok(());
            }
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            Err(Error::Head(match found {
                None => format!("{name} is missing where the pass would commit it"),
                Some(_) => {
                    format!("{name} is not the file this pass wrote or was planned over")
                }
            }))
        };
        check(&staged.path, Some(staged.file), staged.size)?;
        let inherited = match self.kind {
            RouteKind::Segment => self.inherited.as_slice(),
            RouteKind::Base => &[],
        };
        let mut files = inherited.iter().copied().chain([self.part_file]);
        for part in head.parts() {
            let file = files.next().flatten();
            check(&self.directory.join(&part.name), file, part.size)?;
        }
        Ok(())
    }

    /// `run_build.WindowsRoute.part_name`: the name this pass's part is written under, the next segment of the prior head's generation or the next generation's base.
    pub fn part_name(&self) -> Result<String, Error> {
        Ok(match (self.kind, &self.prior) {
            (RouteKind::Segment, Some(prior)) => {
                segment_name(&prior.output, prior.generation, prior.segments.len() + 1)
            }
            _ => base_name(&self.output(), self.next_generation()?),
        })
    }

    /// `run_build.WindowsRoute.head`: the head this pass commits, the prior head with the new segment, the prior head alone under this pass's stamps when no row differed, or the new base.
    pub fn head(&self, stamps: Map<String, Value>) -> Result<Head, Error> {
        match (self.kind, &self.prior, &self.part) {
            (RouteKind::Segment, Some(prior), None) => Ok(Head {
                stamps,
                ..prior.clone()
            }),
            (RouteKind::Segment, Some(prior), Some(part)) => {
                with_segment(prior, part.clone(), stamps)
            }
            (RouteKind::Base, _, Some(part)) => {
                let (generation, content) = self.counts_after(true)?;
                Ok(Head {
                    output: self.output(),
                    generation,
                    content,
                    stamps,
                    base: part.clone(),
                    segments: Vec::new(),
                    merge: MERGE_KEY.to_owned(),
                })
            }
            _ => Err(Error::Value(format!(
                "{}: the pass has no {} to commit a head over",
                self.config,
                if self.kind == RouteKind::Base {
                    "base"
                } else {
                    "prior head"
                }
            ))),
        }
    }

    /// Closes the prior head's parts.
    pub fn close(&mut self) {
        self.opened = None;
    }

    /// `run_build.WindowsRoute.discard`: gives the pass up and deletes the files it created under names no head lists, the staged head file and the part. Each is deleted only while its name still names the file this pass wrote, so another pass's file under the same name stays, where `run_build`'s deletes whatever has the part's name. The route writes nothing afterward, and a second call deletes only what the first failed to. Once the pass's head is in place ([`Route::committed`]) the part is that head's, and this deletes nothing, whatever failed after the commit point; `run_build`'s driver never discards a route it has committed, and here a route cannot.
    pub fn discard(&mut self) -> Result<(), Error> {
        self.close();
        if self.state == RouteState::Committed {
            return Ok(());
        }
        self.state = RouteState::Discarded;
        if let Some(staged) = &self.staged {
            if remove_own(&staged.path, staged.file)? {
                reached(Step::Discarded);
            }
            self.staged = None;
        }
        if let (Some(part), Some(file)) = (&self.part, self.part_file)
            && remove_own(&self.directory.join(&part.name), file)?
        {
            reached(Step::Discarded);
        }
        self.part = None;
        self.part_file = None;
        Ok(())
    }
}

/// `run_build._route_of`: one configuration's route before any fold is claimed, as step 1 of the module docstring says. A refusal that is no [`Error::Head`], a directory that does not list or a part that does not open among them, fails the pass.
pub fn route_of(directory: &Path, config: &str) -> Result<Route, Error> {
    let output = windows_output(config);
    let unusable = |prior: Option<Head>| Route {
        prior,
        ..Route::new(
            config,
            directory,
            RouteKind::Base,
            Some(BaseReason::Unusable),
        )
    };
    remove_staging(directory, &output)?;
    let head = match read_head(directory, &output) {
        Ok(head) => head,
        Err(Error::Head(_)) => {
            remove_unlisted(directory, &output, None)?;
            return Ok(unusable(None));
        }
        Err(error) => return Err(error),
    };
    remove_unlisted(directory, &output, head.as_ref())?;
    let Some(head) = head else {
        return Ok(Route::new(
            config,
            directory,
            RouteKind::Base,
            Some(BaseReason::First),
        ));
    };
    let mut opened = match open_parts(directory, &head, true) {
        Ok(opened) => opened,
        Err(Error::Head(_)) => return Ok(unusable(Some(head))),
        Err(error) => return Err(error),
    };
    if !parts_read(&mut opened, &head) {
        return Ok(unusable(Some(head)));
    }
    Ok(Route {
        prior: Some(head),
        inherited: opened.files.iter().copied().map(Some).collect(),
        opened: Some(opened),
        ..Route::new(config, directory, RouteKind::Segment, None)
    })
}

/// The fold half of `run_build._plan_windows`: among `routes`, in configuration order, the ones whose fold is due claim the pass's fold, the one with the most segments first and then in the order given; the one that holds it becomes a base, and so does any at its overrun, and the rest stay segments and wait. A route that is past its plan, or a re-stamp's, is refused before any fold is claimed.
pub fn claim_folds(
    routes: &mut [Route],
    claims: &mut FoldClaims,
    cap: usize,
    counts: &Counts,
) -> Result<(), Error> {
    for route in &*routes {
        route.require(RouteState::Planned)?;
        if route.restamps {
            return Err(Error::Value(format!(
                "{}: the pass re-stamps its tables and folds nothing",
                route.config
            )));
        }
    }
    let mut due: Vec<(usize, usize)> = routes
        .iter()
        .enumerate()
        .filter(|(_, route)| route.kind == RouteKind::Segment)
        .filter_map(|(position, route)| {
            let prior = route.prior.as_ref().filter(|prior| fold_due(prior, cap))?;
            Some((prior.segments.len(), position))
        })
        .collect();
    due.sort_by_key(|(segments, position)| (std::cmp::Reverse(*segments), *position));
    for (_, position) in due {
        let route = &mut routes[position];
        let holds = claims.claim(&route.output(), counts)?;
        if holds
            || route
                .prior
                .as_ref()
                .is_some_and(|prior| fold_forced(prior, cap))
        {
            route.close();
            route.kind = RouteKind::Base;
            route.reason = Some(BaseReason::Fold);
            route.forced = !holds;
        }
    }
    Ok(())
}

/// `run_build._stage_head_file`: writes one configuration's head file, its payload's head line gzipped with no name and no time, under its staging name, which [`pack_config`] renames into place. A write that fails leaves no staging file.
pub fn stage_head_file(
    directory: &Path,
    config: &str,
    line: &[u8],
) -> Result<StagedHeadFile, Error> {
    let path = head_file_staging(directory, config);
    let file = create_staging(&path)?;
    let written = (|| {
        let mut stream = GzWriter::new(Counting::new(file), "")?;
        reached(Step::HeadFileStaging);
        stream.write_all(line)?;
        let counting = stream.finish()?;
        let file = FileId::of(&counting.file.metadata()?);
        Ok((counting, file))
    })();
    let (counting, file) = or_unstaged(&path, written.map_err(|error| Error::io(&path, error)))?;
    reached(Step::HeadFileStaged);
    Ok(StagedHeadFile {
        size: counting.size,
        sha256: hex(&counting.digest.finalize()),
        path,
        file,
    })
}

/// A payload's stream beside the count of the bytes read from it (`run_build._Counted`).
struct Counted<'r, R: BufRead> {
    source: &'r mut R,
    config: &'r str,
    received: u64,
}

impl<R: BufRead> Counted<'_, R> {
    fn refusal(&self, error: std::io::Error) -> Error {
        Error::Io {
            what: format!("the {} window payload", self.config),
            error,
        }
    }

    fn line(&mut self) -> Result<Vec<u8>, Error> {
        let mut line = Vec::new();
        let count = self
            .source
            .read_until(b'\n', &mut line)
            .map_err(|error| self.refusal(error))?;
        self.received += count as u64;
        Ok(line)
    }

    /// Whether the payload holds no more, a read that is interrupted tried again, as `copy` tries it and Python's reads do.
    fn ended(&mut self) -> Result<bool, Error> {
        loop {
            match self.source.fill_buf() {
                Ok(held) => return Ok(held.is_empty()),
                Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
                Err(error) => return Err(self.refusal(error)),
            }
        }
    }

    /// `run_build._copy_counting`: copies the rest of the payload into `stream` and returns the lines and bytes copied.
    fn copy(&mut self, stream: &mut PartStream) -> Result<(u64, u64), Error> {
        let (mut rows, mut size) = (0u64, 0u64);
        loop {
            let held = match self.source.fill_buf() {
                Ok(held) => held,
                Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(error) => return Err(self.refusal(error)),
            };
            if held.is_empty() {
                return Ok((rows, size));
            }
            stream.write(held)?;
            rows += held.iter().filter(|byte| **byte == b'\n').count() as u64;
            let count = held.len();
            size += count as u64;
            self.source.consume(count);
            self.received += count as u64;
        }
    }
}

/// What a payload's reader kept of it (`run_build.TakenWindows`): its head line, and how many bytes it received in all, which the driver holds to the count the kernel wrote before anything is committed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Taken {
    pub head: Vec<u8>,
    pub received: u64,
}

/// `run_build._pack_windows`: gzips a whole payload into a windows base, `name` in `route`'s directory: `head`, which the reader has already taken, then the column line, checked, and the rest, whose lines are the base's rows. The gzip header names no file, so two builds of one table write one base whatever its name.
fn pack_windows<R: BufRead>(
    source: &mut Counted<'_, R>,
    route: &Route,
    name: &str,
    head: &[u8],
    counts: &Counts,
) -> Result<(Part, FileId), Error> {
    write_part_file(&route.directory, name, Some(""), counts, |stream| {
        stream.write(head)?;
        let columns = source.line()?;
        if columns != WINDOWS_COLUMN_LINE {
            return Err(Error::Value(format!(
                "{name}: the payload's second line is not the window column line"
            )));
        }
        stream.write(&columns)?;
        let copied = source.copy(stream)?;
        route.check_prior()?;
        Ok(copied)
    })
}

/// `run_build._take_windows` for a stamped build: reads one configuration's payload to its end, stages its head line as the head file, and writes the rest as `route` says, a base, or a segment under its header when some row differs, each under its own name, which no head lists until [`pack_config`]. An empty payload, from a kernel that never opened its pipe, writes nothing. A route that is not [`RouteState::Planned`] is refused; one whose take fails, wherever it fails, is left [`RouteState::Failed`]. Refused before anything is staged are a pass whose head would carry a generation or a content this reader refuses and one whose prior head is not the head in place, which is looked at again once the rows are read. Returns the head line and the bytes received.
pub fn take_windows<R: BufRead>(
    payload: &mut R,
    route: &mut Route,
    counts: &Counts,
) -> Result<Taken, Error> {
    route.require(RouteState::Planned)?;
    // The route has failed until the take is whole, so a payload whose reader panics leaves it so too.
    route.state = RouteState::Failed;
    let taken = take_payload(payload, route, counts)?;
    route.state = RouteState::Taken;
    Ok(taken)
}

/// The body of [`take_windows`], over a route it has found planned.
fn take_payload<R: BufRead>(
    payload: &mut R,
    route: &mut Route,
    counts: &Counts,
) -> Result<Taken, Error> {
    let config = route.config.clone();
    let mut source = Counted {
        source: payload,
        config: &config,
        received: 0,
    };
    let head = source.line()?;
    if head.is_empty() {
        return Ok(Taken { head, received: 0 });
    }
    // Whether the pass writes a part, and the counts its head would then carry, are settled before anything is staged.
    let rows =
        !matches!((route.kind, &route.prior), (RouteKind::Segment, Some(_))) || !source.ended()?;
    route.counts_after(rows)?;
    let name = route.part_name()?;
    route.check_prior()?;
    route.staged = Some(stage_head_file(&route.directory, &route.config, &head)?);
    let written = match (route.kind, &route.prior) {
        (RouteKind::Segment, Some(_)) if !rows => None,
        (RouteKind::Segment, Some(prior)) => {
            let header = segment_header(
                &prior.output,
                prior.generation,
                prior.segments.len() + 1,
                MERGE_KEY,
            )?;
            Some(write_part_file(
                &route.directory,
                &name,
                None,
                counts,
                |stream| {
                    stream.write(&header)?;
                    let copied = source.copy(stream)?;
                    route.check_prior()?;
                    Ok(copied)
                },
            )?)
        }
        _ => Some(pack_windows(&mut source, route, &name, &head, counts)?),
    };
    if let Some((part, file)) = written {
        route.part = Some(part);
        route.part_file = Some(file);
    }
    Ok(Taken {
        head,
        received: source.received,
    })
}

/// The stamps `run_build._pack_config` commits a head under: the build's `inputs`, the kernel's `table_digest` over the table's own rows, and the head file's name, size and SHA-256. The size and the SHA-256 are `staged`'s, counted and hashed as this writer wrote the staged file, where `run_build._pack_config` stats and hashes the file again once it is renamed into place; they are the same, since [`pack_config`] refuses a staged file that is not the one this writer wrote.
pub fn stamps(
    inputs: &str,
    table_digest: &str,
    config: &str,
    staged: &StagedHeadFile,
) -> Map<String, Value> {
    let mut head_file = Map::new();
    head_file.insert("name".to_owned(), Value::from(head_file_name(config)));
    head_file.insert("size".to_owned(), Value::from(staged.size));
    head_file.insert("sha256".to_owned(), Value::from(staged.sha256.clone()));
    let mut stamps = Map::new();
    stamps.insert(INPUTS_STAMP.to_owned(), Value::from(inputs));
    stamps.insert(TABLE_DIGEST_STAMP.to_owned(), Value::from(table_digest));
    stamps.insert(HEAD_FILE_STAMP.to_owned(), Value::Object(head_file));
    stamps
}

/// `run_build._pack_config` for a stamped build: finishes one configuration's pass once the driver vouches for its payload, by renaming the head file its reader staged into place and committing the windows head over it and the part the reader wrote, as [`commit`] does. The head is made and staged whole, and the directory held to what the pass knows of it (the module docstring's "What a commit checks"), before the head file moves, so a head that cannot be made or written, or a file that is not the pass's, fails the commit with the previous head file and head still in place; its `head_file` stamp is of the bytes this writer staged ([`stamps`]). A base written because a head or a part did not read is counted as rewritten whole. It takes a route that is [`RouteState::Taken`] and leaves it [`RouteState::Committed`] from the moment the head is in place, whatever fails after it, and [`RouteState::Failed`] when the commit fails before that. Returns the head committed and the names the commit deleted.
pub fn pack_config(
    route: &mut Route,
    inputs: &str,
    table_digest: &str,
    counts: &Counts,
) -> Result<(Head, Vec<String>), Error> {
    route.require(RouteState::Taken)?;
    route.state = RouteState::Failed;
    let Some(staged) = route.staged.clone() else {
        return Err(Error::Value(format!(
            "{}: the pass staged no head file to commit",
            route.config
        )));
    };
    let committed = route.head(stamps(inputs, table_digest, &route.config, &staged))?;
    let text = committed.document()?;
    let head = StagedHead::new(&route.directory, &committed.output, &text)?;
    let head_file = windows_head_file(&route.directory, &route.config);
    let moved = route
        .check_prior()
        .and_then(|()| route.check_files(&committed, &staged))
        .and_then(|()| {
            std::fs::rename(&staged.path, &head_file).map_err(|error| Error::io(&head_file, error))
        });
    if let Err(error) = moved {
        head.withdraw();
        return Err(error);
    }
    // The staged head file is the route's, for `discard` to delete, until it is in place.
    route.staged = None;
    reached(Step::HeadFileRenamed);
    head.place()?;
    route.committed = Some(committed.clone());
    route.state = RouteState::Committed;
    if route.reason == Some(BaseReason::Unusable) {
        counts.note_rewritten(&route.output());
    }
    head.placed(counts);
    let removed = remove_unlisted_at(
        &route.directory,
        &committed.output,
        Some(&committed),
        Step::SupersededRemoved,
    )?;
    Ok((committed, removed))
}

/// The first half of `run_build._restamp_config`: stages `line`, one configuration's head file line re-stamped with this build's `inputs` ([`restamped_head_line`]), as the head file of a pass that reuses its tables, for [`pack_config`] to commit the windows head over as it does for a build whose rows all came out the same. It is the pass's take: it takes a route that is [`RouteState::Planned`] and leaves it [`RouteState::Taken`], or [`RouteState::Failed`] when the line cannot be written.
pub fn stage_restamp(route: &mut Route, line: &[u8]) -> Result<(), Error> {
    route.require(RouteState::Planned)?;
    route.state = RouteState::Failed;
    route.staged = Some(stage_head_file(&route.directory, &route.config, line)?);
    route.state = RouteState::Taken;
    Ok(())
}

#[cfg(test)]
#[allow(unused_imports)] // for `crate::table_build`'s tests
pub use tests::hook;

#[cfg(test)]
mod tests {
    //! The windows writer's tests.
    //!
    //! **Against the Python writer.** `tests/fixtures/make_windows_parts_fixtures.py` runs scripted passes through the Python writer and records what it leaves (its module docstring gives the fixture's form); [`sequence`] runs each script through this writer and holds every route, every byte count, every refusal, every deleted name, every head line, every file in the directory, the claim record and the counts lines to the record. What a fixture leaves out is what differs by design: the packed bytes of a part and a head file, so the `size` and `sha256` a head records for each ([`normalized`] replaces exactly those values), the figure of a part's `written` line, and the figure of a head's `changed` or `kept` line, since a head's length moves with the digits of the sizes it records. Those are held instead to the files themselves (every head's parts open under [`open_parts`] with their SHA-256, and every head file reads through [`read_head_line`]) and to this writer's own golden, `tests/golden/windows-parts/<sequence>.json`: each packed file's size and SHA-256 as this writer writes it, which `AMS_BLESS_GOLDEN=1` rewrites, so a change in the packed bytes, a `miniz_oxide` release's among them, shows as a diff.
    //!
    //! **Stopped writers.** [`hook`] is where the tests stop a writer at a [`Step`]: a stop panics out of the pass with no cleanup run, as a kill leaves the directory, and the tests then read the directory as a reader and as the next pass would.
    //!
    //! **The other direction.** `the_replay_the_environment_names` writes into a directory the environment names, for `engine/test_windows_parts.py`, which builds the mini fixture's tables with the Python writer, has this writer replay the same payloads, and then reads what it wrote with the Python readers and the kernel. With the variable unset the test does nothing.

    use std::io::Cursor;
    use std::panic::{AssertUnwindSafe, catch_unwind, resume_unwind};

    use serde_json::json;

    use super::*;

    /// [`Route::restamped`] over the parts as they are found here.
    fn restamped(config: &str, directory: &Path, prior: Head) -> Result<Route, Error> {
        let found = prior.parts().filter_map(|part| {
            let file = FileId::at(&directory.join(&part.name)).expect("reads")?;
            Some((part.name.clone(), file))
        });
        let found = found.collect();
        Route::restamped(config, directory, prior, &found)
    }

    pub mod hook {
        //! The call the tests make at each [`Step`] a writer on this thread reaches.

        use std::cell::RefCell;

        use super::Step;

        type Call = Box<dyn FnMut(Step)>;

        thread_local! {
            static HOOK: RefCell<Option<Call>> = const { RefCell::new(None) };
        }

        /// Runs the thread's call, if it has one, with the call taken out for as long as it runs, so a writer the call itself runs reaches its steps unobserved, and a call that panics is gone.
        pub fn reached(step: Step) {
            let taken = HOOK.with(|hook| hook.borrow_mut().take());
            if let Some(mut call) = taken {
                call(step);
                HOOK.with(|hook| {
                    let mut slot = hook.borrow_mut();
                    if slot.is_none() {
                        *slot = Some(call);
                    }
                });
            }
        }

        pub fn set(call: impl FnMut(Step) + 'static) {
            HOOK.with(|hook| *hook.borrow_mut() = Some(Box::new(call)));
        }

        pub fn clear() {
            HOOK.with(|hook| *hook.borrow_mut() = None);
        }
    }

    /// What a stopped writer panics with.
    struct Stopped;

    /// `run_build._restamp_config` whole: a pass that reuses its tables, staged and committed.
    fn restamp_config(
        route: &mut Route,
        line: &[u8],
        inputs: &str,
        table_digest: &str,
        counts: &Counts,
    ) -> Result<(Head, Vec<String>), Error> {
        stage_restamp(route, line)?;
        pack_config(route, inputs, table_digest, counts)
    }

    /// Keeps a stop out of the test output: the panic hook prints every panic but a [`Stopped`] one.
    fn quiet_stops() {
        static ONCE: std::sync::Once = std::sync::Once::new();
        ONCE.call_once(|| {
            let earlier = std::panic::take_hook();
            std::panic::set_hook(Box::new(move |panic| {
                if !panic.payload().is::<Stopped>() {
                    earlier(panic);
                }
            }));
        });
    }

    /// Runs `pass` with the writer stopped at the `at`-th step it reaches, counted from 0, and returns whether it was stopped.
    fn stopped_at(at: usize, pass: impl FnOnce()) -> bool {
        quiet_stops();
        let mut reached = 0;
        hook::set(move |_step| {
            if reached == at {
                std::panic::panic_any(Stopped);
            }
            reached += 1;
        });
        let outcome = catch_unwind(AssertUnwindSafe(pass));
        hook::clear();
        match outcome {
            Ok(()) => false,
            Err(panic) if panic.is::<Stopped>() => true,
            Err(panic) => resume_unwind(panic),
        }
    }

    /// The steps `pass` reaches, in order.
    fn steps_of(pass: impl FnOnce()) -> Vec<Step> {
        let steps = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
        let seen = steps.clone();
        hook::set(move |step| seen.borrow_mut().push(step));
        pass();
        hook::clear();
        steps.take()
    }

    fn crate_directory() -> &'static Path {
        Path::new(env!("CARGO_MANIFEST_DIR"))
    }

    fn scratch(name: &str) -> PathBuf {
        let directory = crate_directory()
            .join("target/test-scratch/windows-parts")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        directory
    }

    fn fixture(name: &str) -> Value {
        let path = crate_directory()
            .join("tests/fixtures/windows-parts")
            .join(name);
        let text = std::fs::read_to_string(&path).unwrap_or_else(|error| {
            panic!(
                "{}: {error}; make_windows_parts_fixtures.py writes it",
                path.display()
            )
        });
        let document: Value = serde_json::from_str(&text).expect("a fixture is JSON");
        assert_eq!(document["format"], "ams-windows-parts-fixture/1");
        document
    }

    fn text_of(value: &Value) -> &str {
        value
            .as_str()
            .unwrap_or_else(|| panic!("{value} is no string"))
    }

    fn count_of(value: &Value) -> u64 {
        value
            .as_u64()
            .unwrap_or_else(|| panic!("{value} is no count"))
    }

    fn sha256(bytes: &[u8]) -> String {
        hex(&sha2::Sha256::digest(bytes))
    }

    fn base64(text: &str) -> Vec<u8> {
        let mut bytes = Vec::new();
        let (mut held, mut bits) = (0u32, 0);
        for letter in text.bytes().filter(|letter| *letter != b'=') {
            let value = match letter {
                b'A'..=b'Z' => letter - b'A',
                b'a'..=b'z' => letter - b'a' + 26,
                b'0'..=b'9' => letter - b'0' + 52,
                b'+' => 62,
                b'/' => 63,
                other => panic!("{other} is no base64 letter"),
            };
            held = (held << 6) | u32::from(value);
            bits += 6;
            if bits >= 8 {
                bits -= 8;
                bytes.push((held >> bits) as u8);
                held &= (1 << bits) - 1;
            }
        }
        bytes
    }

    /// `normalized` in the fixture writer: a head's text with every `size` and `sha256` value replaced, the values that are of packed bytes.
    fn normalized(text: &str) -> String {
        let mut out = String::new();
        for line in text.split_inclusive('\n') {
            let body = line.strip_suffix('\n').unwrap_or(line);
            let opening = ["\"size\": ", "\"sha256\": "]
                .into_iter()
                .find(|key| body.trim_start_matches(' ').starts_with(key));
            match opening {
                Some(key) => {
                    let indent = body.len() - body.trim_start_matches(' ').len();
                    out.push_str(&body[..indent + key.len()]);
                    out.push_str("<packed>");
                    if body.ends_with(',') {
                        out.push(',');
                    }
                    if line.ends_with('\n') {
                        out.push('\n');
                    }
                }
                None => out.push_str(line),
            }
        }
        out
    }

    fn gunzip(raw: &[u8]) -> std::io::Result<Vec<u8>> {
        let mut unpacked = Vec::new();
        GzReader::new(raw).read_to_end(&mut unpacked)?;
        Ok(unpacked)
    }

    /// The header of the gzip member `raw` opens with, through its name when it has one, as the fixture writer's `_gzip_header` takes it.
    fn gzip_header(raw: &[u8]) -> Option<&[u8]> {
        if raw.len() < 10 || raw[..3] != [0x1f, 0x8b, 8] {
            return None;
        }
        match raw[3] {
            0 => Some(&raw[..10]),
            8 => raw[10..]
                .iter()
                .position(|byte| *byte == 0)
                .map(|end| &raw[..10 + end + 1]),
            _ => None,
        }
    }

    /// `describe` in the fixture writer: what a fixture records of one file.
    fn describe(path: &Path) -> Value {
        let raw = std::fs::read(path).expect("readable");
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .expect("a name");
        if name.ends_with(".head") {
            return json!({"kind": "head", "text": normalized(&String::from_utf8_lossy(&raw))});
        }
        if let Some(header) = gzip_header(&raw)
            && let Ok(unpacked) = gunzip(&raw)
        {
            return json!({"kind": "gzip", "header": hex(header), "size": unpacked.len(), "sha256": sha256(&unpacked)});
        }
        json!({"kind": "other", "size": raw.len(), "sha256": sha256(&raw)})
    }

    fn names(directory: &Path) -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(directory)
            .expect("listable")
            .map(|entry| {
                entry
                    .expect("listable")
                    .file_name()
                    .into_string()
                    .expect("a name")
            })
            .collect();
        names.sort();
        names
    }

    fn class_of(error: &Error) -> &'static str {
        match error {
            Error::Head(_) => "HeadError",
            Error::Value(_) => "ValueError",
            Error::Io { .. } => "OSError",
        }
    }

    /// Makes one `before` change of a fixture, as the fixture writer's `apply` makes it.
    fn apply(change: &Value, tables: &Path, cycle: &Path, run: Option<&str>, counts: &Counts) {
        let at = |key: &str| tables.join(text_of(&change[key]));
        match text_of(&change["op"]) {
            "write" => {
                std::fs::write(at("name"), base64(text_of(&change["base64"]))).expect("writable");
            }
            "corrupt" => {
                let path = at("name");
                let mut raw = std::fs::read(&path).expect("readable");
                match text_of(&change["how"]) {
                    "delete" => return std::fs::remove_file(&path).expect("removable"),
                    "flip" => *raw.last_mut().expect("a byte") ^= 1,
                    "truncate" => raw.truncate(raw.len() - 1),
                    "append" => raw.push(0),
                    "retime" => raw[4] ^= 1,
                    other => panic!("no corruption {other}"),
                }
                std::fs::write(&path, raw).expect("writable");
            }
            "replace_part" => {
                let data = base64(text_of(&change["base64"]));
                std::fs::write(at("name"), &data).expect("writable");
                let path = windows_head_path(tables, text_of(&change["config"]));
                let mut document: Value =
                    serde_json::from_slice(&std::fs::read(&path).expect("readable"))
                        .expect("a head");
                let name = &change["name"];
                let mut patched = 0;
                let mut patch = |part: &mut Value| {
                    if part["name"] == *name {
                        part["size"] = json!(data.len());
                        part["sha256"] = json!(sha256(&data));
                        patched += 1;
                    }
                };
                patch(&mut document["base"]);
                for part in document["segments"].as_array_mut().expect("segments") {
                    patch(part);
                }
                assert_eq!(patched, 1, "{name} is one part of its head");
                std::fs::write(&path, document.to_string()).expect("writable");
            }
            "head_text" => {
                let path = windows_head_path(tables, text_of(&change["config"]));
                std::fs::write(path, text_of(&change["text"])).expect("writable");
            }
            "claim" => {
                let holds = FoldClaims::new(cycle, run)
                    .claim(text_of(&change["output"]), counts)
                    .expect("claimable");
                assert_eq!(json!(holds), change["holds"], "{change}");
            }
            other => panic!("no change {other}"),
        }
    }

    /// The counts file read a phase at a time, as the fixture writer's `_CountsReader` reads it: a line keeps its figure only where it is no packed size and no head's length.
    struct CountsReader {
        path: PathBuf,
        at: usize,
        phases: Vec<Value>,
    }

    impl CountsReader {
        fn new(path: &Path) -> Self {
            Self {
                path: path.to_owned(),
                at: std::fs::read(path).expect("readable").len(),
                phases: Vec::new(),
            }
        }

        fn phase(&mut self, name: &str) {
            let raw = std::fs::read(&self.path).expect("readable");
            let lines: Vec<String> = String::from_utf8_lossy(&raw[self.at..])
                .lines()
                .map(|line| {
                    let outcome = line.split('\t').next().unwrap_or(line);
                    if outcome == "rewritten" || name == "plan" || name == "before" {
                        line.to_owned()
                    } else {
                        outcome.to_owned()
                    }
                })
                .collect();
            self.at = raw.len();
            if !lines.is_empty() {
                self.phases.push(json!({"phase": name, "lines": lines}));
            }
        }
    }

    /// Holds this writer's packed bytes to its own golden, or rewrites the golden under `AMS_BLESS_GOLDEN`.
    fn hold_packed(name: &str, packed: &BTreeMap<String, Value>) {
        let path = crate_directory()
            .join("tests/golden/windows-parts")
            .join(format!("{name}.json"));
        let text = serde_json::to_string_pretty(packed).expect("JSON") + "\n";
        if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
            std::fs::create_dir_all(path.parent().expect("a parent")).expect("makeable");
            std::fs::write(&path, text).expect("writable");
            return;
        }
        let held = std::fs::read_to_string(&path).unwrap_or_else(|error| {
            panic!("{}: {error}; AMS_BLESS_GOLDEN=1 writes it", path.display())
        });
        assert_eq!(
            held, text,
            "{name}: the packed bytes are not the golden's; AMS_BLESS_GOLDEN=1 rewrites it"
        );
    }

    /// Runs one fixture's passes through this writer and holds each to what the Python writer did, as the module docstring says.
    fn sequence(name: &str) {
        let document = fixture(&format!("{name}.json"));
        let directory = scratch(name);
        let (tables, cycle, counts_path) = (
            directory.join("tables"),
            directory.join("cycle"),
            directory.join("counts"),
        );
        std::fs::create_dir_all(&tables).expect("makeable");
        std::fs::write(&counts_path, b"").expect("writable");
        let counts = Counts::at(&counts_path);
        let cap = usize::try_from(count_of(&document["cap"])).expect("a cap");
        let configs: Vec<&str> = document["configs"]
            .as_array()
            .expect("configurations")
            .iter()
            .map(text_of)
            .collect();
        let mut packed: BTreeMap<String, Value> = BTreeMap::new();
        let mut packed_before: BTreeMap<String, Value> = BTreeMap::new();
        for (number, pass) in document["passes"]
            .as_array()
            .expect("passes")
            .iter()
            .enumerate()
        {
            let label = format!("{name}, pass {number} ({})", text_of(&pass["label"]));
            let run = pass["run"].as_str();
            let expect = &pass["expect"];
            let entries = pass["configs"].as_array().expect("entries");
            let mut reader = CountsReader::new(&counts_path);
            for change in pass["before"].as_array().expect("changes") {
                apply(change, &tables, &cycle, run, &counts);
            }
            reader.phase("before");
            let mut removed: BTreeMap<&str, Vec<String>> =
                configs.iter().map(|config| (*config, Vec::new())).collect();
            if text_of(&pass["kind"]) == "restamp" {
                for (entry, config) in entries.iter().zip(&configs) {
                    let inputs = text_of(&entry["inputs"]);
                    let (head, line) = read_head_line(&tables, config).expect("a head line");
                    let stamped = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
                    let digest = text_of(&head.stamps[TABLE_DIGEST_STAMP]).to_owned();
                    assert_eq!(json!(digest), entry["digest"], "{label}");
                    let line =
                        restamped_head_line(&line, config, &stamped, inputs).expect("a line");
                    let mut route = restamped(config, &tables, head).expect("a route");
                    let (_, gone) = restamp_config(&mut route, &line, inputs, &digest, &counts)
                        .expect("committed");
                    removed.insert(config, gone);
                    reader.phase(&format!("commit:{config}"));
                }
            } else {
                let mut claims = FoldClaims::new(&cycle, run);
                let mut routes: Vec<Route> = configs
                    .iter()
                    .map(|config| route_of(&tables, config).expect("a route"))
                    .collect();
                claim_folds(&mut routes, &mut claims, cap, &counts).expect("claimed");
                reader.phase("plan");
                let found: Vec<Value> = routes
                    .iter()
                    .map(|route| {
                        json!({
                            "config": route.config,
                            "route": route.kind.name(),
                            "reason": route.reason.map_or("", BaseReason::name),
                            "forced": route.forced,
                        })
                    })
                    .collect();
                assert_eq!(json!(found), expect["routes"], "{label}");
                let mut taken = Vec::new();
                for (entry, route) in entries.iter().zip(&mut routes) {
                    let config = route.config.clone();
                    let payload = text_of(
                        &entry[if route.kind == RouteKind::Base {
                            "whole"
                        } else {
                            "delta"
                        }],
                    );
                    let outcome =
                        take_windows(&mut Cursor::new(payload.as_bytes()), route, &counts);
                    reader.phase(&format!("take:{config}"));
                    match outcome {
                        Ok(kept) => {
                            assert_eq!(
                                kept.head,
                                payload
                                    .split_inclusive('\n')
                                    .next()
                                    .unwrap_or("")
                                    .as_bytes(),
                                "{label}"
                            );
                            taken.push(json!({"config": config, "received": kept.received}));
                        }
                        Err(error) => {
                            taken.push(json!({"config": config, "class": class_of(&error), "message": error.to_string()}));
                            break;
                        }
                    }
                }
                assert_eq!(json!(taken), expect["taken"], "{label}");
                if pass["abort"] == json!(true) {
                    for route in &mut routes {
                        route.discard().expect("discarded");
                    }
                } else {
                    for ((entry, route), config) in entries.iter().zip(&mut routes).zip(&configs) {
                        let (head, gone) = pack_config(
                            route,
                            text_of(&entry["inputs"]),
                            text_of(&entry["digest"]),
                            &counts,
                        )
                        .expect("committed");
                        assert_eq!(
                            read_head(&tables, &head.output).expect("a head"),
                            Some(head)
                        );
                        removed.insert(config, gone);
                        reader.phase(&format!("commit:{config}"));
                        route.close();
                    }
                }
            }
            assert_eq!(json!(removed), expect["removed"], "{label}");
            let mut head_lines = BTreeMap::new();
            for config in &configs {
                if windows_head_path(&tables, config).exists() {
                    let (head, line) = read_head_line(&tables, config).expect("a head line");
                    head_lines.insert(*config, String::from_utf8(line).expect("text"));
                    // What a fixture leaves out is true of the files: every part is the size and the SHA-256 its head records.
                    open_parts(&tables, &head, true)
                        .expect("every part is the one its head records");
                }
            }
            assert_eq!(json!(head_lines), expect["head_lines"], "{label}");
            let found = names(&tables);
            let expected: Vec<&String> =
                expect["files"].as_object().expect("files").keys().collect();
            assert_eq!(found.iter().collect::<Vec<_>>(), expected, "{label}");
            let mut packed_now = BTreeMap::new();
            for file in &found {
                let described = describe(&tables.join(file));
                assert_eq!(described, expect["files"][file], "{label}: {file}");
                if described["kind"] == "gzip" {
                    let raw = std::fs::read(tables.join(file)).expect("readable");
                    packed_now.insert(
                        file.clone(),
                        json!({"size": raw.len(), "sha256": sha256(&raw)}),
                    );
                }
            }
            for (file, record) in &packed_now {
                if packed_before.get(file) != Some(record) {
                    packed.insert(format!("pass {number:02}: {file}"), record.clone());
                }
            }
            packed_before = packed_now;
            let claim = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).ok();
            assert_eq!(json!(claim), expect["claim"], "{label}");
            assert_eq!(json!(reader.phases), expect["counts"], "{label}");
        }
        hold_packed(name, &packed);
    }

    #[test]
    fn a_first_build_and_a_head_alone_are_the_python_writer_s() {
        sequence("first-build");
    }

    #[test]
    fn segments_are_the_python_writer_s() {
        sequence("segments");
    }

    #[test]
    fn a_fold_when_due_is_the_python_writer_s() {
        sequence("fold-due");
    }

    #[test]
    fn a_fold_at_its_overrun_is_the_python_writer_s() {
        sequence("overrun");
    }

    #[test]
    fn a_part_or_a_head_that_does_not_read_routes_as_the_python_writer_routes_it() {
        sequence("unusable");
    }

    #[test]
    fn what_a_failed_pass_left_is_removed_as_the_python_writer_removes_it() {
        sequence("leftovers");
    }

    #[test]
    fn a_re_stamp_is_the_python_writer_s() {
        sequence("restamp");
    }

    #[test]
    fn a_pass_given_up_leaves_what_the_python_writer_leaves() {
        sequence("given-up");
    }

    #[test]
    fn the_configuration_with_the_most_segments_folds_as_the_python_writer_folds_it() {
        sequence("most-segments");
    }

    /// Every fixture the writer wrote is run by a test above, so a sequence added there cannot go unread here.
    #[test]
    fn every_sequence_has_its_test() {
        let mut found = names(&crate_directory().join("tests/fixtures/windows-parts"));
        found.sort();
        assert_eq!(
            found,
            [
                "first-build.json",
                "fold-due.json",
                "given-up.json",
                "leftovers.json",
                "most-segments.json",
                "overrun.json",
                "refusals.json",
                "restamp.json",
                "segments.json",
                "unusable.json",
            ]
        );
    }

    /// The constants, the names and the texts are the Python modules'.
    #[test]
    fn the_constants_and_the_names_are_the_python_modules() {
        let document = fixture("refusals.json");
        let constants = &document["constants"];
        assert_eq!(
            *constants,
            json!({
                "HEAD_FORMAT": HEAD_FORMAT,
                "SEGMENT_FORMAT": SEGMENT_FORMAT,
                "MERGE_KEY": MERGE_KEY,
                "SEGMENT_CAP": SEGMENT_CAP,
                "FOLD_OVERRUN": FOLD_OVERRUN,
                "CYCLE_RUN_ENV": CYCLE_RUN_ENV,
                "OUTPUT_COUNTS_ENV": OUTPUT_COUNTS_ENV,
                "STAGING_SUFFIX": STAGING_SUFFIX,
                "FOLD_CLAIM_NAME": FOLD_CLAIM_NAME,
                "WINDOWS_FORMAT": WINDOWS_FORMAT,
                "WINDOWS_COLUMNS": WINDOWS_COLUMNS,
                "WINDOWS_COLUMN_LINE": String::from_utf8_lossy(WINDOWS_COLUMN_LINE),
                "WINDOWS_MARKER": String::from_utf8_lossy(WINDOWS_MARKER),
                "INPUTS_STAMP": INPUTS_STAMP,
                "TABLE_DIGEST_STAMP": TABLE_DIGEST_STAMP,
                "HEAD_FILE_STAMP": HEAD_FILE_STAMP,
                "HEAD_FILE_STAGING_SUFFIX": HEAD_FILE_STAGING_SUFFIX,
                "outcomes": [Outcome::Changed.name(), Outcome::Written.name(), Outcome::Kept.name(), "rewritten"],
                "routes": [RouteKind::Segment.name(), RouteKind::Base.name()],
            })
        );
        assert_eq!(
            WINDOWS_MARKER,
            format!("# {WINDOWS_FORMAT}\t").as_bytes(),
            "the marker is the format's"
        );
        assert_eq!(
            WINDOWS_COLUMN_LINE,
            (WINDOWS_COLUMNS.join("\t") + "\n").as_bytes(),
            "the column line is the columns'"
        );
        let directory = Path::new("tables");
        let name_of = |path: PathBuf| {
            path.file_name()
                .expect("a name")
                .to_str()
                .expect("text")
                .to_owned()
        };
        for case in document["names"].as_array().expect("names") {
            let config = text_of(&case["config"]);
            let generation = count_of(&case["generation"]);
            let number = usize::try_from(count_of(&case["number"])).expect("a number");
            let output = windows_output(config);
            assert_eq!(json!(output), case["output"]);
            assert_eq!(json!(head_name(&output)), case["head"]);
            assert_eq!(json!(name_of(head_path(directory, &output))), case["head"]);
            assert_eq!(
                json!(name_of(windows_head_path(directory, config))),
                case["head"]
            );
            assert_eq!(json!(base_name(&output, generation)), case["base"]);
            assert_eq!(
                json!(segment_name(&output, generation, number)),
                case["segment"]
            );
            assert_eq!(
                json!(name_of(windows_head_file(directory, config))),
                case["head_file"]
            );
            assert_eq!(
                json!(name_of(head_file_staging(directory, config))),
                case["head_file_staging"]
            );
            let header = segment_header(&output, generation, number, MERGE_KEY).expect("a header");
            assert_eq!(
                json!(String::from_utf8(header.clone()).expect("text")),
                case["segment_header"]
            );
            check_segment_header(&header, &output, generation, number, MERGE_KEY)
                .expect("a segment's own header passes its check");
            assert_eq!(
                json!(claim_text(text_of(&case["run"]), &output)),
                case["claim"]
            );
        }
    }

    /// What a case of the refusals fixture expects of `answer`: the value it records, or a refusal of its class with its message, whole or, where the message ends in a parser's own words, up to them.
    fn hold_answer(case: &Value, answer: Result<Value, Error>) {
        let label = &case["label"];
        match answer {
            Ok(value) => assert_eq!(value, case["value"], "{label}"),
            Err(error) => {
                assert_eq!(json!(class_of(&error)), case["class"], "{label}: {error}");
                let message = text_of(&case["message"]);
                if case["prefix"] == json!(true) {
                    assert!(error.to_string().starts_with(message), "{label}: {error}");
                } else {
                    assert_eq!(error.to_string(), message, "{label}");
                }
            }
        }
    }

    /// The readers refuse what the Python readers refuse, in their words, and take what they take.
    #[test]
    fn the_refusals_are_the_python_readers() {
        let document = fixture("refusals.json");
        let cases = |key: &str| document[key].as_array().expect("cases").clone();
        for case in cases("parse_head") {
            let answer = parse_head(text_of(&case["raw"]).as_bytes(), text_of(&case["output"]))
                .and_then(|head| Ok(json!(normalized(&head.document()?))));
            hold_answer(&case, answer);
        }
        for case in cases("check_segment_header") {
            let answer = check_segment_header(
                text_of(&case["line"]).as_bytes(),
                text_of(&case["output"]),
                count_of(&case["generation"]),
                usize::try_from(count_of(&case["number"])).expect("a number"),
                text_of(&case["merge"]),
            )
            .map(|()| Value::Null);
            hold_answer(&case, answer);
        }
        for case in cases("restamped_head_line") {
            let answer = restamped_head_line(
                text_of(&case["line"]).as_bytes(),
                text_of(&case["config"]),
                text_of(&case["stamped"]),
                text_of(&case["inputs"]),
            )
            .map(|line| json!(String::from_utf8(line).expect("text")));
            hold_answer(&case, answer);
        }
        for case in cases("check_windows_header") {
            let text = match case["filler"].as_object() {
                Some(filler) => format!(
                    "{}{}{}",
                    text_of(&filler["before"]),
                    text_of(&filler["letter"])
                        .repeat(usize::try_from(count_of(&filler["count"])).expect("a count")),
                    text_of(&filler["after"])
                ),
                None => text_of(&case["text"]).to_owned(),
            };
            assert_eq!(
                json!(sha256(text.as_bytes())),
                case["sha256"],
                "{}",
                case["label"]
            );
            // A reader of a few bytes a read, so a line is skipped across many of them.
            let mut stream = BufReader::with_capacity(7, text.as_bytes());
            let answer = check_windows_header(&mut stream, text_of(&case["name"])).map(|()| {
                let mut rest = String::new();
                stream.read_to_string(&mut rest).expect("text");
                json!(rest)
            });
            hold_answer(&case, answer);
        }
        for case in cases("stricter") {
            let refusal = parse_head(text_of(&case["raw"]).as_bytes(), "rows.tsv.gz")
                .expect_err("this reader refuses it");
            assert!(matches!(refusal, Error::Head(_)), "{}", case["label"]);
            assert!(
                refusal.to_string().contains(text_of(&case["refusal"])),
                "{}: {refusal}",
                case["label"]
            );
        }
    }

    fn part(name: String, rows_bytes: u64) -> Part {
        Part {
            name,
            size: 1,
            sha256: String::new(),
            rows: 1,
            rows_bytes,
        }
    }

    /// The fold is due, and forced, where `row_delta.fold_due` and `fold_forced` say it is.
    #[test]
    fn the_fold_is_due_where_the_python_says() {
        let document = fixture("refusals.json");
        let output = "rows.tsv.gz";
        for case in document["fold"].as_array().expect("cases") {
            let segments = usize::try_from(count_of(&case["segments"])).expect("a count");
            let head = Head {
                output: output.to_owned(),
                generation: 2,
                content: 5,
                stamps: Map::new(),
                base: part(base_name(output, 2), count_of(&case["base_rows_bytes"])),
                segments: (1..=segments)
                    .map(|number| {
                        part(
                            segment_name(output, 2, number),
                            count_of(&case["segment_rows_bytes"]),
                        )
                    })
                    .collect(),
                merge: MERGE_KEY.to_owned(),
            };
            let cap = case["cap"]
                .as_u64()
                .map_or(SEGMENT_CAP, |cap| usize::try_from(cap).expect("a cap"));
            assert_eq!(json!(fold_due(&head, cap)), case["due"], "{case}");
            assert_eq!(json!(fold_forced(&head, cap)), case["forced"], "{case}");
            assert_eq!(
                head.segment_rows_bytes(),
                count_of(&case["segment_rows_bytes"]) * segments as u64
            );
        }
    }

    /// A table as the tests here write one: each key's outcome.
    type Table = BTreeMap<u32, &'static str>;

    fn table(keys: std::ops::Range<u32>, outcome: &'static str) -> Table {
        keys.map(|key| (key, outcome)).collect()
    }

    fn key(number: u32) -> String {
        format!("qs{number:03}\t#EDGE\tqsIt\t-\t-\t-")
    }

    fn head_line(config: &str, inputs: &str, rows: &Table) -> Vec<u8> {
        format!(
            "# ams-windows/3\t{{\"config\":\"{config}\",\"inputs\":\"{inputs}\",\"cells\":[],\"rows\":{}}}\n",
            rows.len()
        )
        .into_bytes()
    }

    /// The payload the kernel writes for a base: the head line, the column line and every row in key order.
    fn whole(config: &str, inputs: &str, rows: &Table) -> Vec<u8> {
        let mut payload = head_line(config, inputs, rows);
        payload.extend_from_slice(WINDOWS_COLUMN_LINE);
        for (number, outcome) in rows {
            payload.extend_from_slice(format!("{}\tout.{outcome}\n", key(*number)).as_bytes());
        }
        payload
    }

    fn rows_of(rows: &Table) -> BTreeMap<String, String> {
        rows.iter()
            .map(|(number, outcome)| (key(*number), format!("out.{outcome}")))
            .collect()
    }

    /// What a reader finds of one configuration: the stamp its head carries, and its rows, the base's merged by key with every segment's, each part held to its head's size and SHA-256 and each segment to its header. `None` with no head. It panics where a reader would refuse: a head that does not parse, or a head that lists a part that is missing, cut short or another's.
    fn observed(directory: &Path, config: &str) -> Option<(String, BTreeMap<String, String>)> {
        let output = windows_output(config);
        let head = read_head(directory, &output).expect("a head that parses")?;
        let opened = open_parts(directory, &head, true).expect("a head lists only whole parts");
        let mut rows = BTreeMap::new();
        for (number, handle) in opened.handles.iter().enumerate() {
            let mut text = String::new();
            GzReader::new(handle)
                .read_to_string(&mut text)
                .expect("a part unpacks");
            let mut lines = text.split_inclusive('\n');
            if number == 0 {
                assert!(
                    lines
                        .next()
                        .expect("a head line")
                        .starts_with("# ams-windows/3\t")
                );
                assert_eq!(
                    lines.next().expect("a column line").as_bytes(),
                    WINDOWS_COLUMN_LINE
                );
                for line in lines {
                    let (key, outcome) = line
                        .trim_end_matches('\n')
                        .rsplit_once('\t')
                        .expect("a row");
                    rows.insert(key.to_owned(), outcome.to_owned());
                }
            } else {
                let header = lines.next().expect("a header line");
                check_segment_header(
                    header.as_bytes(),
                    &output,
                    head.generation,
                    number,
                    MERGE_KEY,
                )
                .expect("a segment's header names its place");
                for line in lines {
                    let line = line.trim_end_matches('\n');
                    if let Some(key) = line.strip_prefix("-\t") {
                        rows.remove(key);
                    } else {
                        let row = line.strip_prefix("+\t").expect("an upsert or a tombstone");
                        let (key, outcome) = row.rsplit_once('\t').expect("a row");
                        rows.insert(key.to_owned(), outcome.to_owned());
                    }
                }
            }
        }
        let stamp = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
        Some((stamp, rows))
    }

    const CONFIG: &str = "default";

    /// The cycle's run a pass is a process of, or none outside a cycle.
    type Run = Option<&'static str>;

    /// The payload the kernel writes for `route` toward `rows`: the whole table for a base, and for a segment the rows that differ from the ones on disk.
    fn payload_for(route: &Route, directory: &Path, inputs: &str, rows: &Table) -> Vec<u8> {
        if route.kind == RouteKind::Base {
            return whole(CONFIG, inputs, rows);
        }
        let held = observed(directory, CONFIG).expect("a prior head").1;
        let mut payload = head_line(CONFIG, inputs, rows);
        let target = rows_of(rows);
        let keys: std::collections::BTreeSet<&String> = held.keys().chain(target.keys()).collect();
        for key in keys {
            match target.get(key) {
                None => payload.extend_from_slice(format!("-\t{key}\n").as_bytes()),
                Some(outcome) if held.get(key) != Some(outcome) => {
                    payload.extend_from_slice(format!("+\t{key}\t{outcome}\n").as_bytes());
                }
                Some(_) => {}
            }
        }
        payload
    }

    /// One configuration's route for a pass under `run`, its fold claimed if it is due.
    fn planned(directory: &Path, run: Run) -> Route {
        let mut routes = vec![route_of(directory, CONFIG).expect("a route")];
        let mut claims = FoldClaims::new(&directory.join("cycle"), run);
        claim_folds(&mut routes, &mut claims, SEGMENT_CAP, &Counts::default()).expect("claimed");
        routes.remove(0)
    }

    fn digest_of(rows: &Table) -> String {
        format!("digest of {}", rows.len())
    }

    /// One uninterrupted or stopped pass of one configuration toward `rows` under `inputs`, as a driver runs it: the route, the fold's claim, the payload the kernel writes for that route over the rows on disk, and the commit.
    fn build_pass(directory: &Path, inputs: &str, rows: &Table, run: Run) {
        let counts = Counts::default();
        let mut route = planned(directory, run);
        let payload = payload_for(&route, directory, inputs, rows);
        take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
        pack_config(&mut route, inputs, &digest_of(rows), &counts).expect("committed");
    }

    /// One pass given up once its payload is read, as a driver gives up a pass whose kernel failed: the route, the payload, and the discard.
    fn given_up_pass(directory: &Path, inputs: &str, rows: &Table, run: Run) {
        let mut route = planned(directory, run);
        let payload = payload_for(&route, directory, inputs, rows);
        take_windows(&mut Cursor::new(payload), &mut route, &Counts::default()).expect("taken");
        assert!(route.part.is_some() && route.staged.is_some());
        route.discard().expect("discarded");
    }

    /// One re-stamp of one configuration, as a pass that reuses its tables runs it; false when the head line does not read, where a driver runs the kernel instead.
    fn restamp_pass(directory: &Path, inputs: &str) -> bool {
        let Ok((head, line)) = read_head_line(directory, CONFIG) else {
            return false;
        };
        let stamped = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
        let digest = text_of(&head.stamps[TABLE_DIGEST_STAMP]).to_owned();
        let line = restamped_head_line(&line, CONFIG, &stamped, inputs).expect("a line");
        let mut route = restamped(CONFIG, directory, head).expect("a route");
        restamp_config(&mut route, &line, inputs, &digest, &Counts::default()).expect("committed");
        true
    }

    /// A pass the stop tests take a writer through: how the directory is prepared, the pass itself, the rows and the stamp it ends at, the run the stopped pass is a process of, and the runs the pass after it is tried under, each in a directory of its own.
    struct Scenario {
        name: &'static str,
        prepare: fn(&Path),
        pass: fn(&Path, Run),
        rows: Table,
        inputs: &'static str,
        run: Run,
        next: &'static [Run],
    }

    fn grown() -> Table {
        let mut rows = table(0..9, "a");
        rows.insert(3, "c");
        rows.remove(&5);
        rows.insert(12, "c");
        rows
    }

    /// A segment of six rows over a base of three, so the fold is due.
    fn fold_due_tables(directory: &Path) {
        build_pass(directory, "fp-0", &table(0..3, "a"), None);
        build_pass(directory, "fp-1", &table(0..9, "a"), None);
    }

    fn scenarios() -> Vec<Scenario> {
        vec![
            Scenario {
                name: "first",
                prepare: |_| {},
                pass: |directory, run| build_pass(directory, "fp-2", &table(0..9, "a"), run),
                rows: table(0..9, "a"),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                name: "segment",
                prepare: |directory| {
                    build_pass(directory, "fp-1", &table(0..9, "a"), None);
                    // What a killed pass leaves, which this one removes before it writes: two staging files and two parts no head lists.
                    let output = windows_output(CONFIG);
                    for stray in [
                        format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1)),
                        format!("{}{STAGING_SUFFIX}", head_name(&output)),
                        segment_name(&output, 0, 4),
                        base_name(&output, 3),
                    ] {
                        std::fs::write(directory.join(stray), b"left by a killed pass")
                            .expect("writable");
                    }
                },
                pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
                rows: grown(),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                name: "head-alone",
                prepare: |directory| build_pass(directory, "fp-1", &table(0..9, "a"), None),
                pass: |directory, run| build_pass(directory, "fp-2", &table(0..9, "a"), run),
                rows: table(0..9, "a"),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                name: "fold",
                prepare: fold_due_tables,
                pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
                rows: grown(),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                // The fold under a cycle's run, whose claim is files in the cycle's directory: the pass after a stop is a process of the same run, or of the next.
                name: "fold-under-a-run",
                prepare: fold_due_tables,
                pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
                rows: grown(),
                inputs: "fp-2",
                run: Some("run-1"),
                next: &[Some("run-1"), Some("run-2")],
            },
            Scenario {
                name: "unusable",
                prepare: |directory| {
                    let mut rows = table(0..9, "a");
                    build_pass(directory, "fp-0", &rows, None);
                    rows.insert(3, "b");
                    build_pass(directory, "fp-1", &rows, None);
                },
                pass: |directory, run| {
                    // The segment is not the one its head records by the time the pass looks.
                    let segment = directory.join(segment_name(&windows_output(CONFIG), 0, 1));
                    if segment.exists() {
                        std::fs::write(&segment, b"damaged").expect("writable");
                    }
                    build_pass(directory, "fp-2", &grown(), run);
                },
                rows: grown(),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                name: "restamp",
                prepare: |directory| {
                    build_pass(directory, "fp-0", &table(0..9, "a"), None);
                    build_pass(directory, "fp-1", &grown(), None);
                },
                pass: |directory, run| {
                    if !restamp_pass(directory, "fp-2") {
                        build_pass(directory, "fp-2", &grown(), run);
                    }
                },
                rows: grown(),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
            Scenario {
                // A pass given up after its segment is written, whose discard deletes the staged head file and the segment, and then the pass again.
                name: "given-up",
                prepare: |directory| build_pass(directory, "fp-1", &table(0..9, "a"), None),
                pass: |directory, run| {
                    given_up_pass(directory, "fp-x", &table(0..4, "z"), run);
                    build_pass(directory, "fp-2", &grown(), run);
                },
                rows: grown(),
                inputs: "fp-2",
                run: None,
                next: &[None],
            },
        ]
    }

    /// A writer stopped between any two changes of a pass leaves a head that lists only whole parts, the previous one with its rows or the new one with its own, never a mixture; the head file reads as the one of the head in place but between its own rename and the head's, where it is refused as never committed; and the next pass, of the same run or of another, ends where an uninterrupted one does, leaves nothing else in the directory, and, where it folds under a run, leaves the claim record naming that run's holder.
    #[test]
    fn a_writer_stopped_at_any_step_leaves_the_previous_generation_or_the_new_one() {
        let mut stops = 0;
        for scenario in scenarios() {
            let name = scenario.name;
            let reference = scratch(&format!("stop-{name}-reference"));
            (scenario.prepare)(&reference);
            let previous = observed(&reference, CONFIG);
            let previous_line = read_head_line(&reference, CONFIG)
                .ok()
                .map(|(_, line)| line);
            let steps = steps_of(|| (scenario.pass)(&reference, scenario.run));
            let finished = observed(&reference, CONFIG).expect("a committed head");
            assert_eq!(
                finished,
                (scenario.inputs.to_owned(), rows_of(&scenario.rows)),
                "{name}"
            );
            let finished_line = read_head_line(&reference, CONFIG).expect("a head line").1;
            assert_eq!(
                finished_line,
                head_line(CONFIG, scenario.inputs, &scenario.rows),
                "{name}"
            );
            let left: Vec<String> = names(&reference)
                .into_iter()
                .filter(|file| file != "cycle")
                .collect();
            let committed = steps
                .iter()
                .position(|step| *step == Step::HeadRenamed)
                .unwrap_or_else(|| panic!("{name} reaches its commit point: {steps:?}"));
            let head_file_moved = steps
                .iter()
                .position(|step| *step == Step::HeadFileRenamed)
                .expect("the head file is renamed before the head");
            assert_eq!(
                head_file_moved + 1,
                committed,
                "{name}: the two renames follow each other: {steps:?}"
            );
            assert!(
                steps[..committed]
                    .iter()
                    .all(|step| *step != Step::SupersededRemoved),
                "{name}: nothing a head lists is deleted before the head that replaces it is in place"
            );
            for (at, step) in steps.iter().enumerate() {
                for (turn, next) in scenario.next.iter().enumerate() {
                    let label =
                        format!("{name}, stopped at step {at} ({step:?}), then a pass of {next:?}");
                    let directory = scratch(&format!("stop-{name}-{at}-{turn}"));
                    (scenario.prepare)(&directory);
                    assert!(
                        stopped_at(at, || (scenario.pass)(&directory, scenario.run)),
                        "{label}"
                    );
                    stops += 1;
                    // A reader of the rows finds one generation whole.
                    if at >= committed {
                        assert_eq!(
                            observed(&directory, CONFIG).as_ref(),
                            Some(&finished),
                            "{label}"
                        );
                    } else if name == "unusable" {
                        // Before the commit the head in place is the previous one, which lists the segment the scenario damaged: a reader refuses that part, as it does with no writer at all, and the writer has changed nothing a head lists.
                        let head = windows_head(&directory, CONFIG).expect("the previous head");
                        assert_eq!(text_of(&head.stamps[INPUTS_STAMP]), "fp-1", "{label}");
                        let refused =
                            open_parts(&directory, &head, false).expect_err("a damaged segment");
                        assert!(matches!(refused, Error::Head(_)), "{label}: {refused}");
                        assert_eq!(
                            file_sha256(&directory.join(&head.base.name)).expect("a base"),
                            head.base.sha256,
                            "{label}"
                        );
                    } else {
                        assert_eq!(observed(&directory, CONFIG), previous, "{label}");
                    }
                    // A reader of the head file finds the one its head records, or refuses it in the one window.
                    let line = read_head_line(&directory, CONFIG);
                    if at >= committed {
                        assert_eq!(line.expect("a head line").1, finished_line, "{label}");
                    } else if at >= head_file_moved {
                        let refusal = line.expect_err("a head file its head does not record");
                        if previous.is_some() {
                            assert!(matches!(refusal, Error::Value(_)), "{label}: {refusal}");
                            assert!(
                                refusal.to_string().contains("never committed"),
                                "{label}: {refusal}"
                            );
                        } else {
                            assert!(refusal.is_missing(), "{label}: {refusal}");
                        }
                    } else {
                        match (&previous_line, line) {
                            (Some(previous), Ok((_, line))) => {
                                assert_eq!(&line, previous, "{label}");
                            }
                            (None, Err(refusal)) => {
                                assert!(refusal.is_missing(), "{label}: {refusal}");
                            }
                            (_, other) => panic!("{label}: {:?}", other.map(|(_, line)| line)),
                        }
                    }
                    // The next pass ends where an uninterrupted one does.
                    (scenario.pass)(&directory, *next);
                    assert_eq!(
                        observed(&directory, CONFIG).as_ref(),
                        Some(&finished),
                        "{label}"
                    );
                    assert_eq!(
                        read_head_line(&directory, CONFIG).expect("a head line").1,
                        finished_line,
                        "{label}"
                    );
                    let listed: Vec<String> = names(&directory)
                        .into_iter()
                        .filter(|file| file != "cycle")
                        .collect();
                    let head = windows_head(&directory, CONFIG).expect("a head");
                    let mut expected: Vec<String> =
                        head.parts().map(|part| part.name.clone()).collect();
                    expected.push(head_name(&head.output));
                    expected.push(format!("windows-{CONFIG}.head.json.gz"));
                    expected.sort();
                    assert_eq!(
                        listed, expected,
                        "{label}: the next pass leaves nothing but the head, its head file and its parts"
                    );
                    if at < committed {
                        assert_eq!(listed, left, "{label}");
                    }
                    // Where the next pass folds under a run, the record names that run's holder, whoever made the run's claim and however far it got.
                    if let Some(run) = next
                        && at < committed
                    {
                        let cycle = directory.join("cycle");
                        assert_eq!(
                            std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).ok(),
                            Some(claim_text(run, &head.output)),
                            "{label}"
                        );
                        let claims: Vec<String> = names(&cycle)
                            .into_iter()
                            .filter(|file| *file == run_claim_name(run))
                            .collect();
                        assert_eq!(claims.len(), 1, "{label}: the run's claim is one file");
                    }
                }
            }
        }
        assert!(stops >= 80, "the scenarios reach {stops} steps");
    }

    /// Every step a pass can reach is reached by some scenario, so none goes unstopped.
    #[test]
    fn the_scenarios_reach_every_step_of_a_pass() {
        let mut reached = Vec::new();
        for scenario in scenarios() {
            let directory = scratch(&format!("steps-{}", scenario.name));
            (scenario.prepare)(&directory);
            reached.extend(steps_of(|| (scenario.pass)(&directory, scenario.run)));
        }
        for step in [
            Step::StagingRemoved,
            Step::UnlistedRemoved,
            Step::ClaimRead,
            Step::ClaimOffered,
            Step::ClaimLinked,
            Step::ClaimRecordStaged,
            Step::ClaimRecorded,
            Step::HeadFileStaging,
            Step::HeadFileStaged,
            Step::PartStaging,
            Step::PartFilled,
            Step::PartRenamed,
            Step::HeadStaged,
            Step::HeadFileRenamed,
            Step::HeadRenamed,
            Step::SupersededRemoved,
            Step::Discarded,
        ] {
            assert!(reached.contains(&step), "{step:?}");
        }
    }

    /// A route whose head is in place discards nothing that head lists, whether its commit ended well or failed after the commit point: here a directory under an unlisted part's name, which the commit cannot delete once the head is renamed.
    #[test]
    fn a_committed_route_discards_nothing_its_head_lists() {
        let rows = grown();
        let expected = Some(("fp-2".to_owned(), rows_of(&rows)));
        let counts = Counts::default();
        let directory = scratch("discard-committed");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let mut route = planned(&directory, None);
        let payload = payload_for(&route, &directory, "fp-2", &rows);
        take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
        let (head, _) =
            pack_config(&mut route, "fp-2", &digest_of(&rows), &counts).expect("committed");
        assert_eq!(head.segments.len(), 1, "the pass committed a segment");
        assert_eq!(route.committed.as_ref(), Some(&head));
        let left = names(&directory);
        assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
        assert_eq!(names(&directory), left);
        assert_eq!(observed(&directory, CONFIG), expected);
        // A committed route writes no more: another payload would be renamed over the segment its head lists.
        let committed = "default: the pass has committed its head and writes no more";
        let payload = whole(CONFIG, "fp-3", &table(0..2, "z"));
        let refusal =
            take_windows(&mut Cursor::new(payload), &mut route, &counts).expect_err("refused");
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(refusal.to_string(), committed);
        let line = head_line(CONFIG, "fp-3", &rows);
        assert_eq!(
            restamp_config(&mut route, &line, "fp-3", "a digest", &counts)
                .expect_err("refused")
                .to_string(),
            committed
        );
        assert_eq!(
            pack_config(&mut route, "fp-3", "a digest", &counts)
                .expect_err("refused")
                .to_string(),
            committed
        );
        assert_eq!(names(&directory), left);
        assert_eq!(observed(&directory, CONFIG), expected);

        let directory = scratch("discard-after-the-commit-point");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let mut route = planned(&directory, None);
        let payload = payload_for(&route, &directory, "fp-2", &rows);
        take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
        let blocked = directory.join(base_name(&windows_output(CONFIG), 7));
        std::fs::create_dir(&blocked).expect("makeable");
        let refusal = pack_config(&mut route, "fp-2", &digest_of(&rows), &counts)
            .expect_err("a directory under a part's name is not deleted");
        assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
        assert!(
            route.committed.is_some(),
            "the head was in place before the removal failed"
        );
        route.discard().expect("discarded");
        assert_eq!(observed(&directory, CONFIG), expected);
        assert_eq!(
            read_head_line(&directory, CONFIG).expect("a head line").1,
            head_line(CONFIG, "fp-2", &rows)
        );
        std::fs::remove_dir(&blocked).expect("removable");
        build_pass(&directory, "fp-3", &rows, None);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-3".to_owned(), rows_of(&rows)))
        );
    }

    /// Stops `pass` the first time it reaches `step`, and returns whether it was stopped.
    fn stopped_on(step: Step, pass: impl FnOnce()) -> bool {
        quiet_stops();
        hook::set(move |reached| {
            if reached == step {
                std::panic::panic_any(Stopped);
            }
        });
        let outcome = catch_unwind(AssertUnwindSafe(pass));
        hook::clear();
        match outcome {
            Ok(()) => false,
            Err(panic) if panic.is::<Stopped>() => true,
            Err(panic) => resume_unwind(panic),
        }
    }

    const HOLDER: &str = "windows-default.tsv.gz";

    /// What a reader of the claim record finds at a step of run-1's claims over run-0's record: the record whole, run-0's or naming run-1's holder, never empty and never missing.
    fn whole_record(cycle: &Path) {
        let text = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME))
            .expect("the record is there at every step");
        let record: Value = serde_json::from_str(&text).expect("the record is whole at every step");
        if record["run"] != "run-0" {
            assert_eq!(text, claim_text("run-1", HOLDER));
        }
    }

    /// Claims run-1's fold for `output` in `cycle`, and when the claim has staged the record, runs `then` before it renames it; a reader looks at the record at every step either reaches.
    fn claim_with(cycle: &Path, output: &str, mut then: impl FnMut() + 'static) -> bool {
        let observed = cycle.to_owned();
        hook::set(move |step| {
            whole_record(&observed);
            if step == Step::ClaimRecordStaged {
                let inner = observed.clone();
                hook::set(move |_| whole_record(&inner));
                then();
                hook::clear();
                whole_record(&observed);
            }
        });
        let holds = FoldClaims::new(cycle, Some("run-1"))
            .claim(output, &Counts::default())
            .expect("a writer's own staged record is there for it to rename");
        hook::clear();
        holds
    }

    /// The holder of a run's fold and the writers that write the record for it each stage the record under a name of their own, so one's rename takes no other's file. A second writer runs its whole claim while the holder has staged the record and not renamed it, and again while another writer that writes the record for a stopped holder has: the holder holds the fold, the others do not, the record names the holder, and a reader at every step finds it whole. What a stopped writer leaves, the file it offered or staged, the next run's holder deletes.
    #[test]
    fn the_holder_and_the_writers_of_its_record_share_no_staging_file() {
        let earlier = |cycle: &Path| {
            assert!(
                FoldClaims::new(cycle, Some("run-0"))
                    .claim("windows-ss07.tsv.gz", &Counts::default())
                    .expect("claimed")
            );
        };
        let second = |cycle: &Path, output: &'static str| {
            let (cycle, held) = (
                cycle.to_owned(),
                std::rc::Rc::new(std::cell::Cell::new(None)),
            );
            let seen = held.clone();
            let claim = move || {
                let holds = FoldClaims::new(&cycle, Some("run-1"))
                    .claim(output, &Counts::default())
                    .expect("claimed");
                seen.set(Some(holds));
            };
            (claim, held)
        };
        // The holder has staged its record, and a second writer writes the record for it.
        let cycle = scratch("claim-staging-holder");
        earlier(&cycle);
        let (claim, held) = second(&cycle, "windows-ss03.tsv.gz");
        assert!(
            claim_with(&cycle, HOLDER, claim),
            "the holder holds the fold"
        );
        assert_eq!(held.get(), Some(false));
        assert_eq!(
            std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
            claim_text("run-1", HOLDER)
        );
        assert_eq!(
            names(&cycle),
            [FOLD_CLAIM_NAME.to_owned(), run_claim_name("run-1")]
        );
        // The holder is stopped once its claim is made, and a writer that writes the record for it is stopped once it has staged it; then of two more writers, one stages the record and the other writes it whole before the first renames its own.
        let cycle = scratch("claim-staging-writers");
        earlier(&cycle);
        let holder = cycle.clone();
        assert!(stopped_on(Step::ClaimLinked, move || {
            let _ = FoldClaims::new(&holder, Some("run-1")).claim(HOLDER, &Counts::default());
        }));
        let writer = cycle.clone();
        assert!(stopped_on(Step::ClaimRecordStaged, move || {
            let _ = FoldClaims::new(&writer, Some("run-1"))
                .claim("windows-ss04.tsv.gz", &Counts::default());
        }));
        whole_record(&cycle);
        let (claim, held) = second(&cycle, "windows-ss05.tsv.gz");
        assert!(!claim_with(&cycle, "windows-ss03.tsv.gz", claim));
        assert_eq!(held.get(), Some(false));
        assert_eq!(
            std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
            claim_text("run-1", HOLDER)
        );
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim(HOLDER, &Counts::default())
                .expect("claimed")
        );
        let left = names(&cycle);
        assert_eq!(
            left.len(),
            5,
            "the record, both runs' claims, and the two files the stopped writers left: {left:?}"
        );
        assert!(
            FoldClaims::new(&cycle, Some("run-2"))
                .claim("windows-ss05.tsv.gz", &Counts::default())
                .expect("claimed")
        );
        assert_eq!(
            names(&cycle),
            [FOLD_CLAIM_NAME.to_owned(), run_claim_name("run-2")]
        );
    }

    /// Rewrites the head on disk at another generation and content, its base renamed for the generation.
    fn relabel(directory: &Path, generation: u64, content: u64) {
        let mut head = windows_head(directory, CONFIG).expect("a head");
        assert!(
            head.segments.is_empty(),
            "a segment's header names its generation"
        );
        let name = base_name(&head.output, generation);
        std::fs::rename(directory.join(&head.base.name), directory.join(&name)).expect("renamable");
        (head.base.name, head.generation, head.content) = (name, generation, content);
        std::fs::write(
            windows_head_path(directory, CONFIG),
            head.document().expect("a document"),
        )
        .expect("writable");
    }

    /// The writer writes no head its reader refuses: a head whose content, or whose generation, is the last count is read, and a pass that would move it is refused by the field's name before anything is staged, while a pass over the count before it commits the last count and reads back. A pass that writes the head alone moves neither and commits at the last count.
    #[test]
    fn the_writer_writes_no_head_its_reader_refuses() {
        let counts = Counts::default();
        let base = table(0..9, "a");
        for (count, follows) in [(LAST_COUNT - 1, true), (LAST_COUNT, false)] {
            // The content moves with a segment.
            let directory = scratch(&format!("last-content-{follows}"));
            build_pass(&directory, "fp-1", &base, None);
            relabel(&directory, 0, count);
            let left = names(&directory);
            let mut route = planned(&directory, None);
            assert_eq!(route.kind, RouteKind::Segment);
            let payload = payload_for(&route, &directory, "fp-2", &grown());
            let taken = take_windows(&mut Cursor::new(payload), &mut route, &counts);
            if follows {
                taken.expect("taken");
                let (head, _) =
                    pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
                assert_eq!((head.content, head.segments.len()), (LAST_COUNT, 1));
                assert_eq!(
                    windows_head(&directory, CONFIG).expect("the reader reads it"),
                    head
                );
            } else {
                let refusal = taken.expect_err("no content to move to");
                assert!(matches!(refusal, Error::Value(_)));
                assert_eq!(
                    refusal.to_string(),
                    format!("no content follows {count} in a head")
                );
                assert!(route.staged.is_none() && route.part.is_none());
                assert_eq!(names(&directory), left, "nothing is staged");
                drop(route);
                build_pass(&directory, "fp-2", &base, None);
                let head = windows_head(&directory, CONFIG).expect("the reader reads it");
                assert_eq!(
                    (head.content, text_of(&head.stamps[INPUTS_STAMP])),
                    (LAST_COUNT, "fp-2")
                );
            }
            // The generation moves with a base, here one over a prior head whose base does not read.
            let directory = scratch(&format!("last-generation-{follows}"));
            build_pass(&directory, "fp-1", &base, None);
            relabel(&directory, count, 3);
            std::fs::write(
                directory.join(base_name(&windows_output(CONFIG), count)),
                b"damaged",
            )
            .expect("writable");
            let left = names(&directory);
            let mut route = planned(&directory, None);
            assert_eq!(
                (route.kind, route.reason, route.prior.is_some()),
                (RouteKind::Base, Some(BaseReason::Unusable), true)
            );
            let payload = payload_for(&route, &directory, "fp-2", &grown());
            let taken = take_windows(&mut Cursor::new(payload), &mut route, &counts);
            if follows {
                taken.expect("taken");
                let (head, _) =
                    pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
                assert_eq!((head.generation, head.content), (LAST_COUNT, 4));
                assert_eq!(
                    windows_head(&directory, CONFIG).expect("the reader reads it"),
                    head
                );
                assert_eq!(
                    observed(&directory, CONFIG),
                    Some(("fp-2".to_owned(), rows_of(&grown())))
                );
            } else {
                let refusal = taken.expect_err("no generation to open");
                assert_eq!(
                    refusal.to_string(),
                    format!("no generation follows {count} in a head")
                );
                assert!(route.staged.is_none() && route.part.is_none());
                assert_eq!(names(&directory), left, "nothing is staged");
            }
        }
    }

    fn head_text(generation: &str, content: &str, size: &str) -> String {
        format!(
            "{{\"format\": \"{HEAD_FORMAT}\", \"output\": \"rows\", \"generation\": {generation}, \"content\": {content}, \"stamps\": {{}}, \"base\": {{\"name\": \"rows.{generation}.base\", \"size\": {size}, \"sha256\": \"\", \"rows\": 1, \"rows_bytes\": 1}}, \"segments\": [], \"merge\": \"key\"}}"
        )
    }

    /// A count past the last a head records is refused where it is read, so a head that holds one routes to a new base, and a head that cannot be made or written out fails its pass before the head file moves.
    #[test]
    fn a_count_past_the_last_a_head_records_is_refused_before_anything_moves() {
        const LAST: &str = "9223372036854775807";
        const PAST: &str = "9223372036854775808";
        const MOST: &str = "18446744073709551615";
        let read = parse_head(head_text(LAST, LAST, LAST).as_bytes(), "rows")
            .expect("the last count a head records");
        assert_eq!(
            (read.generation, read.content, read.base.size),
            (LAST_COUNT, LAST_COUNT, LAST_COUNT)
        );
        for (generation, content) in [(PAST, "0"), (MOST, "0"), ("0", PAST), ("0", MOST)] {
            let refusal = parse_head(head_text(generation, content, "1").as_bytes(), "rows")
                .expect_err("a count no head could follow");
            let (field, count) = if content == "0" {
                ("generation", generation)
            } else {
                ("content", content)
            };
            assert_eq!(
                refusal.to_string(),
                format!("rows.head names the {field} {count}, past the last a head records"),
            );
        }
        for size in [PAST, MOST] {
            let refusal = parse_head(head_text("0", "0", size).as_bytes(), "rows")
                .expect_err("a size past the last count");
            assert_eq!(
                refusal.to_string(),
                format!("a head lists a part whose size is {size}")
            );
        }
        // A head on disk whose generation is past every count: the route is a new base at generation 0, and the pass ends well.
        let directory = scratch("count-limits");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let path = windows_head_path(&directory, CONFIG);
        let text = std::fs::read_to_string(&path).expect("a head");
        assert!(text.contains("\"generation\": 0,"));
        std::fs::write(
            &path,
            text.replace("\"generation\": 0,", &format!("\"generation\": {MOST},")),
        )
        .expect("writable");
        let route = planned(&directory, None);
        assert_eq!(
            (route.kind, route.reason, route.prior.is_some()),
            (RouteKind::Base, Some(BaseReason::Unusable), false)
        );
        drop(route);
        build_pass(&directory, "fp-2", &grown(), None);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&grown())))
        );
        let (committed, line) = read_head_line(&directory, CONFIG).expect("a head line");
        assert_eq!((committed.generation, committed.content), (0, 0));
        // A head made here at the last count has no head after it: the part's name, the head and the segment are each refused.
        let mut last = committed.clone();
        (last.generation, last.content) = (LAST_COUNT, LAST_COUNT);
        let mut route = restamped(CONFIG, &directory, last.clone()).expect("a route");
        route.kind = RouteKind::Base;
        route.part = Some(committed.base.clone());
        assert_eq!(
            route.part_name().expect_err("refused").to_string(),
            format!("no generation follows {LAST} in a head")
        );
        assert_eq!(
            route.head(Map::new()).expect_err("refused").to_string(),
            format!("no generation follows {LAST} in a head")
        );
        assert_eq!(
            with_segment(&last, committed.base.clone(), Map::new())
                .expect_err("refused")
                .to_string(),
            format!("no content follows {LAST} in a head")
        );
        let payload = whole(CONFIG, "fp-3", &grown());
        let refusal = take_windows(&mut Cursor::new(payload), &mut route, &Counts::default())
            .expect_err("no part to name");
        assert!(matches!(refusal, Error::Value(_)), "{refusal}");
        assert!(
            route.staged.is_none(),
            "nothing is staged for a part that cannot be named"
        );
        route.discard().expect("discarded");
        // A head that cannot be written out, here one whose base records a size past the last count, fails the pass with the head file in place still the one its head records.
        let left = names(&directory);
        let mut unwritable = committed.clone();
        unwritable.base.size = u64::MAX;
        let mut route = restamped(CONFIG, &directory, unwritable).expect("a route");
        let restamped = restamped_head_line(&line, CONFIG, "fp-2", "fp-3").expect("a line");
        let refusal = restamp_config(
            &mut route,
            &restamped,
            "fp-3",
            "a digest",
            &Counts::default(),
        )
        .expect_err("a head that cannot be written");
        assert_eq!(
            refusal.to_string(),
            format!("{MOST} is past what a head records")
        );
        assert!(route.committed.is_none());
        assert_eq!(
            read_head_line(&directory, CONFIG)
                .expect("the head file its head records")
                .1,
            line
        );
        assert!(
            route.staged.is_some(),
            "the staged head file is still the route's"
        );
        route.discard().expect("discarded");
        assert_eq!(names(&directory), left);
        // The sums and the overrun's bound do not wrap.
        let mut wide = committed;
        wide.segments = vec![
            part("a".to_owned(), u64::MAX),
            part("b".to_owned(), u64::MAX),
        ];
        assert_eq!(wide.segment_rows_bytes(), u64::MAX);
        assert!(fold_due(&wide, usize::MAX) && !fold_forced(&wide, usize::MAX));
    }

    /// A payload's stream whose every other read is interrupted, the first among them, so every read a reader makes is interrupted once before it gives its bytes.
    struct Interrupted<R> {
        inner: R,
        interrupt: bool,
        interrupts: usize,
    }

    impl<R: BufRead> Read for Interrupted<R> {
        fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
            let held = self.fill_buf()?;
            let count = held.len().min(out.len());
            out[..count].copy_from_slice(&held[..count]);
            self.consume(count);
            Ok(count)
        }
    }

    impl<R: BufRead> BufRead for Interrupted<R> {
        fn fill_buf(&mut self) -> std::io::Result<&[u8]> {
            self.interrupt = !self.interrupt;
            if self.interrupt {
                self.interrupts += 1;
                return Err(std::io::ErrorKind::Interrupted.into());
            }
            self.inner.fill_buf()
        }

        fn consume(&mut self, count: usize) {
            self.inner.consume(count);
        }
    }

    /// A read that is interrupted is tried again wherever the payload's reader reads, the head line, the look for a first row, and the copy, so a base, a segment and a head alone come out as they do over a stream that is never interrupted, with no row lost.
    #[test]
    fn a_payload_read_that_is_interrupted_loses_no_row() {
        let directory = scratch("interrupted");
        let counts = Counts::default();
        let mut rows = table(0..40, "a");
        for (inputs, change) in [("fp-1", None), ("fp-2", Some(7)), ("fp-3", None)] {
            if let Some(key) = change {
                rows.insert(key, "b");
                rows.remove(&(key + 1));
            }
            let mut route = planned(&directory, None);
            let payload = payload_for(&route, &directory, inputs, &rows);
            let mut stream = Interrupted {
                inner: BufReader::with_capacity(16, payload.as_slice()),
                interrupt: false,
                interrupts: 0,
            };
            let taken = take_windows(&mut stream, &mut route, &counts).expect("taken");
            assert!(
                stream.interrupts > 2,
                "{inputs}: {} reads were interrupted",
                stream.interrupts
            );
            assert_eq!(taken.received, payload.len() as u64, "{inputs}");
            assert_eq!(taken.head, head_line(CONFIG, inputs, &rows), "{inputs}");
            let lines = payload.iter().filter(|byte| **byte == b'\n').count() as u64;
            match (&route.part, route.kind) {
                (Some(base), RouteKind::Base) => {
                    assert_eq!(inputs, "fp-1");
                    assert_eq!(base.rows, lines - 2);
                    let unpacked =
                        gunzip(&std::fs::read(directory.join(&base.name)).expect("a base"))
                            .expect("gzip");
                    assert_eq!(unpacked, payload);
                }
                (Some(segment), RouteKind::Segment) => {
                    assert_eq!(inputs, "fp-2");
                    assert_eq!(segment.rows, 2);
                    assert_eq!(
                        segment.rows_bytes,
                        (payload.len() - taken.head.len()) as u64
                    );
                    let unpacked =
                        gunzip(&std::fs::read(directory.join(&segment.name)).expect("a segment"))
                            .expect("gzip");
                    let mut expected =
                        segment_header(&windows_output(CONFIG), 0, 1, MERGE_KEY).expect("a header");
                    expected.extend_from_slice(&payload[taken.head.len()..]);
                    assert_eq!(unpacked, expected);
                }
                (None, RouteKind::Segment) => assert_eq!((inputs, lines), ("fp-3", 1)),
                other => panic!("{inputs}: {other:?}"),
            }
            pack_config(&mut route, inputs, &digest_of(&rows), &counts).expect("committed");
            assert_eq!(
                observed(&directory, CONFIG),
                Some((inputs.to_owned(), rows_of(&rows)))
            );
        }
    }

    /// A route with nothing to commit is refused by name, and nothing is written: no staged head file, a base route with no base, and a segment route with no prior head.
    #[test]
    fn a_route_with_nothing_to_commit_is_refused() {
        let directory = scratch("route-refusals");
        let mut route = route_of(&directory, CONFIG).expect("a route");
        assert_eq!(
            (route.kind, route.reason),
            (RouteKind::Base, Some(BaseReason::First))
        );
        let refusal =
            pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect_err("refused");
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(
            refusal.to_string(),
            "default: the pass is planned and has taken no payload to commit"
        );
        assert_eq!(route.state(), RouteState::Planned);
        assert_eq!(
            route.head(Map::new()).expect_err("refused").to_string(),
            "default: the pass has no base to commit a head over"
        );
        route.kind = RouteKind::Segment;
        assert_eq!(
            route.head(Map::new()).expect_err("refused").to_string(),
            "default: the pass has no prior head to commit a head over"
        );
        // An empty payload stages nothing, and there is nothing to commit.
        let mut empty = route_of(&directory, CONFIG).expect("a route");
        take_windows(&mut Cursor::new(b""), &mut empty, &Counts::default()).expect("taken");
        assert_eq!(empty.state(), RouteState::Taken);
        let refusal =
            pack_config(&mut empty, "fp-1", "a digest", &Counts::default()).expect_err("refused");
        assert_eq!(
            refusal.to_string(),
            "default: the pass staged no head file to commit"
        );
        // A staged head file and no base: the commit is refused before the head file moves, and the discard deletes it.
        route.kind = RouteKind::Base;
        route.state = RouteState::Taken;
        route.staged = Some(stage_head_file(&directory, CONFIG, b"a head line\n").expect("staged"));
        let refusal =
            pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect_err("refused");
        assert_eq!(
            refusal.to_string(),
            "default: the pass has no base to commit a head over"
        );
        assert_eq!(names(&directory), ["windows-default.head.json.gz.tmp"]);
        route.discard().expect("discarded");
        assert_eq!(names(&directory), Vec::<String>::new());
    }

    /// A head's path that holds something other than a regular file, here a link to the null device, is written over with no compare and counted `written`, as `output_sink._compare` has it, and the next commit of the same head keeps the file it left.
    #[cfg(unix)]
    #[test]
    fn a_head_over_what_is_no_regular_file_is_written_with_no_compare() {
        let directory = scratch("irregular-head");
        let counts_path = directory.join("counts");
        std::fs::write(&counts_path, b"").expect("writable");
        let counts = Counts::at(&counts_path);
        let head = Head {
            output: "rows".to_owned(),
            generation: 0,
            content: 0,
            stamps: Map::new(),
            base: part("rows.0.base".to_owned(), 1),
            segments: Vec::new(),
            merge: MERGE_KEY.to_owned(),
        };
        let path = head_path(&directory, "rows");
        std::os::unix::fs::symlink("/dev/null", &path).expect("linkable");
        commit(&directory, &head, &counts).expect("committed");
        assert!(std::fs::symlink_metadata(&path).expect("a head").is_file());
        let text = head.document().expect("a document");
        assert_eq!(std::fs::read_to_string(&path).expect("a head"), text);
        commit(&directory, &head, &counts).expect("committed");
        assert_eq!(
            std::fs::read_to_string(&counts_path).expect("counts"),
            format!("written\t{0}\nkept\t{0}\n", text.len())
        );
    }

    /// A part whose `fill` refuses, or whose rows stop a writer, leaves no part under its name, and a refusal leaves no staging file either.
    #[test]
    fn a_part_that_fails_leaves_no_part() {
        let directory = scratch("part-fails");
        let refusal = write_part(
            &directory,
            "rows.0.base",
            None,
            &Counts::default(),
            |stream| {
                stream.write(b"half a row")?;
                Err(Error::Value("the rows end here".to_owned()))
            },
        )
        .expect_err("refused");
        assert_eq!(refusal.to_string(), "the rows end here");
        assert_eq!(names(&directory), Vec::<String>::new());
        let fill = |stream: &mut PartStream| {
            stream.write(b"a row\n")?;
            Ok((1, 6))
        };
        assert!(stopped_at(0, || {
            write_part(&directory, "rows.0.base", None, &Counts::default(), fill).expect("written");
        }));
        assert_eq!(names(&directory), ["rows.0.base.partial"]);
        assert_eq!(
            remove_staging(&directory, "rows").expect("removed"),
            ["rows.0.base.partial"]
        );
        let part =
            write_part(&directory, "rows.0.base", None, &Counts::default(), fill).expect("written");
        assert_eq!((part.rows, part.rows_bytes), (1, 6));
        assert_eq!(
            part.sha256,
            file_sha256(&directory.join("rows.0.base")).expect("hashed")
        );
        assert_eq!(
            part.size,
            std::fs::metadata(directory.join("rows.0.base"))
                .expect("a file")
                .len()
        );
        assert_eq!(names(&directory), ["rows.0.base"]);
    }

    /// Of two writers of one run racing for its fold, each for another output, one holds it. Writer A reads a claim record another run left and, before it makes this run's claim, writer B makes its own whole; A's claim then finds the run's name taken and answers from B's. Under `row_delta.claim_fold`'s read and rename both would hold it. The record names the holder for the Python writer, and the run's claim is one file, the earlier run's gone.
    #[test]
    fn of_two_writers_racing_for_a_run_s_fold_one_holds_it() {
        let directory = scratch("claim-race");
        let cycle = directory.join("cycle");
        let counts_path = directory.join("counts");
        std::fs::write(&counts_path, b"").expect("writable");
        let counts = Counts::at(&counts_path);
        assert!(
            FoldClaims::new(&cycle, Some("run-0"))
                .claim("windows-ss04.tsv.gz", &counts)
                .expect("claimed")
        );
        let earlier = names(&cycle);
        assert_eq!(
            earlier.len(),
            2,
            "the record and the run's claim: {earlier:?}"
        );
        let raced = std::rc::Rc::new(std::cell::Cell::new(None));
        let (seen, other) = (raced.clone(), cycle.clone());
        hook::set(move |step| {
            if step == Step::ClaimRead {
                let holds = FoldClaims::new(&other, Some("run-1"))
                    .claim("windows-ss03.tsv.gz", &Counts::default())
                    .expect("claimed");
                seen.set(Some(holds));
            }
        });
        let first = FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed");
        hook::clear();
        assert_eq!(
            raced.get(),
            Some(true),
            "the writer that makes the run's claim first holds the fold"
        );
        assert!(
            !first,
            "the writer that finds the run's claim made does not"
        );
        let record = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record");
        assert_eq!(
            record,
            "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n"
        );
        for (output, holds) in [
            ("windows-default.tsv.gz", false),
            ("windows-ss03.tsv.gz", true),
            ("windows-ss05.tsv.gz", false),
        ] {
            assert_eq!(
                FoldClaims::new(&cycle, Some("run-1"))
                    .claim(output, &counts)
                    .expect("claimed"),
                holds
            );
        }
        let left = names(&cycle);
        assert_eq!(left.len(), 2, "{left:?}");
        assert!(
            left.iter()
                .all(|name| !earlier.contains(name) || name == FOLD_CLAIM_NAME),
            "{left:?}"
        );
        // The losing writer wrote no record and counted nothing: the lines are the first run's and the racing winner's, which counted on no file.
        assert_eq!(
            std::fs::read_to_string(&counts_path).expect("counts"),
            "written\t50\n"
        );
        // Two writers racing for one output both hold the fold, since the run's claim names it.
        let raced = std::rc::Rc::new(std::cell::Cell::new(None));
        let (seen, other) = (raced.clone(), cycle.clone());
        hook::set(move |step| {
            if step == Step::ClaimRead {
                let holds = FoldClaims::new(&other, Some("run-2"))
                    .claim("windows-ss07.tsv.gz", &Counts::default())
                    .expect("claimed");
                seen.set(Some(holds));
            }
        });
        assert!(
            FoldClaims::new(&cycle, Some("run-2"))
                .claim("windows-ss07.tsv.gz", &counts)
                .expect("claimed")
        );
        hook::clear();
        assert_eq!(raced.get(), Some(true));
    }

    /// A claim record a Python writer of the run left decides the claim, and no claim of this writer's is made beside it; a record that does not parse, or that another run left, counts as none. A writer stopped once it has made the run's claim and before it writes the record still holds the fold against the writers here.
    #[test]
    fn a_claim_record_of_the_run_decides_the_claim() {
        let cycle = scratch("claim-record");
        let record = cycle.join(FOLD_CLAIM_NAME);
        let counts = Counts::default();
        std::fs::write(
            &record,
            "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n",
        )
        .expect("writable");
        assert!(
            !FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
        assert_eq!(names(&cycle), [FOLD_CLAIM_NAME]);
        std::fs::write(&record, "{\"run\": \"run-1\"}\n").expect("writable");
        assert!(
            !FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        std::fs::write(&record, "not a claim").expect("writable");
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        assert_eq!(
            std::fs::read_to_string(&record).expect("a record"),
            "{\"run\": \"run-1\", \"output\": \"windows-default.tsv.gz\"}\n"
        );
        assert!(
            FoldClaims::new(&cycle, Some("run-2"))
                .claim("windows-ss05.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            !FoldClaims::new(&cycle, Some("run-2"))
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        // The run's claim is made and the record still names the earlier run: the fold is held all the same.
        let cycle = scratch("claim-record-stopped");
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
        let record = cycle.join(FOLD_CLAIM_NAME);
        std::fs::write(
            &record,
            "{\"run\": \"run-0\", \"output\": \"windows-ss07.tsv.gz\"}\n",
        )
        .expect("writable");
        assert!(
            !FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        // The writer that read the holder's claim wrote the record the holder did not, for a Python writer of the run to read.
        assert_eq!(
            std::fs::read_to_string(&record).expect("a record"),
            "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n"
        );
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
    }

    /// Outside a cycle the process holds the pass's fold: the first output to claim holds it for the life of the claims, and nothing is written.
    #[test]
    fn outside_a_cycle_the_first_claimant_holds_the_fold() {
        let cycle = scratch("claim-process").join("cycle");
        for run in [None, Some("")] {
            let mut claims = FoldClaims::new(&cycle, run);
            let counts = Counts::default();
            assert!(
                claims
                    .claim("windows-default.tsv.gz", &counts)
                    .expect("claimed")
            );
            assert!(
                claims
                    .claim("windows-default.tsv.gz", &counts)
                    .expect("claimed")
            );
            assert!(
                !claims
                    .claim("windows-ss03.tsv.gz", &counts)
                    .expect("claimed")
            );
            assert!(
                FoldClaims::new(&cycle, run)
                    .claim("windows-ss03.tsv.gz", &counts)
                    .expect("claimed")
            );
        }
        assert!(!cycle.exists());
    }

    /// The counts file is appended to and never made, and a write counts what `output_sink` counts: a write with no compare `written`, a head `changed` when it moves and `kept` with its own length when it does not.
    #[test]
    fn a_write_counts_as_output_sink_counts_it() {
        let directory = scratch("counts");
        let counts_path = directory.join("counts");
        let counts = Counts::at(&counts_path);
        let part = write_part(&directory, "rows.0.base", Some(""), &counts, |stream| {
            stream.write(b"a row\n")?;
            Ok((1, 6))
        })
        .expect("written");
        assert!(
            !counts_path.exists(),
            "a counts file that is not there is not made"
        );
        std::fs::write(&counts_path, b"").expect("writable");
        let head = Head {
            output: "rows".to_owned(),
            generation: 0,
            content: 0,
            stamps: Map::new(),
            base: part.clone(),
            segments: Vec::new(),
            merge: MERGE_KEY.to_owned(),
        };
        let length = head.document().expect("a document").len();
        assert_eq!(
            commit(&directory, &head, &counts).expect("committed"),
            Vec::<String>::new()
        );
        assert_eq!(
            commit(&directory, &head, &counts).expect("committed"),
            Vec::<String>::new()
        );
        let moved = with_segment(
            &head,
            self::part("rows.0.1.delta".to_owned(), 6),
            Map::new(),
        )
        .expect("a head");
        assert_eq!((moved.content, moved.segments.len()), (1, 1));
        let refusal =
            open_parts(&directory, &moved, false).expect_err("a segment that is not there");
        assert_eq!(refusal.to_string(), "rows.0.1.delta is missing");
        counts.note_rewritten("rows");
        let rewritten = write_part(&directory, "rows.0.base", None, &counts, |stream| {
            stream.write(b"a row\n")?;
            Ok((1, 6))
        })
        .expect("written");
        assert_eq!(
            std::fs::read_to_string(&counts_path).expect("counts"),
            format!(
                "changed\t{length}\nkept\t{length}\nrewritten\trows\nwritten\t{}\n",
                rewritten.size
            )
        );
        // The part named in its header is longer than the one that names no file by its name and a zero byte, and unpacks to the same bytes.
        assert_eq!(rewritten.size, part.size + "rows.0.base".len() as u64 + 1);
        assert_eq!(
            gunzip(&std::fs::read(directory.join("rows.0.base")).expect("readable")).expect("gzip"),
            b"a row\n"
        );
    }

    /// What a head's stamps hold that `json.dumps` would write its own way is refused, so no head is written that the Python writer would write otherwise.
    #[test]
    fn a_head_whose_stamps_hold_a_fraction_is_not_written() {
        let mut stamps = Map::new();
        stamps.insert("ratio".to_owned(), json!(0.5));
        let head = Head {
            output: "rows".to_owned(),
            generation: 0,
            content: 0,
            stamps,
            base: part("rows.0.base".to_owned(), 1),
            segments: Vec::new(),
            merge: MERGE_KEY.to_owned(),
        };
        let refusal = head.document().expect_err("refused");
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(
            refusal.to_string(),
            "a head's stamps hold the number 0.5, which no writer writes"
        );
    }

    /// `Counts::from_env` and `FoldClaims::from_env` read the two variables a pass's processes inherit. The test runs itself as a child with them set, which is the half below, and with them empty, which names no counts file and no run.
    #[test]
    fn the_environment_names_the_counts_file_and_the_run() {
        const CHILD: &str = "AMS_WINDOWS_PARTS_CHILD";
        if let Some(directory) = std::env::var_os(CHILD) {
            let directory = PathBuf::from(directory);
            let counts = Counts::from_env();
            let mut claims = FoldClaims::from_env(&directory.join("cycle"));
            assert!(
                claims
                    .claim("windows-default.tsv.gz", &counts)
                    .expect("claimed")
            );
            assert!(
                !claims
                    .claim("windows-ss03.tsv.gz", &counts)
                    .expect("claimed")
            );
            counts.note_rewritten("windows-default.tsv.gz");
            std::fs::write(directory.join("done"), b"").expect("writable");
            return;
        }
        let child = |name: &str, counts: &str, run: &str| {
            let directory = scratch(name);
            let counts_path = directory.join("counts");
            std::fs::write(&counts_path, b"").expect("writable");
            let status =
                std::process::Command::new(std::env::current_exe().expect("this test binary"))
                    .args([
                        "--exact",
                        "windows_parts::tests::the_environment_names_the_counts_file_and_the_run",
                    ])
                    .env(CHILD, &directory)
                    .env(
                        OUTPUT_COUNTS_ENV,
                        if counts.is_empty() {
                            std::ffi::OsString::new()
                        } else {
                            counts_path.clone().into_os_string()
                        },
                    )
                    .env(CYCLE_RUN_ENV, run)
                    .stdout(std::process::Stdio::null())
                    .status()
                    .expect("the child runs");
            assert!(status.success(), "{name}");
            assert!(
                directory.join("done").exists(),
                "{name}: the child ran its half"
            );
            (
                directory.clone(),
                std::fs::read_to_string(counts_path).expect("counts"),
            )
        };
        let (directory, counts) = child("environment-set", "named", "run-env");
        assert_eq!(counts, "written\t55\nrewritten\twindows-default.tsv.gz\n");
        assert_eq!(
            std::fs::read_to_string(directory.join("cycle").join(FOLD_CLAIM_NAME))
                .expect("a record"),
            "{\"run\": \"run-env\", \"output\": \"windows-default.tsv.gz\"}\n"
        );
        let (directory, counts) = child("environment-empty", "", "");
        assert_eq!(counts, "");
        assert!(!directory.join("cycle").exists());
    }

    /// Every file under `directory` with its bytes, a directory with none.
    fn contents(directory: &Path) -> BTreeMap<String, Vec<u8>> {
        names(directory)
            .into_iter()
            .map(|name| {
                let bytes = std::fs::read(directory.join(&name)).unwrap_or_default();
                (name, bytes)
            })
            .collect()
    }

    /// Takes `route`'s payload toward `rows` under `inputs`.
    fn take_rows(route: &mut Route, directory: &Path, inputs: &str, rows: &Table) {
        let payload = payload_for(route, directory, inputs, rows);
        take_windows(&mut Cursor::new(payload), route, &Counts::default()).expect("taken");
    }

    /// Puts another file of `bytes` at `path`, as a writer that renames its own over it does.
    fn swap(path: &Path, bytes: &[u8]) {
        let beside = path.with_file_name("another writer's");
        std::fs::write(&beside, bytes).expect("writable");
        std::fs::rename(&beside, path).expect("renamable");
    }

    fn staged_head_file_name() -> String {
        format!("windows-{CONFIG}.head.json.gz{HEAD_FILE_STAGING_SUFFIX}")
    }

    /// Whatever has a staging file's name, a hard or a symbolic link to a part the head lists or to a file outside the directory among them, is unlinked and never written through: the pass commits as it would without it, and what the link named keeps its bytes. The links stand at each staging name in turn, made once the route is planned, since the plan deletes the parts' and the head's.
    #[test]
    fn a_link_under_a_staging_name_is_unlinked_and_not_written_through() {
        type Link = fn(&Path, &Path) -> std::io::Result<()>;
        let hard: Link = |to, at| std::fs::hard_link(to, at);
        let symbolic: Link = |to, at| std::os::unix::fs::symlink(to, at);
        let output = windows_output(CONFIG);
        let head_file = staged_head_file_name();
        let segment = format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1));
        let head = format!("{}{STAGING_SUFFIX}", head_name(&output));
        let directory = scratch("staging-links");
        let outside = directory.join("outside");
        std::fs::write(&outside, b"nobody's staging file").expect("writable");
        for (kind, link) in [("hard", hard), ("symbolic", symbolic)] {
            for (staging, restamp) in [
                (&head_file, false),
                (&segment, false),
                (&head, false),
                (&head_file, true),
                (&head, true),
            ] {
                for to_base in [true, false] {
                    let label = format!(
                        "a {kind} link at {staging}, to the base {to_base}, restamp {restamp}"
                    );
                    let tables = scratch("staging-links/tables");
                    let base = tables.join(base_name(&output, 0));
                    let target = if to_base { &base } else { &outside };
                    build_pass(&tables, "fp-1", &table(0..9, "a"), None);
                    let held = std::fs::read(target).expect("readable");
                    let rows = if restamp { table(0..9, "a") } else { grown() };
                    if restamp {
                        link(target, &tables.join(staging)).expect("linkable");
                        assert!(restamp_pass(&tables, "fp-2"), "{label}");
                    } else {
                        let mut route = planned(&tables, None);
                        link(target, &tables.join(staging)).expect("linkable");
                        take_rows(&mut route, &tables, "fp-2", &rows);
                        pack_config(&mut route, "fp-2", "a digest", &Counts::default())
                            .expect("committed");
                    }
                    assert!(
                        std::fs::read(target).expect("readable") == held,
                        "{label}: the link was written through"
                    );
                    assert_eq!(
                        observed(&tables, CONFIG),
                        Some(("fp-2".to_owned(), rows_of(&rows))),
                        "{label}"
                    );
                    read_head_line(&tables, CONFIG).expect("a head line");
                }
            }
        }
    }

    /// A head file whose gzip write fails leaves no staging file: the test runs itself as a child whose files may not pass a few kilobytes, with the signal that limit raises ignored, so the write past it is refused.
    #[test]
    fn a_head_file_that_cannot_be_written_leaves_no_staging_file() {
        const CHILD: &str = "AMS_WINDOWS_PARTS_SHORT_FILES";
        if let Some(directory) = std::env::var_os(CHILD) {
            let directory = PathBuf::from(directory);
            // Digits that no compressor packs below the limit.
            let line: String = (0..4096u32)
                .map(|number| sha256(&number.to_le_bytes()))
                .collect();
            let refusal = stage_head_file(&directory, CONFIG, line.as_bytes())
                .expect_err("a file past the limit");
            assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
            std::fs::write(directory.join("done"), b"").expect("writable");
            return;
        }
        let directory = scratch("head-file-write-fails");
        let status = std::process::Command::new("/bin/sh")
            .args(["-c", "trap '' XFSZ; ulimit -f 8; exec \"$@\"", "sh"])
            .arg(std::env::current_exe().expect("this test binary"))
            .args([
                "--exact",
                "windows_parts::tests::a_head_file_that_cannot_be_written_leaves_no_staging_file",
            ])
            .env(CHILD, &directory)
            .stdout(std::process::Stdio::null())
            .status()
            .expect("the child runs");
        assert!(status.success());
        assert_eq!(names(&directory), ["done"]);
    }

    /// A commit whose parts or staged head file are not the ones the pass wrote, or found when its route was made, publishes nothing and deletes nothing: each file in turn is removed, replaced by a file of other bytes, replaced by a copy with the same bytes and time, or rewritten in place.
    #[test]
    fn a_commit_over_a_file_that_is_not_the_pass_s_publishes_nothing() {
        let output = windows_output(CONFIG);
        let (first, segment, folded) = (
            base_name(&output, 0),
            segment_name(&output, 0, 1),
            base_name(&output, 1),
        );
        let staged = staged_head_file_name();
        let flipped = |path: &Path| {
            let mut bytes = std::fs::read(path).expect("readable");
            *bytes.last_mut().expect("a byte") ^= 1;
            bytes
        };
        let time_of = |path: &Path| {
            std::fs::metadata(path)
                .and_then(|found| found.modified())
                .expect("a time")
        };
        let set_time = |path: &Path, time: std::time::SystemTime| {
            File::options()
                .write(true)
                .open(path)
                .and_then(|file| file.set_modified(time))
                .expect("settable");
        };
        let make = |change: &str, path: &Path| match change {
            "removed" => std::fs::remove_file(path).expect("removable"),
            "replaced" => swap(path, &flipped(path)),
            "copied" => {
                let time = time_of(path);
                swap(path, &std::fs::read(path).expect("readable"));
                set_time(path, time);
            }
            _ => {
                // A second later, whatever the file system's clock resolves.
                let later = time_of(path) + std::time::Duration::from_secs(1);
                std::fs::write(path, flipped(path)).expect("writable");
                set_time(path, later);
            }
        };
        let mut missed = Vec::new();
        for (fold, name) in [
            (true, &folded),
            (true, &staged),
            (false, &segment),
            (false, &first),
            (false, &staged),
        ] {
            for change in ["removed", "replaced", "copied", "rewritten"] {
                let label = format!("{name} {change}, fold {fold}");
                let directory = scratch(&format!("swapped-{fold}-{name}-{change}"));
                if fold {
                    fold_due_tables(&directory);
                } else {
                    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
                }
                let mut route = planned(&directory, None);
                assert_eq!(route.kind == RouteKind::Base, fold, "{label}");
                take_rows(&mut route, &directory, "fp-2", &grown());
                route.close();
                make(change, &directory.join(name));
                let left = contents(&directory);
                match pack_config(&mut route, "fp-2", "a digest", &Counts::default()) {
                    Ok(_) => missed.push(label),
                    Err(refusal) => {
                        assert!(
                            refusal.to_string().contains(name.as_str()),
                            "{label}: {refusal}"
                        );
                        assert!(route.committed.is_none(), "{label}");
                        assert!(contents(&directory) == left, "{label}");
                    }
                }
            }
        }
        // A re-stamp lists the parts its route was made over.
        for change in ["removed", "replaced", "copied", "rewritten"] {
            let label = format!("{first} {change}, a re-stamp");
            let directory = scratch(&format!("swapped-restamp-{change}"));
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            let (head, line) = read_head_line(&directory, CONFIG).expect("a head line");
            let mut route = restamped(CONFIG, &directory, head).expect("a route");
            make(change, &directory.join(&first));
            let left = contents(&directory);
            match restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default()) {
                Ok(_) => missed.push(label),
                Err(refusal) => {
                    assert!(refusal.to_string().contains(&first), "{label}: {refusal}");
                    route.discard().expect("discarded");
                    assert!(contents(&directory) == left, "{label}");
                }
            }
        }
        assert_eq!(missed, Vec::<String>::new(), "these were published");
    }

    /// A pass planned over a head that another pass has replaced since writes nothing and commits nothing, so it neither takes the other's part name nor deletes the other's parts.
    #[test]
    fn a_pass_over_a_head_replaced_since_its_plan_is_refused() {
        let rows = grown();
        let refused = "windows-default.tsv.gz.head is not the head this pass was planned over";
        for prior in [true, false] {
            let directory = scratch(&format!("head-replaced-{prior}"));
            if prior {
                build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            }
            // One route has nothing written yet; the other has its head file staged, and a base where there is no prior head.
            let mut unwritten = planned(&directory, None);
            let mut staged = planned(&directory, None);
            let payload = payload_for(&unwritten, &directory, "fp-3", &table(0..4, "z"));
            take_rows(&mut staged, &directory, "fp-3", &table(0..9, "a"));
            build_pass(&directory, "fp-2", &rows, None);
            let left = contents(&directory);
            let refusal = take_windows(
                &mut Cursor::new(payload),
                &mut unwritten,
                &Counts::default(),
            )
            .expect_err("refused");
            assert!(matches!(refusal, Error::Head(_)));
            assert_eq!(refusal.to_string(), refused);
            assert!(contents(&directory) == left);
            let refusal = pack_config(&mut staged, "fp-3", "a digest", &Counts::default())
                .expect_err("refused");
            assert_eq!(refusal.to_string(), refused);
            for route in [&mut unwritten, &mut staged] {
                route.discard().expect("discarded");
            }
            assert!(contents(&directory) == left);
            assert_eq!(
                observed(&directory, CONFIG),
                Some(("fp-2".to_owned(), rows_of(&rows)))
            );
        }
    }

    /// A route that is given up deletes the files its own pass created and no others, once: a second discard, one of a route that wrote nothing, and one whose files' names another pass's files have taken delete nothing, and every later use of the route is refused.
    #[test]
    fn a_discarded_route_deletes_its_own_files_once_and_writes_no_more() {
        let counts = Counts::default();
        let directory = scratch("discard-owns-nothing");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let mut idle = planned(&directory, None);
        let mut replaced = planned(&directory, None);
        take_rows(&mut replaced, &directory, "fp-2", &table(0..4, "z"));
        for name in [
            replaced.part_name().expect("a name"),
            staged_head_file_name(),
        ] {
            swap(&directory.join(name), b"another pass's");
        }
        let left = contents(&directory);
        idle.discard().expect("discarded");
        assert!(contents(&directory) == left, "a route that wrote nothing");
        replaced.discard().expect("discarded");
        assert!(contents(&directory) == left, "a route whose files are gone");

        let directory = scratch("discard-terminal");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let left = contents(&directory);
        let mut route = planned(&directory, None);
        take_rows(&mut route, &directory, "fp-2", &table(0..4, "z"));
        route.discard().expect("discarded");
        assert!(route.staged.is_none() && route.part.is_none());
        assert!(contents(&directory) == left);
        let refused = "default: the pass is given up and writes no more";
        let alone = head_line(CONFIG, "fp-4", &grown());
        for refusal in [
            take_windows(&mut Cursor::new(alone.clone()), &mut route, &counts)
                .expect_err("refused"),
            pack_config(&mut route, "fp-4", "a digest", &counts).expect_err("refused"),
            restamp_config(&mut route, &alone, "fp-4", "a digest", &counts).expect_err("refused"),
        ] {
            assert!(matches!(refusal, Error::Value(_)));
            assert_eq!(refusal.to_string(), refused);
        }
        assert!(contents(&directory) == left);
        // Another pass commits a segment under the name the first one's had.
        build_pass(&directory, "fp-3", &grown(), None);
        let left = contents(&directory);
        assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
        assert!(contents(&directory) == left);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-3".to_owned(), rows_of(&grown())))
        );
    }

    /// A prior head of another configuration's output is refused where the route is made, before anything is staged: the head file would be one configuration's and the head another's.
    #[test]
    fn a_re_stamp_over_another_configuration_s_head_is_refused() {
        let directory = scratch("restamp-foreign");
        for config in [CONFIG, "ss03"] {
            let mut route = route_of(&directory, config).expect("a route");
            let payload = whole(config, "fp-1", &table(0..3, "a"));
            take_windows(&mut Cursor::new(payload), &mut route, &Counts::default()).expect("taken");
            pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect("committed");
        }
        let left = contents(&directory);
        let foreign = windows_head(&directory, "ss03").expect("a head");
        let refusal = restamped(CONFIG, &directory, foreign).expect_err("refused");
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(
            refusal.to_string(),
            "default: a re-stamp of windows-default.tsv.gz was given the head of windows-ss03.tsv.gz"
        );
        assert!(contents(&directory) == left);
    }

    /// A file a killed writer offered as the run's claim, still linked to it, keeps its bytes when a later writer has the killed one's process number and count: the later writer offers under another name, and the claim names its holder at every step.
    #[test]
    fn an_offer_under_a_name_already_taken_rewrites_no_claim() {
        let cycle = scratch("claim-offer-taken");
        let holder = cycle.clone();
        assert!(stopped_on(Step::ClaimLinked, move || {
            let _ = FoldClaims::new(&holder, Some("run-1")).claim(HOLDER, &Counts::default());
        }));
        let own = cycle.join(run_claim_name("run-1"));
        // The count is the process's, which the tests beside this one move too, so every name the claim below may come to is taken.
        let next = OFFERS.load(Ordering::Relaxed);
        let offers: Vec<PathBuf> = (next..next + 2048)
            .map(|count| {
                cycle.join(format!(
                    "{}.{}.{count}{STAGING_SUFFIX}",
                    run_claim_name("run-1"),
                    std::process::id()
                ))
            })
            .collect();
        for name in &offers {
            std::fs::hard_link(&own, name).expect("linkable");
        }
        let (claim, text) = (own.clone(), claim_text("run-1", HOLDER));
        let expected = text.clone();
        hook::set(move |step| {
            assert_eq!(
                std::fs::read_to_string(&claim).expect("a claim"),
                expected,
                "{step:?}"
            );
        });
        let holds = FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-ss03.tsv.gz", &Counts::default())
            .expect("claimed");
        hook::clear();
        assert!(!holds);
        assert_eq!(std::fs::read_to_string(&own).expect("a claim"), text);
        assert_eq!(
            std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
            text
        );
        for name in &offers {
            assert_eq!(std::fs::read_to_string(name).expect("an offer"), text);
        }
    }

    /// The holder of a run's fold deletes other runs' claims and what their writers offered or staged, by the names the writer gives them and no others.
    #[test]
    fn a_claim_deletes_only_what_a_writer_names() {
        let cycle = scratch("claim-cleanup");
        let earlier = run_claim_name("run-0");
        let own = run_claim_name("run-1");
        let removed = [earlier.clone(), format!("{earlier}.71.4.partial")];
        let mut kept = vec![
            format!("{earlier}.backup"),
            format!("{earlier}."),
            format!("{earlier}.71.partial"),
            format!("{earlier}.71.4.5.partial"),
            format!("{earlier}.71.x.partial"),
            format!("{earlier}..4.partial"),
            format!("{earlier}.71.4.partial.backup"),
            format!("{earlier}0"),
            format!("{own}.71.4.partial"),
            format!("{FOLD_CLAIM_NAME}.partial"),
        ];
        for name in removed.iter().chain(&kept) {
            std::fs::write(cycle.join(name), b"left").expect("writable");
        }
        assert!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim(HOLDER, &Counts::default())
                .expect("claimed")
        );
        kept.extend([FOLD_CLAIM_NAME.to_owned(), own]);
        kept.sort();
        assert_eq!(names(&cycle), kept);
    }

    /// A head that cannot be staged, here for a directory under its staging name, fails the pass with the previous head file still in place, the one the previous head records.
    #[test]
    fn a_head_that_cannot_be_staged_leaves_the_previous_head_file() {
        let directory = scratch("head-staging-fails");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let left = contents(&directory);
        let mut route = planned(&directory, None);
        take_rows(&mut route, &directory, "fp-2", &grown());
        let blocked = directory.join(format!(
            "{}{STAGING_SUFFIX}",
            head_name(&windows_output(CONFIG))
        ));
        std::fs::create_dir(&blocked).expect("makeable");
        let refusal = pack_config(&mut route, "fp-2", "a digest", &Counts::default())
            .expect_err("a head that cannot be staged");
        assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
        assert_eq!(
            read_head_line(&directory, CONFIG)
                .expect("the head file its head records")
                .1,
            head_line(CONFIG, "fp-1", &table(0..9, "a"))
        );
        std::fs::remove_dir(&blocked).expect("removable");
        route.discard().expect("discarded");
        assert!(contents(&directory) == left);
    }

    /// A payload's stream that breaks once its bytes are read, as a kernel's pipe does.
    struct Broken<'b>(&'b [u8]);

    impl Read for Broken<'_> {
        fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
            if self.0.is_empty() {
                return Err(std::io::ErrorKind::BrokenPipe.into());
            }
            self.0.read(out)
        }
    }

    const FAILED: &str = "default: the pass has failed and can only be discarded";

    /// Holds `route`, whose take, commit or re-stamp has failed, to the one call left to it: every other is refused by the state and changes nothing, and once it is discarded `directory` holds `before` and the pass after it commits.
    fn hold_failed(route: &mut Route, directory: &Path, before: &BTreeMap<String, Vec<u8>>) {
        let counts = Counts::default();
        assert_eq!(route.state(), RouteState::Failed);
        let left = contents(directory);
        let alone = head_line(CONFIG, "fp-2", &grown());
        for refusal in [
            pack_config(route, "fp-2", "a digest", &counts).expect_err("a failed pass commits"),
            take_windows(&mut Cursor::new(alone.clone()), route, &counts).expect_err("refused"),
            restamp_config(route, &alone, "fp-2", "a digest", &counts).expect_err("refused"),
        ] {
            assert_eq!(refusal.to_string(), FAILED);
        }
        assert!(contents(directory) == left);
        route.discard().expect("discarded");
        assert_eq!(route.state(), RouteState::Discarded);
        assert!(contents(directory) == *before);
        build_pass(directory, "fp-3", &grown(), None);
        assert_eq!(
            observed(directory, CONFIG),
            Some(("fp-3".to_owned(), rows_of(&grown())))
        );
    }

    /// A take that fails partway through the rows, on a segment route and on a base route, or while it looks for a first row, or by a panic, cannot be committed: the head line it staged is that of rows the pass never wrote. The previous generation still reads, its head file with it.
    #[test]
    fn a_take_that_fails_partway_cannot_be_committed() {
        for (name, fold, rows, panics) in [
            ("segment", false, true, false),
            ("base", true, true, false),
            ("head-alone", false, false, false),
            ("panic", false, true, true),
        ] {
            let directory = scratch(&format!("take-fails-{name}"));
            if fold {
                fold_due_tables(&directory);
            } else {
                build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            }
            let before = contents(&directory);
            let (previous, line) = (
                observed(&directory, CONFIG),
                read_head_line(&directory, CONFIG).expect("a head line"),
            );
            let mut route = planned(&directory, None);
            assert_eq!(route.kind == RouteKind::Base, fold, "{name}");
            let mut payload = payload_for(&route, &directory, "fp-2", &grown());
            if !rows {
                payload = head_line(CONFIG, "fp-2", &grown());
            }
            if panics {
                assert!(stopped_on(Step::PartStaging, || {
                    let _ =
                        take_windows(&mut Cursor::new(&payload), &mut route, &Counts::default());
                }));
                // The staging file is what a killed writer leaves, for the next plan to delete.
                let output = windows_output(CONFIG);
                assert_eq!(
                    remove_staging(&directory, &output).expect("removed"),
                    [format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1))]
                );
            } else {
                let refusal = take_windows(
                    &mut BufReader::with_capacity(16, Broken(&payload)),
                    &mut route,
                    &Counts::default(),
                )
                .expect_err("a payload that breaks");
                assert!(matches!(refusal, Error::Io { .. }), "{name}: {refusal}");
            }
            let refusal = pack_config(&mut route, "fp-2", "a digest", &Counts::default())
                .expect_err("a failed take commits");
            assert_eq!(refusal.to_string(), FAILED, "{name}");
            assert_eq!(observed(&directory, CONFIG), previous, "{name}");
            assert_eq!(
                read_head_line(&directory, CONFIG).expect("a head line"),
                line,
                "{name}"
            );
            hold_failed(&mut route, &directory, &before);
        }
    }

    /// A route takes one payload: a second take, a re-stamp and a fold over one that has taken its own are refused and change nothing, and the first payload still commits.
    #[test]
    fn a_route_takes_one_payload() {
        let directory = scratch("take-twice");
        fold_due_tables(&directory);
        let counts = Counts::default();
        // The fold is due and not claimed, so the route writes a segment.
        let mut route = route_of(&directory, CONFIG).expect("a route");
        assert_eq!(route.state(), RouteState::Planned);
        take_rows(&mut route, &directory, "fp-2", &grown());
        assert_eq!(route.state(), RouteState::Taken);
        let left = contents(&directory);
        let alone = head_line(CONFIG, "fp-3", &table(0..2, "z"));
        let mut routes = vec![route];
        let folded = claim_folds(
            &mut routes,
            &mut FoldClaims::new(&directory, None),
            SEGMENT_CAP,
            &counts,
        );
        let mut route = routes.remove(0);
        for refusal in [
            folded.expect_err("a fold over a written segment"),
            take_windows(&mut Cursor::new(alone.clone()), &mut route, &counts)
                .expect_err("a second payload"),
            restamp_config(&mut route, &alone, "fp-3", "a digest", &counts)
                .expect_err("a second head line"),
        ] {
            assert!(matches!(refusal, Error::Value(_)));
            assert_eq!(
                refusal.to_string(),
                "default: the pass has taken its payload and can only be committed or discarded"
            );
        }
        assert!(contents(&directory) == left);
        assert_eq!(
            (route.kind, route.state()),
            (RouteKind::Segment, RouteState::Taken)
        );
        pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
        assert_eq!(route.state(), RouteState::Committed);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&grown())))
        );
        assert_eq!(
            read_head_line(&directory, CONFIG).expect("a head line").1,
            head_line(CONFIG, "fp-2", &grown())
        );
    }

    /// A commit that fails, and a re-stamp that fails as it stages its head file or as it commits, leave the route to be discarded, though what stood in the way is gone: the pass is planned again, not tried again.
    #[test]
    fn a_commit_or_a_re_stamp_that_fails_is_not_tried_again() {
        let head = format!("{}{STAGING_SUFFIX}", head_name(&windows_output(CONFIG)));
        for (name, blocked, restamp) in [
            ("commit", &head, false),
            ("restamp-commit", &head, true),
            ("restamp-staging", &staged_head_file_name(), true),
        ] {
            let directory = scratch(&format!("not-again-{name}"));
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            let before = contents(&directory);
            let blocked = directory.join(blocked);
            let mut route = if restamp {
                let head = windows_head(&directory, CONFIG).expect("a head");
                restamped(CONFIG, &directory, head).expect("a route")
            } else {
                let mut route = planned(&directory, None);
                take_rows(&mut route, &directory, "fp-2", &grown());
                route
            };
            std::fs::create_dir(&blocked).expect("makeable");
            let failed = if restamp {
                let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
                restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default())
            } else {
                pack_config(&mut route, "fp-2", "a digest", &Counts::default())
            };
            let refusal = failed.expect_err("a directory under a staging name");
            assert!(matches!(refusal, Error::Io { .. }), "{name}: {refusal}");
            std::fs::remove_dir(&blocked).expect("removable");
            hold_failed(&mut route, &directory, &before);
        }
    }

    /// A writer stopped as its head is renamed into place leaves its route committed, so a discard afterward deletes nothing that head lists.
    #[test]
    fn a_route_stopped_at_its_commit_point_is_committed() {
        for restamp in [false, true] {
            let directory = scratch(&format!("stopped-at-commit-{restamp}"));
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            let rows = if restamp { table(0..9, "a") } else { grown() };
            let line = head_line(CONFIG, "fp-2", &rows);
            let mut route = if restamp {
                let head = windows_head(&directory, CONFIG).expect("a head");
                restamped(CONFIG, &directory, head).expect("a route")
            } else {
                let mut route = planned(&directory, None);
                take_rows(&mut route, &directory, "fp-2", &rows);
                route
            };
            assert!(stopped_on(Step::HeadRenamed, || {
                let counts = Counts::default();
                let _ = if restamp {
                    restamp_config(&mut route, &line, "fp-2", "a digest", &counts)
                } else {
                    pack_config(&mut route, "fp-2", "a digest", &counts)
                };
            }));
            assert_eq!(route.state(), RouteState::Committed);
            assert!(route.committed.is_some());
            let left = contents(&directory);
            route.discard().expect("discarded");
            assert!(contents(&directory) == left);
            assert_eq!(
                observed(&directory, CONFIG),
                Some(("fp-2".to_owned(), rows_of(&rows)))
            );
        }
    }

    /// A re-stamp over a part that is not the size its head records, whole before its route is made, is refused.
    #[test]
    fn a_re_stamp_over_a_part_of_another_size_is_refused() {
        let directory = scratch("restamp-size");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let name = base_name(&windows_output(CONFIG), 0);
        let mut bytes = std::fs::read(directory.join(&name)).expect("readable");
        bytes.push(0);
        std::fs::write(directory.join(&name), bytes).expect("writable");
        let left = contents(&directory);
        let head = windows_head(&directory, CONFIG).expect("a head");
        let mut route = restamped(CONFIG, &directory, head).expect("a route");
        let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
        let refusal = restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default())
            .expect_err("a part of another size");
        assert_eq!(
            refusal.to_string(),
            format!("{name} is not the file this pass wrote or was planned over")
        );
        route.discard().expect("discarded");
        assert!(contents(&directory) == left);
    }

    /// A head that does not parse is the one a pass was planned over only when the plan found it so: a pass planned over no head, over a head that read, or over one whose part did not is refused once a head that does not parse is in its place.
    #[test]
    fn a_pass_whose_head_stops_parsing_is_refused() {
        let refused = "windows-default.tsv.gz.head is not the head this pass was planned over";
        for (name, reason) in [
            ("no-head", Some(BaseReason::First)),
            ("a-head", None),
            ("a-damaged-part", Some(BaseReason::Unusable)),
            ("unparsed", Some(BaseReason::Unusable)),
        ] {
            for taken in [false, true] {
                let directory = scratch(&format!("head-unparsed-{name}-{taken}"));
                let path = windows_head_path(&directory, CONFIG);
                let damage = || std::fs::write(&path, b"no head").expect("writable");
                if name != "no-head" {
                    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
                }
                match name {
                    "a-damaged-part" => std::fs::write(
                        directory.join(base_name(&windows_output(CONFIG), 0)),
                        b"damaged",
                    )
                    .expect("writable"),
                    "unparsed" => damage(),
                    _ => {}
                }
                let mut route = planned(&directory, None);
                assert_eq!(route.reason, reason, "{name}");
                let payload = payload_for(&route, &directory, "fp-2", &grown());
                let take = |route: &mut Route| {
                    take_windows(&mut Cursor::new(&payload), route, &Counts::default())
                };
                if taken {
                    take(&mut route).expect("taken");
                }
                damage();
                let outcome = if taken {
                    pack_config(&mut route, "fp-2", "a digest", &Counts::default()).map(|_| ())
                } else {
                    take(&mut route).map(|_| ())
                };
                if name == "unparsed" {
                    outcome.expect("the head it was planned over");
                } else {
                    let refusal = outcome.expect_err("another head");
                    assert_eq!(refusal.to_string(), refused, "{name}, taken {taken}");
                }
            }
        }
    }

    /// A discard deletes the pass's files and not a link that has taken a name of theirs, though the link leads to the very file the pass wrote.
    #[test]
    fn a_discard_leaves_a_link_to_the_file_the_pass_wrote() {
        let directory = scratch("discard-link");
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let mut route = planned(&directory, None);
        take_rows(&mut route, &directory, "fp-2", &grown());
        for name in [route.part_name().expect("a name"), staged_head_file_name()] {
            let moved = directory.join(format!("moved {name}"));
            std::fs::rename(directory.join(&name), &moved).expect("renamable");
            std::os::unix::fs::symlink(&moved, directory.join(&name)).expect("linkable");
        }
        let left = contents(&directory);
        assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
        assert!(contents(&directory) == left);
    }

    /// A re-stamp's route folds nothing, however due its head's fold is: it is refused beside a route whose fold is due, before either claims the run's fold, and it still re-stamps.
    #[test]
    fn a_re_stamp_claims_no_fold() {
        let directory = scratch("restamp-fold");
        let (tables, cycle) = (directory.join("tables"), directory.join("cycle"));
        std::fs::create_dir(&tables).expect("makeable");
        fold_due_tables(&tables);
        let (head, _) = read_head_line(&tables, CONFIG).expect("a head line");
        assert!(fold_due(&head, SEGMENT_CAP));
        let mut routes = vec![
            planned_segment(&tables),
            restamped(CONFIG, &tables, head).expect("a route"),
        ];
        let refusal = claim_folds(
            &mut routes,
            &mut FoldClaims::new(&cycle, Some("run-1")),
            SEGMENT_CAP,
            &Counts::default(),
        )
        .expect_err("a re-stamp's fold");
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(
            refusal.to_string(),
            "default: the pass re-stamps its tables and folds nothing"
        );
        assert!(!cycle.exists(), "no fold is claimed");
        for route in &routes {
            assert_eq!(
                (route.kind, route.state()),
                (RouteKind::Segment, RouteState::Planned)
            );
        }
        let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
        restamp_config(
            &mut routes[1],
            &line,
            "fp-2",
            "a digest",
            &Counts::default(),
        )
        .expect("committed");
        assert_eq!(
            observed(&tables, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&table(0..9, "a"))))
        );
    }

    /// One configuration's route with no fold claimed.
    fn planned_segment(directory: &Path) -> Route {
        let route = route_of(directory, CONFIG).expect("a route");
        assert_eq!(route.kind, RouteKind::Segment);
        route
    }

    /// A pass whose head is replaced while it reads its rows is refused before its part takes its name, on a segment route and on a base route, and what the other pass committed is untouched.
    #[test]
    fn a_head_replaced_during_the_take_is_seen_before_the_part_is_named() {
        for prior in [true, false] {
            let directory = scratch(&format!("head-replaced-in-take-{prior}"));
            if prior {
                build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            }
            let mut route = planned(&directory, None);
            let payload = payload_for(&route, &directory, "fp-3", &table(0..4, "z"));
            let other = directory.clone();
            hook::set(move |step| {
                if step == Step::PartStaging {
                    build_pass(&other, "fp-2", &grown(), None);
                }
                assert_ne!(step, Step::PartRenamed, "the part took its name");
            });
            let taken = take_windows(&mut Cursor::new(payload), &mut route, &Counts::default());
            hook::clear();
            assert_eq!(
                taken.expect_err("another head").to_string(),
                "windows-default.tsv.gz.head is not the head this pass was planned over"
            );
            let left = contents(&directory);
            route.discard().expect("discarded");
            assert!(contents(&directory) == left);
            assert_eq!(
                observed(&directory, CONFIG),
                Some(("fp-2".to_owned(), rows_of(&grown())))
            );
        }
    }

    fn copy_directory(from: &Path, to: &Path) {
        std::fs::create_dir_all(to).expect("makeable");
        for name in names(from) {
            std::fs::copy(from.join(&name), to.join(&name)).expect("copyable");
        }
    }

    /// The other direction's half in this crate, as the module docstring says: under `AMS_WINDOWS_PARTS_REPLAY`, a directory holding `script.json`, it replays the script's passes, each configuration's payload read from the file the script names, into the script's `tables` directory, copies that directory after each pass under `passes/<number>`, makes the script's claims, and writes `done`. The script names each pass's routes as the Python writer took them, which this writer must take too, since a payload is the kernel's for one route.
    #[test]
    fn the_replay_the_environment_names() {
        let Some(directory) = std::env::var_os("AMS_WINDOWS_PARTS_REPLAY") else {
            return;
        };
        let directory = PathBuf::from(directory);
        let script: Value = serde_json::from_slice(
            &std::fs::read(directory.join("script.json")).expect("a script"),
        )
        .expect("a script is JSON");
        let tables = directory.join(text_of(&script["tables"]));
        let cycle = directory.join(text_of(&script["cycle"]));
        std::fs::create_dir_all(&tables).expect("makeable");
        let counts = Counts::from_env();
        let cap = usize::try_from(count_of(&script["cap"])).expect("a cap");
        for (number, pass) in script["passes"]
            .as_array()
            .expect("passes")
            .iter()
            .enumerate()
        {
            let entries = pass["configs"].as_array().expect("entries");
            let mut claims = FoldClaims::new(&cycle, pass["run"].as_str());
            let mut routes: Vec<Route> = entries
                .iter()
                .map(|entry| route_of(&tables, text_of(&entry["config"])).expect("a route"))
                .collect();
            claim_folds(&mut routes, &mut claims, cap, &counts).expect("claimed");
            for (entry, route) in entries.iter().zip(&mut routes) {
                let label = format!("pass {number}, {}", route.config);
                assert_eq!(json!(route.kind.name()), entry["route"], "{label}");
                assert_eq!(
                    json!(route.reason.map_or("", BaseReason::name)),
                    entry["reason"],
                    "{label}"
                );
                let payload =
                    File::open(directory.join(text_of(&entry["payload"]))).expect("a payload");
                let taken = take_windows(
                    &mut BufReader::with_capacity(1 << 20, payload),
                    route,
                    &counts,
                )
                .expect("taken");
                assert_eq!(json!(taken.received), entry["received"], "{label}");
            }
            for (entry, route) in entries.iter().zip(&mut routes) {
                pack_config(
                    route,
                    text_of(&entry["inputs"]),
                    text_of(&entry["digest"]),
                    &counts,
                )
                .expect("committed");
            }
            copy_directory(&tables, &directory.join("passes").join(number.to_string()));
        }
        for claim in script["claims"].as_array().expect("claims") {
            let holds = FoldClaims::new(
                &directory.join(text_of(&claim["cycle"])),
                claim["run"].as_str(),
            )
            .claim(text_of(&claim["output"]), &counts)
            .expect("claimed");
            assert_eq!(json!(holds), claim["holds"], "{claim}");
        }
        std::fs::write(directory.join("done"), b"").expect("writable");
    }
}
