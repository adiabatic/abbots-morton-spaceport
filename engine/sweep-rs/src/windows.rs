//! One configuration's windows output on disk, in the segment format of `engine/pipeline/row_delta.py` with the windows rows of `engine/pipeline/table.py`: its head ([`read_head`]), its head file ([`head_file`]), its parts opened and checked against the head ([`Output::open`]), and its materialized rows ([`Output::rows`]). The table diff ([`crate::table_diff`]) and the targeted sweep ([`crate::sweep_targeted`]) read the head, the snapshot checks and places the output ([`crate::snapshot`]), and the window diff streams its rows ([`crate::window_diff`]).
//!
//! **The head**, `windows-<config>.tsv.gz.head`, is one JSON object with exactly the fields `row_delta.Head.document` writes: its format, the output its file is named for, its generation and content as integers, its merge by key, its base and segments each exactly `row_delta.Part.document`'s fields and named for the output and the generation, and its stamps, which hold the `inputs` stamp as a string.
//!
//! **The head file**, `windows-<config>.head.json.gz`, is the one the head's `head_file` stamp names, by name, size and SHA-256 (`table._head_file_bytes`), and unpacks to one line ending in its newline that opens with the format's marker (`table.WINDOWS_MARKER`): the payload's head line as the crate wrote it.
//!
//! **The parts.** Every part the head lists is opened when the output is ([`Output::open`]), so a later build's deletes cannot reach it, and must be there at the size the head records (`row_delta.open_parts`).
//!
//! **The rows** ([`Output::rows`]) are the materialized form's (`table.materialized_windows`) past its head line and column line: the base, read past its own head line, which must open with the marker, and its column line, which must be the windows columns (`table.check_windows_header`), merged by key with the segments, each read past its header line, which must name its format, the output, the head's generation, its place in the head's list and a merge by key (`row_delta.check_segment_header`). The kernel's merge ([`ams_kernel::row_merge::KeyedMerge`]) merges them, which checks every row of every part, its key order and each part's row count against its head. Every part is read through [`crate::gzip::Reader`], the base, which holds nearly every row, on a thread of its own ([`crate::gzip::Ahead`]).
//!
//! **What this refuses that the Python readers read.** A head field that is not one `row_delta.Head.document` writes, a count written as a string, a head with no `inputs` stamp; a head file whose line does not open with the marker, or that holds more than one line; a base row out of key order past the base's last change, a part whose rows do not count to its head's `rows`, and a row with no line end; and a gzip part with zero padding after its last member. The writers write none of these.

use std::fs::File;
use std::io::{BufRead, BufReader, Read as _};
use std::path::{Path, PathBuf};

use crate::gzip;
use crate::pyform::sha256_hex;
use crate::reading::{count_of, file_name, list_of, record, string_of, unpacked, utf8};
use ams_kernel::row_merge::{BUFFER_BYTES, KeyedMerge};
use serde_json::{Map, Value};

/// `row_delta.HEAD_FORMAT` and `row_delta.SEGMENT_FORMAT`.
pub const HEAD_FORMAT: &str = "ams-row-delta-head/1";
pub const SEGMENT_FORMAT: &str = "ams-row-delta-segment/1";

/// `row_delta.MERGE_KEY`.
pub const MERGE_KEY: &str = "key";

/// `table.WINDOWS_MARKER`: the head line's opening, the format and a tab.
pub const WINDOWS_MARKER: &[u8] = b"# ams-windows/3\t";

/// The keys of the head line that `table._windows_of` reads without a default, and `certificates`, which the table diff ([`crate::table_diff`]) and the targeted sweep ([`crate::sweep_targeted`]) read.
pub(crate) const HEAD_LINE_KEYS: &[&str] = &[
    "config",
    "inputs",
    "cells",
    "rules",
    "identity_guard_rules",
    "cited_provenance",
    "deep_classes",
    "certificates",
];

/// `table.WINDOWS_COLUMN_LINE`.
pub const COLUMN_LINE: &[u8] =
    b"input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\n";

/// `table.INPUTS_STAMP`, `table.TABLE_DIGEST_STAMP` and `table.HEAD_FILE_STAMP`.
pub const INPUTS_STAMP: &str = "inputs";
/// `table.UNNAMED_INPUTS`: the inputs stamp of tables built from sources no fingerprint names, which no build's own stamp, which starts with a SHA-256, ever is.
pub const UNNAMED_INPUTS: &str = "unnamed-sources";
pub const TABLE_DIGEST_STAMP: &str = "table_digest";
pub const HEAD_FILE_STAMP: &str = "head_file";

/// The fields of a head (`row_delta.Head.document`) and of a part (`row_delta.Part.document`).
const HEAD_FIELDS: &[&str] = &[
    "format",
    "output",
    "generation",
    "content",
    "stamps",
    "base",
    "segments",
    "merge",
];
const PART_FIELDS: &[&str] = &["name", "size", "sha256", "rows", "rows_bytes"];
const HEAD_FILE_FIELDS: &[&str] = &["name", "size", "sha256"];

/// One configuration's windows output's name (`table.windows_output`).
pub fn output_name(config: &str) -> String {
    format!("windows-{config}.tsv.gz")
}

/// Its head's name (`table.windows_head_path`).
pub fn head_name(config: &str) -> String {
    format!("{}.head", output_name(config))
}

/// Its head file's name (`table.windows_head_file`).
pub fn head_file_name(config: &str) -> String {
    format!("windows-{config}.head.json.gz")
}

/// One part as a head lists it: its file name, its size on disk and its rows.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Part {
    pub name: String,
    pub size: u64,
    pub rows: u64,
}

/// A head, read as the module docstring says.
#[derive(Clone, Debug)]
pub struct Head {
    pub output: String,
    pub generation: u64,
    pub stamps: Map<String, Value>,
    pub inputs: String,
    pub base: Part,
    pub segments: Vec<Part>,
}

impl Head {
    /// The base, then each segment in order.
    pub fn parts(&self) -> impl Iterator<Item = &Part> {
        std::iter::once(&self.base).chain(&self.segments)
    }

    /// The string a stamp holds, or none.
    pub fn stamp(&self, name: &str) -> Option<&str> {
        self.stamps.get(name).and_then(Value::as_str)
    }
}

/// One part of a head (`row_delta.Part.parse`), which must be named `name`.
fn part_of(value: &Value, what: &str, name: &str) -> Result<Part, String> {
    let part = record(value, what, PART_FIELDS)?;
    if string_of(&part["name"], &format!("{what}.name"))? != name {
        return Err(format!("{what} is not named {name}"));
    }
    let size = count_of(&part["size"], &format!("{what}.size"))?;
    string_of(&part["sha256"], &format!("{what}.sha256"))?;
    let rows = count_of(&part["rows"], &format!("{what}.rows"))?;
    count_of(&part["rows_bytes"], &format!("{what}.rows_bytes"))?;
    Ok(Part {
        name: name.to_owned(),
        size,
        rows,
    })
}

/// The head at `head_path`, read and checked as the module docstring says.
pub fn read_head(head_path: &str) -> Result<Head, String> {
    parse_head(head_path, &utf8(head_path, unpacked(head_path)?)?)
}

/// A head's text, `text`, read from `head_path`, checked as the module docstring says.
pub fn parse_head(head_path: &str, text: &str) -> Result<Head, String> {
    let value: Value =
        serde_json::from_str(text).map_err(|error| format!("{head_path}: not JSON: {error}"))?;
    let head =
        record(&value, "the head", HEAD_FIELDS).map_err(|error| format!("{head_path}: {error}"))?;
    let at = |error: String| format!("{head_path}: {error}");
    if head["format"].as_str() != Some(HEAD_FORMAT) {
        return Err(at(format!("not an {HEAD_FORMAT} head")));
    }
    let Some(output) = file_name(head_path).strip_suffix(".head") else {
        return Err(at("a head's name ends in .head".to_owned()));
    };
    if head["output"].as_str() != Some(output) {
        return Err(at(format!(
            "the head names the output {}, not {output}",
            head["output"]
        )));
    }
    let generation = count_of(&head["generation"], "generation").map_err(at)?;
    count_of(&head["content"], "content").map_err(at)?;
    if head["merge"].as_str() != Some(MERGE_KEY) {
        return Err(at(format!(
            "the head merges its parts by {}",
            head["merge"]
        )));
    }
    let base = part_of(
        &head["base"],
        "base",
        &format!("{output}.{generation}.base"),
    )
    .map_err(at)?;
    let mut segments = Vec::new();
    for (number, segment) in (1usize..).zip(list_of(&head["segments"], "segments").map_err(at)?) {
        segments.push(
            part_of(
                segment,
                &format!("segment {number}"),
                &format!("{output}.{generation}.{number}.delta"),
            )
            .map_err(at)?,
        );
    }
    let Value::Object(stamps) = &head["stamps"] else {
        return Err(at("the head's stamps are not an object".to_owned()));
    };
    let inputs = match stamps.get(INPUTS_STAMP) {
        Some(Value::String(inputs)) => inputs.clone(),
        _ => return Err(at(format!("the head records no {INPUTS_STAMP} stamp"))),
    };
    Ok(Head {
        output: output.to_owned(),
        generation,
        stamps: stamps.clone(),
        inputs,
        base,
        segments,
    })
}

/// Why a head file is not the one its head's `head_file` stamp records.
pub enum HeadFileFault {
    /// The stamp is not `{name, size, sha256}`.
    Stamp(String),
    /// The stamp names another file.
    Unnamed,
    /// The file does not read.
    Read(String),
    /// Its size or SHA-256 is not the stamp's: the build that wrote it never committed a head over it.
    Uncommitted,
}

/// The raw bytes of the head file at `path`, checked against the name, size and SHA-256 the `head_file` stamp among `stamps` records (`table._head_file_bytes`). The one check of a head file in the crate: [`head_file`] and the table diff's reader word its faults each their own way.
pub fn checked_head_file(
    stamps: &Map<String, Value>,
    path: &Path,
) -> Result<Vec<u8>, HeadFileFault> {
    let null = Value::Null;
    let recorded = record(
        stamps.get(HEAD_FILE_STAMP).unwrap_or(&null),
        &format!("the {HEAD_FILE_STAMP} stamp"),
        HEAD_FILE_FIELDS,
    )
    .map_err(HeadFileFault::Stamp)?;
    if recorded["name"].as_str() != Some(file_name(&path.to_string_lossy())) {
        return Err(HeadFileFault::Unnamed);
    }
    let raw = std::fs::read(path)
        .map_err(|error| HeadFileFault::Read(format!("{}: {error}", path.display())))?;
    if recorded["size"].as_u64() != u64::try_from(raw.len()).ok()
        || recorded["sha256"].as_str() != Some(sha256_hex(&raw).as_str())
    {
        return Err(HeadFileFault::Uncommitted);
    }
    Ok(raw)
}

/// The raw bytes of `config`'s head file in `directory`, checked against its head's stamps ([`checked_head_file`]).
pub fn head_file(directory: &Path, config: &str, head: &Head) -> Result<Vec<u8>, String> {
    let name = head_file_name(config);
    checked_head_file(&head.stamps, &directory.join(&name)).map_err(|fault| match fault {
        HeadFileFault::Stamp(_) | HeadFileFault::Unnamed => {
            format!("{} names no head file {name}", head_name(config))
        }
        HeadFileFault::Read(error) => error,
        HeadFileFault::Uncommitted => format!(
            "{name} is not the head file its head records: the build that wrote it never committed"
        ),
    })
}

/// A head file's line, unpacked from its raw bytes: one line ending in its newline that opens with the marker.
pub fn head_line(name: &str, raw: &[u8]) -> Result<Vec<u8>, String> {
    let line = gzip::gunzip(raw).map_err(|error| format!("{name}: {error}"))?;
    let one_line = line.last() == Some(&b'\n') && !line[..line.len() - 1].contains(&b'\n');
    if !one_line {
        return Err(format!("{name} is not one line"));
    }
    if !line.starts_with(WINDOWS_MARKER) {
        return Err(format!("{name} is not an ams-windows/3 head line"));
    }
    Ok(line)
}

/// One configuration's windows output with its parts open ([`Output::open`]).
pub struct Output {
    pub directory: PathBuf,
    pub config: String,
    pub head: Head,
    /// The head file's raw bytes.
    pub head_file: Vec<u8>,
    files: Vec<File>,
}

impl Output {
    /// Reads `config`'s head in `directory` and its head file, and opens every part the head lists, each checked to be there at the size the head records.
    pub fn open(directory: &Path, config: &str) -> Result<Self, String> {
        let head_path = directory.join(head_name(config));
        let head = read_head(&head_path.to_string_lossy())?;
        let head_file = head_file(directory, config, &head)?;
        let mut files = Vec::new();
        for part in head.parts() {
            let path = directory.join(&part.name);
            let file = File::open(&path).map_err(|error| match error.kind() {
                std::io::ErrorKind::NotFound => format!("{} is missing", part.name),
                _ => format!("{}: {error}", path.display()),
            })?;
            let size = file
                .metadata()
                .map_err(|error| format!("{}: {error}", path.display()))?
                .len();
            if size != part.size {
                return Err(format!(
                    "{} is not the {} bytes its head records",
                    part.name, part.size
                ));
            }
            files.push(file);
        }
        Ok(Self {
            directory: directory.to_owned(),
            config: config.to_owned(),
            head,
            head_file,
            files,
        })
    }

    /// The head file's line ([`head_line`]).
    pub fn head_line(&self) -> Result<Vec<u8>, String> {
        head_line(&head_file_name(&self.config), &self.head_file)
    }

    /// The materialized rows past the head line and the column line, as the module docstring says.
    pub fn rows(self) -> Result<Rows, String> {
        let label = self.directory.join(&self.head.output);
        let label = label.to_string_lossy();
        let mut files = self.files.into_iter();
        let base_file = files.next().expect("a head lists a base");
        let mut base: Box<dyn BufRead> = Box::new(BufReader::with_capacity(
            BUFFER_BYTES,
            gzip::Ahead::new(base_file),
        ));
        let base_name = &self.head.base.name;
        skip_header(&mut base).map_err(|error| format!("{base_name}: {error}"))?;
        let mut segments: Vec<(Box<dyn BufRead>, u64)> = Vec::new();
        for ((number, part), file) in (1u64..).zip(&self.head.segments).zip(files) {
            let mut reader: Box<dyn BufRead> = Box::new(BufReader::with_capacity(
                BUFFER_BYTES,
                gzip::Reader::new(file),
            ));
            check_segment_header(&mut reader, &self.head, number)
                .map_err(|error| format!("{}: {error}", part.name))?;
            segments.push((reader, part.rows));
        }
        Ok(Rows {
            merge: KeyedMerge::new(&label, (base, self.head.base.rows), segments)?,
        })
    }
}

/// Reads past a base's head line and column line (`table.check_windows_header`), holding no more of the head line than one buffer.
fn skip_header(reader: &mut Box<dyn BufRead>) -> Result<(), String> {
    let mut marker = vec![0u8; WINDOWS_MARKER.len()];
    reader
        .read_exact(&mut marker)
        .map_err(|error| format!("not an ams-windows/3 enumeration ({error})"))?;
    if marker != WINDOWS_MARKER {
        return Err("not an ams-windows/3 enumeration".to_owned());
    }
    loop {
        let buffered = reader.fill_buf().map_err(|error| error.to_string())?;
        if buffered.is_empty() {
            return Err("the head line has no line end".to_owned());
        }
        if let Some(end) = buffered.iter().position(|byte| *byte == b'\n') {
            reader.consume(end + 1);
            break;
        }
        let length = buffered.len();
        reader.consume(length);
    }
    let mut columns = Vec::new();
    reader
        .read_until(b'\n', &mut columns)
        .map_err(|error| error.to_string())?;
    if columns != COLUMN_LINE {
        return Err(
            "window columns are not (input, left, lookahead1, lookahead2, lookahead3, lookahead4, outcome)"
                .to_owned(),
        );
    }
    Ok(())
}

/// Reads a segment's header line and checks it against the head that lists it as segment `number` (`row_delta.check_segment_header`).
fn check_segment_header(
    reader: &mut Box<dyn BufRead>,
    head: &Head,
    number: u64,
) -> Result<(), String> {
    let mut line = Vec::new();
    reader.read_until(b'\n', &mut line).map_err(|error| {
        format!(
            "segment {number} of {} is not a gzipped segment: {error}",
            head.output
        )
    })?;
    let header: Value = serde_json::from_slice(&line)
        .map_err(|error| format!("segment {number} has no header: {error}"))?;
    if header.get("format").and_then(Value::as_str) != Some(SEGMENT_FORMAT) {
        return Err(format!(
            "segment {number} is not an {SEGMENT_FORMAT} segment"
        ));
    }
    let (output, generation, segment) = (
        header.get("output").and_then(Value::as_str),
        header.get("generation").and_then(Value::as_u64),
        header.get("segment").and_then(Value::as_u64),
    );
    if (output, generation, segment)
        != (
            Some(head.output.as_str()),
            Some(head.generation),
            Some(number),
        )
    {
        return Err(format!(
            "{} lists segment {number} of generation {}, whose header names segment {} of generation {}",
            head.output,
            head.generation,
            header.get("segment").unwrap_or(&Value::Null),
            header.get("generation").unwrap_or(&Value::Null)
        ));
    }
    if header.get("merge").and_then(Value::as_str) != Some(MERGE_KEY) {
        return Err(format!(
            "{} merges by {MERGE_KEY}, and segment {number}'s header says it merges by {}",
            head.output,
            header.get("merge").unwrap_or(&Value::Null)
        ));
    }
    Ok(())
}

/// An output's materialized rows, each a window row line with its newline, in key order.
pub struct Rows {
    merge: KeyedMerge<'static>,
}

impl Rows {
    /// Writes the next row into `out` in place of what it held, and returns whether there was one.
    pub fn next_into(&mut self, out: &mut Vec<u8>) -> Result<bool, String> {
        self.merge.next_into(out)
    }
}
