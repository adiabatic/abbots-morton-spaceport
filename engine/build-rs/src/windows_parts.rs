//! The writer of a settlement configuration's windows rows and head file, which `engine/pipeline/row_delta.py` and the head-file half of `engine/pipeline/table.py` read: the library of this crate's table build driver ([`crate::table_build`]).
//!
//! **What is on disk.** `row_delta`'s module docstring states the segment format and `table`'s the head file; in brief, for the output `windows-<config>.tsv.gz` ([`windows_output`]) a directory holds the head `<output>.head`, one JSON document ([`Head::document`]) that names every part with its size and SHA-256 on disk, its rows and their unpacked bytes; the base `<output>.<gen>.base`, a whole payload gzipped; segments `<output>.<gen>.<n>.delta`, each a header line ([`segment_header`]) and the rows that differ, gzipped; and the head file `windows-<config>.head.json.gz`, the payload's head line gzipped, whose name, size and SHA-256 the head's `head_file` stamp records beside the build's `inputs` stamp and the table's `table_digest`.
//!
//! **Held to recorded passes.** Every head document is the text `json.dumps(…, indent=1)` writes and a newline, and every gzip header is `GzipFile`'s ([`gz`]). `engine/build-rs/tests/fixtures/windows-parts/` holds scripted passes with what each leaves, recorded from a writer in Python that packed with zlib, and the tests here run the same passes and compare all but the packed bytes, which are `miniz_oxide`'s, and with them the `size` and `sha256` a head records for each part and head file.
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
//! A writer stopped at any [`Step`] leaves a head that lists only whole parts: the previous head with its parts, or the new one. Both files the commit renames are whole before either moves, so a write that fails, for want of disk space say, leaves the previous head file and head in place, and the two renames are all that lies between the old state and the new. Between them the head file on disk is not the one the head records, so [`read_head_line`] refuses it as `table._head_file_bytes` does and the tables read as a missing build, while the rows still read through the head; the format names one head file a configuration, so the two renames cannot be one. A pass stopped there, or whose second rename fails, leaves the directory so. The next pass removes whatever a stopped one left. Nothing is synced to the disk before a rename, so the guarantee is against a stopped process, not against a power loss.
//!
//! **Staging files.** Every file this module makes is made by [`create_new`], which fails when the name is taken and follows no link. A staging name of the format's, which a killed writer may have left as anything, a link to a part among them, is unlinked first ([`create_staging`]), so nothing is written through it. A write that fails deletes its staging file, and so does a part's, a head's or a claim record's rename; the head file's staging file is the route's from the take on, and stays for `discard` when the commit fails.
//!
//! **What a commit checks.** Before either rename, [`pack_config`] holds the directory to what the pass knows of it, and a commit that finds a difference publishes nothing and deletes nothing. The head in place is the one the pass was planned over, which [`take_windows`] checks too, before it stages anything and again once the part's rows are read, just before the part takes its name. Every file the commit publishes is the one the pass knows by that name: the staged head file and the part as this pass wrote them, and each part of the prior head as the plan verified it, or, for a re-stamp, as the reuse check hashed it ([`Route::restamped`]), at the size the head records. A file is known by its device, its inode, its size and the time it was last written ([`FileId`]), since hashing a base again would read gigabytes. So a part that is removed, renamed over, or rewritten is found, and what is not found is a writer that rewrites one in place and leaves its size and its time as they were. The checks and the renames after them are separate calls, so they catch a pass that ran between this one's steps and not one that runs at the same moment: this module takes no lock, and the driver runs one pass over a directory at a time, as the cycle's pass lock has it.
//!
//! **The fold claim.** Under a cycle's run ([`CYCLE_RUN_ENV`]) the pass's one fold is claimed in the cycle's directory, which the caller names. The claim record is one file ([`FOLD_CLAIM_NAME`], `{"run": …, "output": …}`); a record of this run decides the claim. Without one, a writer makes the run's claim by linking a file it has written whole to a name only this run uses (the record's name, a dot and sixteen hexadecimal digits of the run's SHA-256), which fails when the name exists, so of any number of writers exactly one holds the pass's fold, and the rest read the holder from that file. The holder then writes the record and deletes other runs' claims; a holder stopped before it writes the record leaves that to the next writer that reads its claim, which writes the record for the holder whenever the record is not this run's. Each writer offers the claim and stages the record under names of its own (the run's claim's name, its process and a count, and the next count where a file has the name, since a killed writer of the same process number may have left its offer linked to the claim) and renames the record whole, so the holder and the writers that write the record for it never share a staging file and a reader finds the record whole at every moment; a writer killed between staging and renaming leaves that file, which the next run's holder deletes with the run's claim. The record of another run is the usual state when a run starts, and the files do not tell an earlier run's record from a later one's, so a writer of an earlier run that is still running when a later run has claimed would write its own run's record back over the later one's; the cycle's pass lock keeps two runs from overlapping.
//!
//! **Stricter than the Python reader.** [`parse_head`] takes only counts where `row_delta.parse_head` takes whatever `int()` takes, and only strings for a part's name and digest; a head, a segment's header and a claim are read with `serde_json`, which refuses what `json.loads` takes and no writer writes (a byte-order mark, `NaN`, a lone surrogate); a number a head or a header is held to must be written as an integer, where Python's `==` also takes `1.0` or `true` for 1; a segment's header line is read up to [`HEADER_LINE_LIMIT`] bytes; a count is at most 2^63 - 1, the highest this writer writes back, and this writer refuses a pass, before it stages anything, whose head would carry a generation or a content past it; a head file is unpacked whole by `crate::gzip`, which refuses a member no writer writes, where `table.read_head_line` reads its first line and no more; and [`GzReader`] refuses a second member or any byte after the first, which Python's reader reads on through, though no writer writes either. Each makes a head, a part or a head file that no writer wrote unusable here. For a part or a head file that costs a new base or a kernel run and nothing else. A head this reader refuses is treated as one that does not parse: every part of the output is deleted at the plan, before the new base is written, and the head stays in place until the commit replaces it, so until then a head of that kind that the Python reader does read (one with `"content": 0.0`, say) lists parts that are gone, and a pass stopped in between leaves it so for the next pass to replace. A part's name pattern takes ASCII digits where `\d` takes any decimal digit, so a file named with another script's digits is left where it is.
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
/// The segments at which an output's fold is due whatever their size.
pub const SEGMENT_CAP: usize = 16;
/// The segments past its cap at which an output folds whether or not it holds the pass's fold.
pub const FOLD_OVERRUN: usize = 5;
/// The variable that names the artifact cycle's run, which every process of a pass inherits.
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
/// What is added to a head file's name for its staging name.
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

    /// The head file's text: `json.dumps(head.document(), indent=1)` and a newline.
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

/// `head` with `part` as its next segment, its stamps replaced and its content moved.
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

    /// Counts that `output` was rewritten whole outside a fold or a first build.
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

/// A file that hashes and counts what is written to it, so a writer learns a part's size and SHA-256 without reading it back.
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

/// Writes one part, `name` under `directory`, through its staging file renamed to its name, and returns its [`Part`]. `fill` writes the part's lines into a gzip stream and returns the rows and their unpacked bytes. The gzip header names `gzip_name`, by default the part's own name; an empty `gzip_name` names no file, as a windows base does. A `fill` or a write that fails removes the staging file and leaves no part.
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

/// A segment's header line, its format, output, generation and number, and how it merges.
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

/// Whether the writer that finds `head` writes the next generation's base, once it holds the pass's fold. `cap` is the output's segment cap, [`SEGMENT_CAP`] for the windows rows.
pub fn fold_due(head: &Head, cap: usize) -> bool {
    !head.segments.is_empty()
        && (head.segment_rows_bytes() >= head.base.rows_bytes || head.segments.len() >= cap)
}

/// Whether `head` lists [`FOLD_OVERRUN`] segments past its cap, so its writer folds whether or not it holds the pass's fold.
pub fn fold_forced(head: &Head, cap: usize) -> bool {
    head.segments.len() >= cap.saturating_add(FOLD_OVERRUN)
}

/// The claim record's text.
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

/// A pass's fold claims as one process makes them: under a cycle's run, in the cycle's directory, as the module docstring says; outside one, held here, so the first output to claim holds the fold for this value's life.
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
                // The holder writes the record once its claim is made. One stopped before that leaves the record to the next writer that reads its claim, so every later writer of the run finds the holder in the record. The record of another run is written over, as the module docstring says.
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

/// Whether `name` is a base's or a segment's name of `output`, its digits ASCII.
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

/// Deletes every file under `directory` whose name `matches`, in name order, and returns their names. `step` is reached after each delete.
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

/// Deletes every base and segment of `output` under `directory` that `head` does not list, all of them with no head, and returns their names. A staging file is no part and is left.
pub fn remove_unlisted(
    directory: &Path,
    output: &str,
    head: Option<&Head>,
) -> Result<Vec<String>, Error> {
    remove_unlisted_at(directory, output, head, Step::UnlistedRemoved)
}

/// Deletes every staging file of `output`'s parts and head under `directory` and returns their names. Only a writer killed while it filled one leaves it. A writer calls this before it writes anything of `output`, while no other writer of `output` runs.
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

/// Puts `head` in place, the commit point, unless the head there already holds its text, and then deletes the parts it does not list, an older generation's and any a failed pass left. Returns the names deleted. It takes `head` at its word; [`pack_config`] checks the files a head lists before it commits.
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

/// The name one configuration's head file is staged under, which every stamped build of the configuration writes again.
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

/// `line`, one configuration's head line stamped `stamped`, stamped `inputs` instead, which is the line the kernel writes for the same table under `--inputs=<inputs>`, byte for byte. The kernel writes `config` and then `inputs` first, so the stamp has one place in the line; a line that does not open with this format's marker, `config` and `stamped` there is refused, and so is a value that is not printable ASCII without a quotation mark or a backslash, which JSON writes between quotation marks as it is.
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

/// The check for one part of `head`, `number` 0 for the base, named `name`, and `n` for segment `n`: reads past the lines before the part's rows in its unpacked `stream` and refuses them unless they are what `head` expects, the base's head line's marker and its column line ([`check_windows_header`]), or a segment's header line ([`check_segment_header`]). The plan runs it over every part ([`parts_read`]) and a driver runs it again as it feeds a part's rows on, so no feed refuses a part the plan let through.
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

/// Whether every open part passes its header check, each unpacking only the lines before its rows ([`strip_header`]). Every handle is left at its start. The plan runs it so that a part an earlier format wrote, which still hashes to its head, routes to a new base and fails no build.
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

/// How a configuration's rows are written this pass.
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

/// Why a route is a base.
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

/// One configuration's route through a pass: how its rows are written, decided from its head before anything is written, and what the pass has staged and written for it.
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

    /// The name this pass's part is written under, the next segment of the prior head's generation or the next generation's base.
    pub fn part_name(&self) -> Result<String, Error> {
        Ok(match (self.kind, &self.prior) {
            (RouteKind::Segment, Some(prior)) => {
                segment_name(&prior.output, prior.generation, prior.segments.len() + 1)
            }
            _ => base_name(&self.output(), self.next_generation()?),
        })
    }

    /// The head this pass commits, the prior head with the new segment, the prior head alone under this pass's stamps when no row differed, or the new base.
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

    /// Gives the pass up and deletes the files it created under names no head lists, the staged head file and the part. Each is deleted only while its name still names the file this pass wrote, so another pass's file under the same name stays. The route writes nothing afterward, and a second call deletes only what the first failed to. Once the pass's head is in place ([`Route::committed`]) the part is that head's, and this deletes nothing, whatever failed after the commit point.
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

/// One configuration's route before any fold is claimed, as step 1 of the module docstring says. A refusal that is no [`Error::Head`], a directory that does not list or a part that does not open among them, fails the pass.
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

/// The fold half of the plan: among `routes`, in configuration order, the ones whose fold is due claim the pass's fold, the one with the most segments first and then in the order given; the one that holds it becomes a base, and so does any at its overrun, and the rest stay segments and wait. A route that is past its plan, or a re-stamp's, is refused before any fold is claimed.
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

/// Writes one configuration's head file, its payload's head line gzipped with no name and no time, under its staging name, which [`pack_config`] renames into place. A write that fails leaves no staging file.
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

/// A payload's stream beside the count of the bytes read from it.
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

    /// Copies the rest of the payload into `stream` and returns the lines and bytes copied.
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

/// What a payload's reader kept of it: its head line, and how many bytes it received in all, which the driver holds to the count the kernel wrote before anything is committed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Taken {
    pub head: Vec<u8>,
    pub received: u64,
}

/// Gzips a whole payload into a windows base, `name` in `route`'s directory: `head`, which the reader has already taken, then the column line, checked, and the rest, whose lines are the base's rows. The gzip header names no file, so two builds of one table write one base whatever its name.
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

/// Reads one configuration's payload to its end, stages its head line as the head file, and writes the rest as `route` says, a base, or a segment under its header when some row differs, each under its own name, which no head lists until [`pack_config`]. An empty payload, from a kernel that never opened its pipe, writes nothing. A route that is not [`RouteState::Planned`] is refused; one whose take fails, wherever it fails, is left [`RouteState::Failed`]. Refused before anything is staged are a pass whose head would carry a generation or a content this reader refuses and one whose prior head is not the head in place, which is looked at again once the rows are read. Returns the head line and the bytes received.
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

/// The stamps [`pack_config`] commits a head under: the build's `inputs`, the kernel's `table_digest` over the table's own rows, and the head file's name, size and SHA-256. The size and the SHA-256 are `staged`'s, counted and hashed as this writer wrote the staged file, and they are the renamed file's, since [`pack_config`] refuses a staged file that is not the one this writer wrote.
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

/// Finishes one configuration's pass once the driver vouches for its payload, by renaming the head file its reader staged into place and committing the windows head over it and the part the reader wrote, as [`commit`] does. The head is made and staged whole, and the directory held to what the pass knows of it (the module docstring's "What a commit checks"), before the head file moves, so a head that cannot be made or written, or a file that is not the pass's, fails the commit with the previous head file and head still in place; its `head_file` stamp is of the bytes this writer staged ([`stamps`]). A base written because a head or a part did not read is counted as rewritten whole. It takes a route that is [`RouteState::Taken`] and leaves it [`RouteState::Committed`] from the moment the head is in place, whatever fails after it, and [`RouteState::Failed`] when the commit fails before that. Returns the head committed and the names the commit deleted.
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

/// The first half of a pass that reuses its tables: stages `line`, one configuration's head file line re-stamped with this build's `inputs` ([`restamped_head_line`]), as the head file of a pass that reuses its tables, for [`pack_config`] to commit the windows head over as it does for a build whose rows all came out the same. It is the pass's take: it takes a route that is [`RouteState::Planned`] and leaves it [`RouteState::Taken`], or [`RouteState::Failed`] when the line cannot be written.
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
mod tests;
