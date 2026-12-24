//! The review corpus build, `ams-sweep review-corpus <request> [--threads=N] [--lifeline=<path>]`: the whole output directory the review app reads, built in this process from one request. With `--lifeline` the process exits as soon as the pipe it names closes ([`watch`]), which is how the caller's end, by any signal, stops the build. `engine/review/review_corpus.py` writes the request, runs the subcommand and reads its answer for `engine/review/build.py`'s `build_table_diff`, whose command line the artifact cycle and `make review-build` run. This module specifies the build; `build.py`'s docstrings say what the corpus is for, and its contract checker (`build.check_output_dir`) reads the corpus this writes.
//!
//! **Request.** One JSON object, [`REQUEST_FORMAT`], with exactly these fields: `out`, the output directory; `snapshot`, the accepted snapshot's directory, which `snapshot.load` has checked, or null; `new`, the build directory; `after_font`, the new font; `spec`, the `ams-spec/1` dump `kernel_io.write_spec` writes, or null; `repo_root`, which the manifest's paths are relative to; `static_dir`, the app's files; `sweep_record`, where the accept's sweep writes its record, or null; `accept_method`, the sweep method a record must name; `context`, the letters of context the candidate scan puts around a changed letter; `batch_size`, a positive count; `alphabet`, the build alphabet's code points (`alphabet.ALPHABET`), each once; `repo_head`, the manifest's `repo_head`; `commit`, the commit the snapshot stands for, which the caller finds with `git log` (`snapshot.pointer_commit`), or null, which it is when `snapshot` is; `inputs_fingerprint`, exactly the `font_inputs`, `review_code` and `static` components of `fingerprint.table_diff_values`, which hash Python sources and the rune store; and `resolved`, the snapshot's directory (null exactly when `snapshot` is), the build's directory and the before and after fonts as the caller resolved them (`Path.resolve()`). Every path is written as Python's `str(Path)` writes it. The manifest names each of those four paths relative to `repo_root` when its resolved form lies under `repo_root`, the two compared component by component as given, and otherwise as the request names it; the crate resolves no path of its own, since its file system's spelling of a path, its case on macOS among others, need not be the one Python keeps.
//!
//! **What this computes.** The manifest's other components: `snapshot`, the SHA-256 of the snapshot's `snapshot.json`; `tables`, the `inputs` stamp every settled configuration's windows head records, and the head of the table for every combination of the stylistic sets where the build has one, or null when one does not read or two differ (`snapshot.tables_stamp`); and `accept_sweep`, which is the record's digest when the record at `sweep_record` applies to these inputs and found texts, and `sweep_record.NO_FINDS` otherwise ([`SweepRecord`]). The table diff runs in this process ([`crate::table_diff::answer_lines`]), and so does the candidate scan ([`crate::review_units::Finder::scan`], the only fan-out, `--threads` wide, one thread when the flag is absent and never more than the machine's available parallelism). `generated_at` is the latest modification time of the build's inputs ([`generated_at`]): the after font, the build's `kern.tsv` and kerning inventory, the accept sweep's record when one with finds applies, the snapshot's `snapshot.json`, and the settlement and join tables and windows head of each settled configuration and of the table for every combination, read as `datetime.fromtimestamp` reads a float timestamp, to the second, and after it `-` and the first eight hexadecimal digits of the SHA-256 of what those files hold, the `font_inputs` and the `review_code`. `baseline.commit` is the request's `commit`; the build runs no git.
//!
//! **Combinations of stylistic sets.** Where the snapshot and the build both hold the table for every combination ([`crate::sweep_targeted::EVERY_SET`]), the table diff and the scan read it too, for the units that no settled configuration shows ([`crate::combined`], [`crate::review_units`]). The manifest's `combinations` names the ones some unit is shown under, the fewest sets first, and its `table_rows` counts that table's changed rows under its own name. A unit shown under a combination has its badge worked out over the settled configurations and every combination, and any other unit over the settled configurations alone, so the badge says no more than was read. Where the fonts differ and the combinations are not compared, because a side lacks the table or the snapshot's does not say how it names each letter ([`crate::combined::Compared`]), a line of `font_changes.unshown` says that they are not checked and what mends it; and where they are compared and a changed rule of the table is shown by no unit, a line names its letters ([`crate::review_units::Finder::unseen`]).
//!
//! **Output.** The shards (`units/<class>.json`, each `json.dumps(list, indent=1)` and a newline, staged to `.partial` and renamed), both fonts under `fonts/`, the static app files and, last, `manifest.json`, once every fragment and the manifest's records of them pass the contract check ([`crate::review_check`]); then the `units/*.json` files no class lists are deleted. A corpus that fails the check ends the build with the check's errors, leaving the files written before it and no new manifest. A font or static file already holding the bytes it would get is left in place, and each font and static copy appends what it did to the artifact cycle's counts file for its pass when [`OUTPUT_COUNTS_ENV`] names one, as `output_sink` counts a copy.
//!
//! **Answer.** One JSON line, [`ANSWER_FORMAT`]: `{"format", "state": "unspelled"}` when a configuration changed and the request names no spec, which writes nothing, and the caller asks again with the spec; otherwise `{"format", "state": "built", "units", "rows", "batches", "snapshot", "texts", "scan_ms", "threads", "sweep_texts", "pruned", "unshown"}`: the corpus's totals, the snapshot's digest or null, the texts the scan shaped and its milliseconds, the scan's width, the accept's sweep's texts taken as candidates, the orphan shards deleted, sorted, and a line for each difference between the fonts that no unit shows, the manifest's `font_changes.unshown` ([`crate::review_corpus::rest`]).
//!
//! **What this refuses.** A sweep record whose key matches but writes its context otherwise than as an integer, which the accept's sweep never writes ([`crate::accept_sweep`]); a snapshot record whose digest, time or configurations are not what a take writes ([`crate::snapshot`]); a snapshot whose certificates and outcomes differ in count where a glyph changed; and what [`crate::review_units`] and [`crate::table_diff`] refuse. A refused input, a file that does not read or write and a corpus that fails its contract check exit 1 with the message that says which.

use std::collections::{BTreeMap, BTreeSet, HashSet};
use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::time::{Instant, UNIX_EPOCH};

use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::combined::{Combination, Compared};
use crate::pyform::{Json, hex, sha256_hex};
use crate::review_check::{self, Check};
use crate::review_fragment::{FragmentMeta, LETTERS, fragment, named_glyphs};
use crate::review_ink::{Fonts, GlyphChange};
use crate::review_units::{
    Certificate, CombinedTexts, ConfigCounts, ConfigDiff, Finder, Inventory, InventoryTexts,
    SETTLED_CONFIGS, SpecView, Subject, Text, Unit, certificate_witnesses, config_diff,
    glyph_units, kern_changes, kern_units, merge, read_kern,
};
use crate::sweep_targeted::EVERY_SET;

mod rest;
use rest::{Already, GlyphPairs, Rest, code_units, context_units, pair_units, set_units};

/// The value of every request's `format` key, which `review_corpus.REQUEST_FORMAT` writes.
pub const REQUEST_FORMAT: &str = "ams-review-corpus-request/1";

/// The value of every answer's `format` key, which `review_corpus.ANSWER_FORMAT` reads.
pub const ANSWER_FORMAT: &str = "ams-review-corpus-answer/1";

/// The manifest's `format` and `mode`, which the contract checker holds a corpus to (`build.MANIFEST_FORMAT`, `build.MODE`).
const MANIFEST_FORMAT: &str = "ams-review-manifest/2";
const MODE: &str = "table-diff";

/// `build.BUILD_COMMAND` and `build.SERVE_COMMAND`.
const BUILD_COMMAND: &str = "uv run python -m engine.review.build";
const SERVE_COMMAND: &str = "uv run python -m engine.review.serve";

/// `sweep_record.RECORD_FORMAT` and `sweep_record.NO_FINDS`.
const SWEEP_FORMAT: &str = "ams-review-accept-sweep/2";
const NO_FINDS: &str = "9e14762eeb3bdcf52df5a9ba5f31013088f5638e4583bd193facecb0dada3e3d";

/// The manifest's `feature_descriptions`: what each stylistic set README lists does, in shorter words, which the app shows beside a configuration badge's clause and the contract check requires of every clause's feature; `engine/test_review_corpus.py` holds a built manifest's to README's list.
const FEATURE_DESCRIPTIONS: [(&str, &str); 6] = [
    (
        "ss03",
        "let letters join to a full-size \u{b7}Tea at the x-height",
    ),
    (
        "ss04",
        "allow \u{b7}It to join at the baseline on both sides",
    ),
    (
        "ss05",
        "allow \u{b7}Tea to join at the baseline on both sides",
    ),
    (
        "ss06",
        "use gapped \u{b7}Owe (doesn\u{2019}t connect at the top)",
    ),
    (
        "ss07",
        "allow \u{b7}Owe\u{b7}Day to join at the x-height again",
    ),
    ("ss10", "suppress all joins for the wrapped letter(s)"),
];

/// How each machine check approves a unit, as the manifest's `machine_approved` record states it: ink identity ([`crate::review_ink`]'s placed outlines) and picture identity (its pixel cells).
const VERIFICATION_METHOD: &str = "Shaped with uharfbuzz in both shipped fonts (kerning disabled in both, so neither font's kerning enters the comparison) under every config in the unit's set; outlines decomposed with fontTools DecomposingRecordingPen, translated by the cumulative x_advance plus each glyph's x_offset/y_offset, sorted, and compared \u{2014} the placed ink is identical and the runs are as wide under every config, so only glyph names differ.";
const PICTURE_VERIFICATION_METHOD: &str = "Shaped with uharfbuzz in both shipped fonts, kern-neutral, under every config in the unit's set; each placed outline rasterized onto the PIXEL_SIZE grid under nonzero winding and the whole window's cells unioned per font \u{2014} both fonts paint exactly the same pixels in runs as wide under every config, so the only change is which glyph owns which pixel (an overlap removed at a junction, a stroke handed to a neighbor), which no reviewer can see. Refused, and left for a human, on any curved or off-grid outline or any off-grid placement.";

/// `build._FALLBACK_INDEX` with its commands filled in.
const FALLBACK_INDEX: &str = "<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n<title>AMS review corpus (placeholder)</title>\n</head>\n<body>\n<main>\n<h1>AMS review corpus</h1>\n<p>This is the generator's placeholder page: the static app sources were not present under <code>engine/review/static/</code> when this directory was built. The data payload is complete \u{2014} <a href=\"manifest.json\">manifest.json</a> plus the unit shards under <code>units/</code>, and both fonts under <code>fonts/</code>.</p>\n<p>Rebuild with <code>uv run python -m engine.review.build</code>; serve with <code>uv run python -m engine.review.serve</code>.</p>\n</main>\n</body>\n</html>\n";

/// One table-diff class: its id, the sidebar's title and summary, the explain panel's account of its units, and whether its units take a verdict.
struct DiffClass {
    id: &'static str,
    title: &'static str,
    summary: &'static str,
    why: &'static str,
    no_verdict: bool,
}

/// The classes in the sidebar's order within each section; `build.CLASS_IDS` names them for the contract checker.
const CLASSES: [DiffClass; 5] = [
    DiffClass {
        id: "joins",
        title: "Joins",
        summary: "Two settled cells meet differently: a pair the accepted build joins or breaks is gone, a new pair appears, or a pair's junction or extension moves.",
        why: "A join row is the junction and extension the tables give two adjacent cells. Each unit is one changed row with a text that holds the pair side by side in the font of each side the row exists on.",
        no_verdict: false,
    },
    DiffClass {
        id: "settlement",
        title: "Settlement",
        summary: "A letter settles to a different cell than in the accepted build after the same neighbor, or its rules changed with nothing visible.",
        why: "Each unit is one substitution, a letter after its left neighbor settling to another cell, found by shaping the certificates of the letter's rules and every text of at most three letters that holds it in both fonts. A letter whose rules changed and that no such text shows differently is a unit of its own, machine-approved when every candidate draws alike.",
        no_verdict: false,
    },
    DiffClass {
        id: "glyphs",
        title: "Glyphs",
        summary: "A glyph draws differently than in the accepted build, appeared or went; a character has another glyph; or a pair outside Quikscript is placed or composed differently, with the tables unchanged.",
        why: "Each unit is one glyph whose drawing differs or that only one font has, shown in the shortest certificate that settles to it, else its code point alone, else a kerning-inventory text that holds it, else its letters under the stylistic set that draws it; one character the two fonts give different glyphs; what a stylistic set does to one character; up to eight pairs of characters outside Quikscript that are placed or composed differently, drawn with kerning on; or up to eight texts of three characters in which a rule outside the letters' settling, such as the namer dot's, draws the middle one differently. Glyphs outside Quikscript are listed under the group non-quikscript.",
        no_verdict: false,
    },
    DiffClass {
        id: "kerning",
        title: "Kerning",
        summary: "A facing pair is kerned by another value than in the accepted build; judged in the kerning view.",
        why: "Each unit is one facing pair whose kern value moved, drawn with kerning on in its kerning-inventory text. Kern values are authored and judged in the kerning view (the header's Kerning button), so these take no verdict here.",
        no_verdict: true,
    },
    DiffClass {
        id: "provenance-only",
        title: "Provenance only",
        summary: "A letter's rules credit other records and settle as before; nothing to judge.",
        why: "These letters' settlement rows keep their keys, outcomes and joint flags and differ only in the records they name, so no text renders differently.",
        no_verdict: true,
    },
];

/// The review app's sections, in the order the manifest lists their classes (`audit.SECTIONS`).
const SECTIONS: [&str; 2] = ["open-questions", "no-review-needed"];

/// A class's section (`audit.class_section`).
fn class_section(no_verdict: bool, human_units: usize) -> &'static str {
    if no_verdict || human_units == 0 {
        SECTIONS[1]
    } else {
        SECTIONS[0]
    }
}

/// What `review-corpus` was asked for: the request (`-` for standard input), the scan's width, and the lifeline to watch, if any.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub request: &'a str,
    pub threads: Option<usize>,
    pub lifeline: Option<&'a str>,
}

/// Reads `review-corpus`'s arguments, returning `None` on a usage error: one positional, at most one `--threads=` with a positive count written in ASCII digits, and at most one `--lifeline=` naming a path.
pub fn plan(rest: &[String]) -> Option<Plan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut threads: Option<usize> = None;
    let mut lifeline: Option<&str> = None;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--lifeline=") {
            if path.is_empty() || lifeline.replace(path).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--threads=") {
            let count = (!value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit()))
                .then(|| value.parse::<usize>().ok())
                .flatten()
                .filter(|count| *count > 0)?;
            if threads.replace(count).is_some() {
                return None;
            }
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [request] = positionals[..] else {
        return None;
    };
    Some(Plan {
        request,
        threads,
        lifeline,
    })
}

/// Watches the lifeline at `path` ([`crate::lifeline::watch`]): when it closes, or SIGINT, SIGTERM or SIGHUP arrives, the process exits at once with [`crate::lifeline::EXIT`], wherever the build stands, so no corpus is finished for a caller that is gone. The manifest is the build's last file, so a build stopped this way leaves none.
fn watch(path: &str) -> Result<(), String> {
    crate::lifeline::watch(
        path,
        "review-corpus",
        "stopping before the manifest is written",
        "stopping with the manifest written",
    )
}

/// Builds the corpus the request asks for and writes the answer, watching the lifeline first when the plan names one ([`watch`]), so the build stops even while it waits for its request.
pub fn run(plan: &Plan<'_>) -> Result<(), String> {
    if let Some(path) = plan.lifeline {
        watch(path)?;
    }
    let text = crate::read_input(plan.request)?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    drop(text);
    let workers = plan
        .threads
        .unwrap_or(1)
        .min(ams_kernel::fanout::available_threads());
    let answer = build(&request, workers)?;
    crate::write_out(&format!("{}\n", answer.compact()))
}

// ---------------------------------------------------------------- the request

/// One parsed request.
#[derive(Debug, PartialEq, Eq)]
struct Request {
    out: String,
    snapshot: Option<String>,
    new: String,
    after_font: String,
    spec: Option<String>,
    repo_root: String,
    static_dir: String,
    sweep_record: Option<String>,
    accept_method: String,
    context: usize,
    batch_size: usize,
    alphabet: Vec<u32>,
    repo_head: String,
    commit: Option<String>,
    font_inputs: String,
    review_code: String,
    static_value: String,
    resolved: Resolved,
}

/// The paths the manifest names, as the caller resolved them (`Path.resolve()`).
#[derive(Debug, PartialEq, Eq)]
struct Resolved {
    snapshot: Option<String>,
    new: String,
    before_font: String,
    after_font: String,
}

const RESOLVED_FIELDS: [&str; 4] = ["snapshot", "new", "before_font", "after_font"];

const REQUEST_FIELDS: [&str; 17] = [
    "format",
    "out",
    "snapshot",
    "new",
    "after_font",
    "spec",
    "repo_root",
    "static_dir",
    "sweep_record",
    "accept_method",
    "context",
    "batch_size",
    "alphabet",
    "repo_head",
    "commit",
    "inputs_fingerprint",
    "resolved",
];

const PYTHON_COMPONENTS: [&str; 3] = ["font_inputs", "review_code", "static"];

fn fields<'v>(
    value: &'v Value,
    what: &str,
    names: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is not an object"));
    };
    if let Some(stray) = map.keys().find(|key| !names.contains(&key.as_str())) {
        return Err(format!(
            "{what} holds {stray:?}, which is not one of its fields"
        ));
    }
    if let Some(missing) = names.iter().find(|name| !map.contains_key(**name)) {
        return Err(format!("{what} has no {missing:?}"));
    }
    Ok(map)
}

fn text_field(map: &Map<String, Value>, name: &str) -> Result<String, String> {
    match &map[name] {
        Value::String(text) if !text.is_empty() => Ok(text.clone()),
        _ => Err(format!("{name} is not a non-empty string")),
    }
}

fn optional_text_field(map: &Map<String, Value>, name: &str) -> Result<Option<String>, String> {
    if map[name].is_null() {
        Ok(None)
    } else {
        text_field(map, name).map(Some)
    }
}

fn count_field(map: &Map<String, Value>, name: &str) -> Result<usize, String> {
    map[name]
        .as_u64()
        .and_then(|count| usize::try_from(count).ok())
        .ok_or_else(|| format!("{name} is not a count"))
}

fn parse_request(text: &str) -> Result<Request, String> {
    let value: Value = serde_json::from_str(text).map_err(|error| format!("not JSON: {error}"))?;
    let map = fields(&value, "the request", &REQUEST_FIELDS)?;
    if map["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!("the request is not an {REQUEST_FORMAT} document"));
    }
    let resolved = fields(&map["resolved"], "resolved", &RESOLVED_FIELDS)?;
    let resolved = Resolved {
        snapshot: optional_text_field(resolved, "snapshot")?,
        new: text_field(resolved, "new")?,
        before_font: text_field(resolved, "before_font")?,
        after_font: text_field(resolved, "after_font")?,
    };
    if resolved.snapshot.is_some() != map["snapshot"].is_string() {
        return Err("resolved.snapshot is not null exactly when snapshot is".to_owned());
    }
    if map["snapshot"].is_null() && !map["commit"].is_null() {
        return Err("commit names a commit for no snapshot".to_owned());
    }
    let components = fields(
        &map["inputs_fingerprint"],
        "inputs_fingerprint",
        &PYTHON_COMPONENTS,
    )?;
    let batch_size = count_field(map, "batch_size")?;
    if batch_size == 0 {
        return Err("batch_size is not a positive count".to_owned());
    }
    let Value::Array(points) = &map["alphabet"] else {
        return Err("alphabet is not a list".to_owned());
    };
    let mut alphabet = Vec::with_capacity(points.len());
    for point in points {
        let point = point
            .as_u64()
            .and_then(|point| u32::try_from(point).ok())
            .filter(|point| char::from_u32(*point).is_some())
            .ok_or("alphabet holds something other than a code point")?;
        if alphabet.contains(&point) {
            return Err(format!("alphabet lists U+{point:04X} twice"));
        }
        alphabet.push(point);
    }
    Ok(Request {
        out: text_field(map, "out")?,
        snapshot: optional_text_field(map, "snapshot")?,
        new: text_field(map, "new")?,
        after_font: text_field(map, "after_font")?,
        spec: optional_text_field(map, "spec")?,
        repo_root: text_field(map, "repo_root")?,
        static_dir: text_field(map, "static_dir")?,
        sweep_record: optional_text_field(map, "sweep_record")?,
        accept_method: text_field(map, "accept_method")?,
        context: count_field(map, "context")?,
        batch_size,
        alphabet,
        repo_head: text_field(map, "repo_head")?,
        commit: optional_text_field(map, "commit")?,
        font_inputs: text_field(components, "font_inputs")?,
        review_code: text_field(components, "review_code")?,
        static_value: text_field(components, "static")?,
        resolved,
    })
}

// ---------------------------------------------------------------- files

/// The SHA-256 of a file's bytes, streamed (`fingerprint.file_sha256`).
fn file_sha256(path: &Path) -> Result<String, String> {
    let mut file =
        std::fs::File::open(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let mut digest = sha2::Sha256::new();
    let mut buffer = vec![0u8; 1 << 18];
    loop {
        let read = file
            .read(&mut buffer)
            .map_err(|error| format!("{}: {error}", path.display()))?;
        if read == 0 {
            break;
        }
        digest.update(&buffer[..read]);
    }
    Ok(hex(&digest.finalize()))
}

/// A file's text, unpacked when its name ends in `.gz` (`reading::unpacked`).
fn read_text(path: &Path) -> Result<String, String> {
    let path = path.to_string_lossy();
    crate::reading::utf8(&path, crate::reading::unpacked(&path)?)
}

/// A path as the manifest names it: `resolved`, the path the caller resolved, relative to `root` when it lies under it, compared component by component as given, and otherwise `given`, the path as the request names it.
fn relative(given: &str, resolved: &str, root: &str) -> String {
    match Path::new(resolved).strip_prefix(root) {
        Ok(rest) if rest.as_os_str().is_empty() => ".".to_owned(),
        Ok(rest) => rest.to_string_lossy().into_owned(),
        Err(_) => given.to_owned(),
    }
}

/// Fills `path` with `.partial` added and renames it over `path`, so a reader gets the old bytes or the new ones and never a torn file, and returns the bytes written; a fill that fails leaves `path` as it was and removes the staging file.
fn replace_file(
    path: &Path,
    fill: impl FnOnce(&mut std::fs::File) -> Result<(), String>,
) -> Result<u64, String> {
    crate::atomic::replace(
        path,
        &crate::atomic::staging_path(path, "", ".partial"),
        false,
        fill,
    )
}

fn write_all(file: &mut std::fs::File, bytes: &[u8]) -> Result<(), String> {
    file.write_all(bytes).map_err(|error| error.to_string())
}

/// The variable that names the artifact cycle's counts file for its pass (`output_sink.OUTPUT_COUNTS_ENV`), which this process inherits.
pub const OUTPUT_COUNTS_ENV: &str = "AMS_OUTPUT_COUNTS";

/// What a copy into the corpus did with its target, as the pass's counts file names it (`output_sink`'s outcomes): written after the compare found other bytes or no file, written over a target that is not a regular file, which the compare never opens, or left in place holding the bytes it would get.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Outcome {
    Changed,
    Written,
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

/// Appends `<outcome>\t<bytes>` and a newline to the counts file [`OUTPUT_COUNTS_ENV`] names, when it names one, in one write opened for appending. It never creates the file, so a process that outlives its pass counts nothing, and a line that cannot be written is lost rather than failing the copy it counts.
fn count(outcome: Outcome, bytes: u64) {
    let Some(path) = std::env::var_os(OUTPUT_COUNTS_ENV).filter(|path| !path.is_empty()) else {
        return;
    };
    if let Ok(mut file) = std::fs::OpenOptions::new().append(true).open(path) {
        let _ = file.write_all(format!("{}\t{bytes}\n", outcome.name()).as_bytes());
    }
}

/// What copying over `target` does (`output_sink._compare`): [`Outcome::Kept`] when it is a regular file, of `size` bytes when a size is given, that `same` finds holds the new bytes, [`Outcome::Changed`] when it is missing or another regular file, and [`Outcome::Written`] when it is not a regular file, which it never opens.
fn compare(
    target: &Path,
    size: Option<u64>,
    same: impl FnOnce(&mut std::fs::File) -> Result<bool, String>,
) -> Result<Outcome, String> {
    let shown = |error: std::io::Error| format!("{}: {error}", target.display());
    let found = match std::fs::metadata(target) {
        Ok(found) => found,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Outcome::Changed),
        Err(error) => return Err(shown(error)),
    };
    if !found.is_file() {
        return Ok(Outcome::Written);
    }
    if size.is_some_and(|size| size != found.len()) {
        return Ok(Outcome::Changed);
    }
    match std::fs::File::open(target) {
        Ok(mut file) => Ok(if same(&mut file)? {
            Outcome::Kept
        } else {
            Outcome::Changed
        }),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(Outcome::Changed),
        Err(error) => Err(shown(error)),
    }
}

/// Whether an open file holds exactly `bytes`.
fn holds(file: &mut std::fs::File, bytes: &[u8]) -> Result<bool, String> {
    let mut held = Vec::with_capacity(bytes.len());
    file.read_to_end(&mut held)
        .map_err(|error| error.to_string())?;
    Ok(held == bytes)
}

/// Puts `bytes` at `target` through a staging file, unless `target` already holds them, and counts what it did.
fn write_kept(target: &Path, bytes: &[u8]) -> Result<(), String> {
    let size = u64::try_from(bytes.len()).expect("a length fits a u64");
    let outcome = compare(target, Some(size), |file| holds(file, bytes))?;
    if outcome == Outcome::Kept {
        count(Outcome::Kept, size);
        return Ok(());
    }
    let written = replace_file(target, |file| write_all(file, bytes))?;
    count(outcome, written);
    Ok(())
}

/// Copies `source` over `target` through a staging file, unless `target` already holds its bytes, and counts what it did.
fn copy_kept(source: &Path, target: &Path) -> Result<(), String> {
    let bytes = std::fs::read(source).map_err(|error| format!("{}: {error}", source.display()))?;
    write_kept(target, &bytes)
}

/// Writes `json.dumps(payload, indent=1)` and a newline to `path` through a staging file (`build._write_json`).
fn write_json(path: &Path, payload: &Json) -> Result<(), String> {
    let mut text = String::new();
    payload.indented(&mut text, 0);
    text.push('\n');
    replace_file(path, |file| write_all(file, text.as_bytes())).map(|_| ())
}

/// The static app files under `dir` relative to it, sorted, leaving out any path with a part that starts with a dot (`fingerprint.static_files`).
fn static_files(dir: &Path) -> Result<Vec<PathBuf>, String> {
    fn walk(root: &Path, at: &Path, found: &mut Vec<PathBuf>) -> Result<(), String> {
        let entries =
            std::fs::read_dir(at).map_err(|error| format!("{}: {error}", at.display()))?;
        for entry in entries {
            let entry = entry.map_err(|error| format!("{}: {error}", at.display()))?;
            if entry.file_name().to_string_lossy().starts_with('.') {
                continue;
            }
            let path = entry.path();
            let kind = entry
                .file_type()
                .map_err(|error| format!("{}: {error}", path.display()))?;
            if kind.is_dir() {
                walk(root, &path, found)?;
            } else if std::fs::metadata(&path).is_ok_and(|meta| meta.is_file()) {
                found.push(path.strip_prefix(root).expect("under the root").to_owned());
            }
        }
        Ok(())
    }
    let mut found = Vec::new();
    if dir.is_dir() {
        walk(dir, dir, &mut found)?;
    }
    found.sort();
    Ok(found)
}

/// Copies the static app files into `out`, and the fallback `index.html` when they hold none (`build.copy_static`), each left in place where it already holds the bytes it would get, and each counted.
fn copy_static(out: &Path, static_dir: &Path) -> Result<(), String> {
    let files = static_files(static_dir)?;
    for rel in &files {
        copy_kept(&static_dir.join(rel), &out.join(rel))?;
    }
    if !files.iter().any(|rel| rel == Path::new("index.html")) {
        write_kept(&out.join("index.html"), FALLBACK_INDEX.as_bytes())?;
    }
    Ok(())
}

/// The units per em of the font at `path`.
fn upem(path: &Path) -> Result<u16, String> {
    use read_fonts::TableProvider as _;
    let data = std::fs::read(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let font = read_fonts::FontRef::new(&data)
        .map_err(|error| format!("{}: not a font: {error}", path.display()))?;
    font.head()
        .map(|head| head.units_per_em())
        .map_err(|error| format!("{}: the head table: {error}", path.display()))
}

/// Copies one font into the corpus as `fonts/<name>` and returns its manifest record, `named` its `source`. The copy is checked against `expected`, the digest the build took when it loaded the font, so the units never describe a font other than the one shipped beside them, and one already there with that digest is left in place.
fn copy_font(
    source: &str,
    out: &Path,
    name: &str,
    family: &str,
    named: &str,
    expected: &str,
) -> Result<Json, String> {
    let target = out.join("fonts").join(name);
    let outcome = compare(&target, None, |_| {
        file_sha256(&target).map(|digest| digest == expected)
    })?;
    if outcome == Outcome::Kept {
        let size = std::fs::metadata(&target)
            .map_err(|error| format!("{}: {error}", target.display()))?
            .len();
        count(Outcome::Kept, size);
    } else {
        let written = replace_file(&target, |file| {
            let bytes = std::fs::read(source).map_err(|error| format!("{source}: {error}"))?;
            let digest = sha256_hex(&bytes);
            if digest != expected {
                return Err(format!(
                    "{source} changed between this build's load ({expected}) and its copy ({digest}), so the units would describe a font other than the one shipped beside them; rebuild the corpus"
                ));
            }
            write_all(file, &bytes)
        })?;
        count(outcome, written);
    }
    Ok(Json::Map(vec![
        ("file".into(), Json::str(format!("fonts/{name}"))),
        ("family".into(), Json::str(family)),
        ("source".into(), Json::str(named)),
        ("sha256".into(), Json::str(expected)),
        ("upem".into(), Json::Int(i64::from(upem(&target)?))),
    ]))
}

// ---------------------------------------------------------------- the stamps

/// The days since 1970-01-01 as a civil (year, month, day).
pub(crate) fn civil(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = u32::try_from(doy - (153 * mp + 2) / 5 + 1).expect("a day of the month");
    let month = u32::try_from(if mp < 10 { mp + 3 } else { mp - 9 }).expect("a month");
    let year = yoe + era * 400 + i64::from(month <= 2);
    (year, month, day)
}

/// A file's modification time as Python's `datetime.fromtimestamp(st_mtime, tz=utc)` reads it, to the second: the float `st_mtime`, its fraction rounded half to even to microseconds.
fn mtime_second(path: &Path) -> Option<i64> {
    let modified = std::fs::metadata(path).ok()?.modified().ok()?;
    let since = modified.duration_since(UNIX_EPOCH).ok()?;
    #[allow(clippy::cast_precision_loss)]
    let timestamp = since.as_secs() as f64 + f64::from(since.subsec_nanos()) * 1e-9;
    let whole = timestamp.trunc();
    let micros = (timestamp - whole) * 1e6;
    let mut rounded = micros.round();
    if (micros - rounded).abs() == 0.5 {
        rounded = 2.0 * (micros / 2.0).round();
    }
    #[allow(clippy::cast_possible_truncation)]
    let second = whole as i64;
    Some(if rounded >= 1e6 { second + 1 } else { second })
}

/// The manifest's `generated_at`: the latest modification time of the inputs that exist, as an ISO UTC time to the second, then `-` and the first eight hexadecimal digits of the SHA-256 of the name and the digest of each of those files and of `code`, the request's components that hash what the build reads and runs. The stamp is the corpus's identity: the app and the server take a verdict store stamped for this corpus as already carried onto it, the land carries the store onto a corpus by unit id only when the stamp moves, and a pass tells the open tabs to move only when the served stamp moves. So two builds of the same inputs write the same stamp, and it moves whenever an input's content does, an older file put in a newer one's place included, or the code that makes the units does.
fn generated_at(inputs: &[PathBuf], code: &[&str]) -> Result<String, String> {
    let latest = inputs
        .iter()
        .filter_map(|path| mtime_second(path))
        .max()
        .ok_or("none of the corpus's inputs exists")?;
    let (year, month, day) = civil(latest.div_euclid(86_400));
    let seconds = latest.rem_euclid(86_400);
    let mut held: Vec<Json> = Vec::new();
    for path in inputs.iter().filter(|path| path.exists()) {
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        held.push(Json::strs(&[name.into_owned(), file_sha256(path)?]));
    }
    held.push(Json::strs(code));
    let digest = sha256_hex(Json::List(held).compact().as_bytes());
    Ok(format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z-{}",
        seconds / 3600,
        seconds / 60 % 60,
        seconds % 60,
        &digest[..8]
    ))
}

/// One configuration's windows head in a build directory (`table.windows_head_path`).
fn windows_head(new: &str, config: &str) -> PathBuf {
    Path::new(new).join(format!("windows-{config}.tsv.gz.head"))
}

/// The build's tables' stamp (`snapshot.tables_stamp`): the `inputs` stamp every settled configuration's windows head records, and the head of the table for every combination where the build has one, or none when a settled configuration's head is missing, when the head file it records is, as after a table build that stopped once its kernel had started, when two heads differ, or when the stamp is that of sources no fingerprint names ([`crate::windows::UNNAMED_INPUTS`]). A head that is there and does not read ([`crate::windows::read_head`]) is refused, where `snapshot.tables_stamp` reads some such heads and takes others as no stamp.
pub(crate) fn tables_stamp(new: &str) -> Result<Option<String>, String> {
    let mut stamps: BTreeSet<String> = BTreeSet::new();
    for config in SETTLED_CONFIGS.into_iter().chain([EVERY_SET]) {
        let head = windows_head(new, config);
        if !head.exists() {
            if config == EVERY_SET {
                continue;
            }
            return Ok(None);
        }
        let read = crate::windows::read_head(&head.to_string_lossy())?;
        if crate::windows::head_file(Path::new(new), config, &read).is_err() {
            return Ok(None);
        }
        stamps.insert(read.inputs);
    }
    let only = (stamps.len() == 1).then(|| stamps.pop_first().expect("one stamp"));
    Ok(only.filter(|stamp| stamp != crate::windows::UNNAMED_INPUTS))
}

// ---------------------------------------------------------------- the snapshot and the sweep record

/// What the build reads of a snapshot's `snapshot.json`.
struct Snapshot {
    directory: String,
    record_path: PathBuf,
    digest: String,
    taken_at: Option<String>,
    configs: Vec<String>,
}

impl Snapshot {
    /// The snapshot's record, read through the crate's one reader of it ([`crate::snapshot::read_record`]).
    fn read(directory: &str) -> Result<Self, String> {
        let read = crate::snapshot::read_record(Path::new(directory))?;
        Ok(Self {
            directory: directory.to_owned(),
            record_path: Path::new(directory).join(crate::snapshot::RECORD_NAME),
            digest: read.digest().to_owned(),
            taken_at: read.taken_at().map(str::to_owned),
            configs: read.configs(),
        })
    }

    fn file(&self, name: &str) -> PathBuf {
        Path::new(&self.directory).join(name)
    }

    /// The cell each accepted settlement rule of `config` settles to, paired with its certificate's text, in rule order (`Snapshot.outcomes` beside `Snapshot.certificates`).
    fn outcome_texts(&self, config: &str) -> Result<Vec<(String, Option<Text>)>, String> {
        let table_path = self.file(&format!("settlement-{config}.tsv.gz"));
        let table = read_text(&table_path)?;
        let mut outcomes = Vec::new();
        for line in table.split_terminator('\n') {
            if line.starts_with('#') || line.starts_with("input\t") || line.trim().is_empty() {
                continue;
            }
            let fields: Vec<&str> = line.split('\t').collect();
            let outcome = fields
                .len()
                .checked_sub(3)
                .map(|at| fields[at])
                .ok_or_else(|| {
                    format!(
                        "{}: a rule of fewer than three fields",
                        table_path.display()
                    )
                })?;
            outcomes.push(outcome.to_owned());
        }
        let certificates_path = self.file(&format!("certificates-{config}.ndjson.gz"));
        let shown = certificates_path.display();
        let text = read_text(&certificates_path)?;
        let mut texts = Vec::new();
        for line in text.split_terminator('\n') {
            let record: Value = serde_json::from_str(line)
                .map_err(|error| format!("{shown}: not JSON: {error}"))?;
            let points = match record.get("text") {
                None | Some(Value::Null) => None,
                Some(Value::Array(points)) => Some(
                    points
                        .iter()
                        .map(|point| point.as_u64().and_then(|point| u32::try_from(point).ok()))
                        .collect::<Option<Text>>()
                        .ok_or_else(|| {
                            format!("{shown}: a certificate's text holds no code point")
                        })?,
                ),
                Some(_) => return Err(format!("{shown}: a certificate's text is not a list")),
            };
            texts.push(points);
        }
        if texts.len() != outcomes.len() {
            return Err(format!(
                "{shown} holds {} certificates for {} rules; take the snapshot again",
                texts.len(),
                outcomes.len()
            ));
        }
        Ok(outcomes.into_iter().zip(texts).collect())
    }
}

/// The accept sweep's record that applies to a build's inputs (`sweep_record.applicable`).
pub(crate) struct SweepRecord {
    path: PathBuf,
    /// The whole record as it reads.
    pub(crate) record: Map<String, Value>,
    key: Value,
    configs: Map<String, Value>,
    texts: Vec<(String, Vec<Text>)>,
}

impl SweepRecord {
    /// Whether a `configs` entry spells a text (`sweep_record._spells_a_text`).
    fn spells(value: &Value) -> Option<Text> {
        let text = value.as_str()?;
        text.split(':')
            .map(|part| {
                ((1..=6).contains(&part.len()) && part.bytes().all(|byte| byte.is_ascii_hexdigit()))
                    .then(|| u32::from_str_radix(part, 16).ok())
                    .flatten()
                    .filter(|point| !(0xD800..=0xDFFF).contains(point) && *point <= 0x10_FFFF)
            })
            .collect()
    }

    /// The record at `path` when its key is the key of these inputs, as `sweep_record.read` and `applicable` read it: none for no file, a file that does not read as an `ams-review-accept-sweep/2` document, or another key.
    pub(crate) fn applicable(
        path: Option<&str>,
        key: Option<crate::accept_sweep::Key<'_>>,
    ) -> Result<Option<Self>, String> {
        let (Some(path), Some(key)) = (path, key) else {
            return Ok(None);
        };
        let path = PathBuf::from(path);
        if !path.is_file() {
            return Ok(None);
        }
        let Ok(text) = std::fs::read_to_string(&path) else {
            return Ok(None);
        };
        let Ok(Value::Object(record)) = serde_json::from_str::<Value>(&text) else {
            return Ok(None);
        };
        if record.get("format").and_then(Value::as_str) != Some(SWEEP_FORMAT) {
            return Ok(None);
        }
        let (Some(Value::Object(found)), Some(Value::Object(configs))) =
            (record.get("key"), record.get("configs"))
        else {
            return Ok(None);
        };
        let mut texts = Vec::with_capacity(configs.len());
        for (config, values) in configs {
            let Value::Array(values) = values else {
                return Ok(None);
            };
            let Some(decoded) = values
                .iter()
                .map(Self::spells)
                .collect::<Option<Vec<Text>>>()
            else {
                return Ok(None);
            };
            texts.push((config.clone(), decoded));
        }
        if found.len() != key.len() || key.iter().any(|(name, _)| !found.contains_key(*name)) {
            return Ok(None);
        }
        if key
            .iter()
            .any(|(name, wanted)| !wanted.is_number() && found[*name] != *wanted)
        {
            return Ok(None);
        }
        for (name, wanted) in &key {
            let (Value::Number(wanted), held) = (wanted, &found[*name]) else {
                continue;
            };
            let wanted = wanted.as_u64().expect("the context is a count");
            let equal = match held {
                Value::Number(number) if number.as_u64().is_some() => {
                    number.as_u64() == Some(wanted)
                }
                Value::Number(number) if number.as_i64().is_some() => false,
                Value::Number(number) => {
                    #[allow(clippy::cast_precision_loss)]
                    let equal = number.as_f64() == Some(wanted as f64);
                    equal
                }
                Value::Bool(flag) => u64::from(*flag) == wanted,
                _ => false,
            };
            if !equal {
                return Ok(None);
            }
            if !held.is_u64() {
                return Err(format!(
                    "{}: the key's {name} is {held}, which the accept's sweep never writes, in a record that applies to these inputs otherwise; run the accept's sweep again",
                    path.display()
                ));
            }
        }
        Ok(Some(Self {
            path,
            record: record.clone(),
            key: Value::Object(found.clone()),
            configs: configs.clone(),
            texts,
        }))
    }

    fn has_finds(&self) -> bool {
        self.texts.iter().any(|(_, texts)| !texts.is_empty())
    }

    /// The `accept_sweep` component (`sweep_record.component`).
    fn component(record: Option<&Self>) -> Result<String, String> {
        let Some(record) = record.filter(|record| record.has_finds()) else {
            return Ok(NO_FINDS.to_owned());
        };
        let mut canonical = String::new();
        canonical.push_str("{\"configs\":");
        sorted_json(&Value::Object(record.configs.clone()), &mut canonical)?;
        canonical.push_str(",\"key\":");
        sorted_json(&record.key, &mut canonical)?;
        canonical.push('}');
        Ok(sha256_hex(canonical.as_bytes()))
    }

    fn texts_of(&self, config: &str) -> &[Text] {
        self.texts
            .iter()
            .find(|(known, _)| known == config)
            .map_or(&[], |(_, texts)| texts.as_slice())
    }
}

/// `json.dumps(value, sort_keys=True, separators=(",", ":"))` of a record's key or texts, which hold no float.
pub(crate) fn sorted_json(value: &Value, out: &mut String) -> Result<(), String> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Number(number) if number.is_i64() || number.is_u64() => {
            out.push_str(&number.to_string())
        }
        Value::Number(number) => {
            return Err(format!(
                "the accept sweep's record holds the number {number}, which it never writes"
            ));
        }
        Value::String(text) => out.push_str(&ams_kernel::emit::json_string(text)),
        Value::Array(items) => {
            out.push('[');
            for (at, item) in items.iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                sorted_json(item, out)?;
            }
            out.push(']');
        }
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            out.push('{');
            for (at, key) in keys.into_iter().enumerate() {
                if at > 0 {
                    out.push(',');
                }
                out.push_str(&ams_kernel::emit::json_string(key));
                out.push(':');
                sorted_json(&map[key], out)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- the units

/// What the units' build found beside its units: the combinations of stylistic sets with no table of their own, none where a side has no table for them, each configuration's counts, the glyphs that differ and moved kern pairs by kind, what no unit shows ([`Rest::lines`]), the sets that settle nothing and a unit is shown under, with their labels, and the scan's texts and time.
#[derive(Default)]
struct Found {
    units: Vec<Unit>,
    combinations: Vec<String>,
    counts: Vec<(String, ConfigCounts)>,
    glyphs: BTreeMap<String, usize>,
    kern: BTreeMap<String, usize>,
    unshown: Vec<String>,
    sets: Vec<(String, String)>,
    texts: usize,
    scan_ms: u128,
}

/// Whether the table diff left a configuration's rows changed or unspelled, which the build cannot read without the spec.
fn needs_spec(line: &[u8]) -> Result<bool, String> {
    let record: Value = serde_json::from_slice(line)
        .map_err(|error| format!("the table diff's answer: {error}"))?;
    Ok(matches!(
        record.get("state").and_then(Value::as_str),
        Some("changed" | "unspelled")
    ))
}

/// The units of a snapshot against a build, or none when a configuration changed and the request names no spec: each changed configuration's diff added to the finder as it streams, the candidate scan over all of them, then the glyph units of the glyphs the two fonts draw differently and the kern units of the facing pairs whose value moved, all merged ([`crate::review_units::merge`]).
fn find_units(
    request: &Request,
    snapshot: &Snapshot,
    sweep: Option<&SweepRecord>,
    workers: usize,
) -> Result<Option<(Found, Fonts)>, String> {
    let diff_request = crate::table_diff::request_for(
        Path::new(&snapshot.directory),
        &snapshot.configs,
        Path::new(&request.new),
    );
    let refused = |message: String| {
        crate::table_diff::remedied(message, Some(&snapshot.directory), &request.new)
    };
    let spec = match &request.spec {
        Some(path) => {
            let text = crate::read_input(path)?;
            let spec =
                ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{path}: {error}"))?;
            let view = SpecView::of(&spec);
            let compared = Compared::between(
                Path::new(&snapshot.directory),
                &snapshot.configs,
                Path::new(&request.new),
                spec,
                &view,
            )?;
            Some((view, compared))
        }
        None => {
            let mut unspelled = false;
            crate::table_diff::answer_lines(&diff_request, None, |line| {
                unspelled = needs_spec(line)?;
                Ok(!unspelled)
            })
            .map_err(refused)?;
            if unspelled {
                return Ok(None);
            }
            None
        }
    };
    let inventory = Inventory::load(&Path::new(&request.new).join("kern-inventory.json"))?;
    let inventory_texts: InventoryTexts =
        inventory.as_ref().map(Inventory::texts).unwrap_or_default();
    let fonts = Fonts::open(
        &snapshot.file("Senior-Regular.otf"),
        Path::new(&request.after_font),
    )?;
    let universe: Vec<String> = SETTLED_CONFIGS
        .iter()
        .map(|config| (*config).to_owned())
        .collect();
    let mut found = Found::default();
    let mut new_outcomes: Vec<(String, Vec<Certificate>)> = Vec::new();
    let mut finder: Option<Finder<'_>> = None;
    let mut combined = CombinedTexts::default();
    let holds = crate::table_diff::hold_combined(&snapshot.configs, Path::new(&request.new));
    let unchecked = match &spec {
        Some((_, compared)) => compared.unchecked().map(str::to_owned),
        None => crate::combined::unchecked(holds),
    };
    let combinations: &[Combination] = spec
        .as_ref()
        .map_or(&[], |(_, compared)| compared.combinations());
    combined.configs = combinations
        .iter()
        .map(|combination| combination.config.clone())
        .collect();
    found.combinations.clone_from(&combined.configs);
    if let Some((spec, _)) = &spec {
        let mut failure: Option<String> = None;
        crate::table_diff::answer_lines(&diff_request, request.spec.as_deref(), |line| {
            let record: Value = serde_json::from_slice(line)
                .map_err(|error| format!("the table diff's answer: {error}"))?;
            if record.get("state").and_then(Value::as_str) != Some("changed") {
                return Ok(true);
            }
            let diff: ConfigDiff = config_diff(&record)?;
            drop(record);
            let finder = finder.get_or_insert_with(|| {
                Finder::new(
                    spec,
                    &fonts,
                    &SETTLED_CONFIGS,
                    &inventory_texts,
                    request.context,
                )
            });
            let extra = |config: &str| sweep.map_or(&[][..], |sweep| sweep.texts_of(config));
            let every = diff.config == EVERY_SET;
            let added = if !every {
                finder.add_config(&diff, extra(&diff.config))
            } else if unchecked.is_none() {
                finder.add_combined(&diff, combinations.to_vec(), extra)
            } else {
                Ok(())
            };
            if let Err(error) = added {
                failure = Some(error);
                return Ok(false);
            }
            if every {
                combined.certificates.extend(diff.new_outcomes);
            } else if !diff.new_outcomes.is_empty() {
                new_outcomes.push((diff.config.clone(), diff.new_outcomes));
            }
            Ok(true)
        })
        .map_err(refused)?;
        if let Some(failure) = failure {
            return Err(failure);
        }
    }
    if let Some(finder) = &mut finder {
        let started = Instant::now();
        finder.scan(workers)?;
        found.scan_ms = started.elapsed().as_millis();
    }
    let mut changed_glyphs = fonts.glyph_changes()?;
    let redrawn = !changed_glyphs.is_empty();
    let anchors = changed_glyphs
        .iter()
        .any(|change| change.differs.contains(&"anchors"));
    let one_sided = fonts.one_sided()?;
    for change in changed_glyphs.iter().chain(&one_sided) {
        for kind in &change.differs {
            *found.glyphs.entry((*kind).to_owned()).or_default() += 1;
        }
    }
    let lone = !one_sided.is_empty();
    let named = finder.as_ref().map(Finder::named).unwrap_or_default();
    changed_glyphs.extend(
        one_sided
            .into_iter()
            .filter(|change| !named.contains(&change.name)),
    );
    let rest = if fonts.data(0) == fonts.data(1) {
        None
    } else {
        Some(Rest::open(&fonts)?)
    };
    let sets = rest
        .as_ref()
        .map(|rest| rest.sets(&universe))
        .unwrap_or_default();
    let mut extra: Vec<Unit> = Vec::new();
    let mut renamed: Vec<String> = Vec::new();
    if !changed_glyphs.is_empty() {
        let mut before: Vec<(String, Vec<Certificate>)> = Vec::new();
        for config in &snapshot.configs {
            if config == EVERY_SET {
                combined
                    .certificates
                    .extend(snapshot.outcome_texts(config)?);
            } else {
                before.push((config.clone(), snapshot.outcome_texts(config)?));
            }
        }
        let mut certificates = certificate_witnesses(&before, "before");
        certificates.extend(certificate_witnesses(&new_outcomes, "after"));
        let units = glyph_units(
            &changed_glyphs,
            &fonts,
            &universe,
            &sets,
            &certificates,
            &combined,
            &inventory_texts,
        )?;
        let (units, pairs) = without_renames(units);
        renamed = pairs;
        extra.extend(units);
    }
    let mut groups: Vec<HashSet<String>> = Vec::new();
    let mut kerned = GlyphPairs::new();
    let mut recoded = false;
    if let Some(rest) = &rest {
        let codes = code_units(&fonts, &universe)?;
        recoded = !codes.is_empty();
        extra.extend(codes);
        extra.extend(set_units(&fonts, &sets)?);
        let pairs = pair_units(&fonts, rest, &universe)?;
        let contexts = context_units(&fonts, rest, &universe)?;
        extra.extend(pairs.units.into_iter().chain(contexts.units));
        groups.extend(pairs.groups.into_iter().chain(contexts.groups));
        // Only a pair shaped with kerning on shows how two glyphs are kerned, so the contexts' pairs are left out.
        kerned = pairs.pairs;
    }
    let kern_rows = |path: &Path| {
        read_text(path)
            .and_then(|text| read_kern(&text, &path.to_string_lossy()))
            .map_err(refused)
    };
    let new_kern = Path::new(&request.new).join("kern.tsv");
    let new_rows = if new_kern.is_file() {
        kern_rows(&new_kern)?
    } else {
        Vec::new()
    };
    let old_rows = kern_rows(&snapshot.file("kern.tsv.gz"))?;
    let changed_kern = kern_changes(&old_rows, &new_rows);
    extra.extend(kern_units(
        &changed_kern,
        &universe,
        inventory.as_ref(),
        &new_rows,
    ));
    for (change, _, _) in &changed_kern {
        *found.kern.entry(change.bucket().to_owned()).or_default() += 1;
    }
    let mut unseen = None;
    let mut every_rows = false;
    match finder {
        Some(finder) => {
            found.units = finder.units(extra)?;
            every_rows = finder.combined_rows();
            unseen = finder.unseen(&found.units);
            found.texts = finder.counts.iter().map(|(_, counts)| counts.texts).sum();
            found.counts = finder.counts;
        }
        None => found.units = merge(extra),
    }
    if let Some(rest) = &rest {
        groups.extend(shown_glyphs(&found.units, &fonts)?);
        let already = Already {
            rows: every_rows
                || found.counts.iter().any(|(config, counts)| {
                    config != EVERY_SET
                        && (!counts.settlement.is_empty() || !counts.joins.is_empty())
                }),
            kern_rows: !changed_kern.is_empty(),
            redrawn: redrawn || lone || recoded,
            anchors,
            shown: groups,
            pairs: kerned,
            renamed,
        };
        found.unshown.extend(unchecked);
        found.unshown.extend(unseen);
        found.unshown.extend(rest.lines(&already, &universe)?);
        let used: Vec<String> = sets
            .into_iter()
            .filter(|set| found.units.iter().any(|unit| unit.configs.contains(set)))
            .collect();
        found.sets = rest.labels(&used);
    }
    Ok(Some((found, fonts)))
}

/// The units less the pairs of them that are one glyph renamed, each half with no text and drawn as the other, and those pairs as a line names them.
fn without_renames(units: Vec<Unit>) -> (Vec<Unit>, Vec<String>) {
    let lone = |unit: &Unit, kind: &str| match &unit.subject {
        Subject::Glyph(glyph) if unit.text.is_none() && glyph.differs == [kind] => {
            Some(glyph.clone())
        }
        _ => None,
    };
    let mut added: Vec<(usize, GlyphChange)> = units
        .iter()
        .enumerate()
        .filter_map(|(at, unit)| lone(unit, "added").map(|glyph| (at, glyph)))
        .collect();
    let mut dropped: HashSet<usize> = HashSet::new();
    let mut renamed = Vec::new();
    for (at, unit) in units.iter().enumerate() {
        let Some(old) = lone(unit, "removed") else {
            continue;
        };
        if let Some(twin) = added.iter().position(|(_, new)| new.new == old.old) {
            let (other, new) = added.remove(twin);
            dropped.extend([at, other]);
            renamed.push(format!("{} -> {}", old.name, new.name));
        }
    }
    let kept = units
        .into_iter()
        .enumerate()
        .filter(|(at, _)| !dropped.contains(at))
        .map(|(_, unit)| unit)
        .collect();
    (kept, renamed)
}

/// The glyphs each unit shows, as [`Already::shown`] lists them: each member's named glyphs, and under each configuration the glyphs its text's runs hold, with a set that settles nothing also the ones the text holds with it off and the ones its code points have.
fn shown_glyphs(units: &[Unit], fonts: &Fonts) -> Result<Vec<HashSet<String>>, String> {
    let mut groups: Vec<HashSet<String>> = Vec::new();
    let characters = [fonts.characters(0)?, fonts.characters(1)?];
    for unit in units {
        for part in unit.parts() {
            for (name, _) in named_glyphs(&part.subject) {
                groups.push(HashSet::from([name.to_owned()]));
            }
        }
        let Some(text) = &unit.text else { continue };
        let mut distinct: BTreeSet<BTreeSet<String>> = BTreeSet::new();
        for config in &unit.configs {
            let mut held: BTreeSet<String> = BTreeSet::new();
            let settles = config.split('+').all(|set| SETTLED_CONFIGS.contains(&set));
            let shaped = [config.as_str(), "default"];
            for config in &shaped[..if settles { 1 } else { 2 }] {
                let runs = fonts.runs(text, config, unit.kerning())?;
                held.extend(
                    runs.iter()
                        .flat_map(|run| run.names.iter().map(|&id| fonts.name(id).to_owned())),
                );
            }
            if !settles {
                held.extend(characters.iter().flat_map(|side| {
                    text.iter()
                        .filter_map(|point| side.points.get(point).cloned())
                }));
            }
            distinct.insert(held);
        }
        groups.extend(distinct.into_iter().map(|held| held.into_iter().collect()));
    }
    Ok(groups)
}

/// The rows a unit stands for, for its class's `row_count`: each changed table row by configuration, each glyph that differs, each other change of the font and each kern pair.
fn unit_rows(unit: &Unit, rows: &mut HashSet<(String, &'static str, String)>) {
    for (config, entries) in &unit.rows {
        for entry in entries {
            rows.insert((config.clone(), entry.table(), entry.label()));
        }
    }
    for part in unit.parts() {
        match &part.subject {
            Subject::Glyph(glyph) => {
                rows.insert(("font".to_owned(), "glyph", glyph.name.clone()));
            }
            Subject::Shown(shown) => {
                rows.insert(("font".to_owned(), "shown", shown.what.clone()));
            }
            Subject::Kern(kern) => {
                rows.insert((
                    "font".to_owned(),
                    "kern",
                    format!("{} + {}", kern.leading_side, kern.following_side),
                ));
            }
            _ => {}
        }
    }
}

/// A human unit's place in the triage order: its class's index, its group's families by code point, its text's length and code points, and its id.
type TriageKey = (usize, Vec<i64>, usize, Vec<u32>, String);

/// The sort key a corpus pages its human units in (`audit.triage_key`).
fn triage_key(
    class_index: usize,
    meta: &FragmentMeta,
) -> (usize, Vec<i64>, usize, Vec<u32>, String) {
    let ranks = meta
        .group
        .split(':')
        .map(|name| {
            LETTERS
                .iter()
                .find(|(_, family)| *family == name)
                .map_or(1_000_000, |(code, _)| i64::from(*code))
        })
        .collect();
    let codepoints = meta.codepoints.clone().unwrap_or_default();
    (
        class_index,
        ranks,
        codepoints.len(),
        codepoints,
        meta.id.clone(),
    )
}

// ---------------------------------------------------------------- the build

/// Builds the corpus the request asks for and returns the answer, as the module docstring says.
fn build(request: &Request, workers: usize) -> Result<Json, String> {
    let out = PathBuf::from(&request.out);
    std::fs::create_dir_all(&out).map_err(|error| format!("{}: {error}", out.display()))?;
    let snapshot = request
        .snapshot
        .as_deref()
        .map(Snapshot::read)
        .transpose()?;
    let before_font = snapshot.as_ref().map_or_else(
        || request.after_font.clone(),
        |snapshot| {
            snapshot
                .file("Senior-Regular.otf")
                .to_string_lossy()
                .into_owned()
        },
    );
    let before_digest = file_sha256(Path::new(&before_font))?;
    let after_digest = file_sha256(Path::new(&request.after_font))?;
    let tables = tables_stamp(&request.new).map_err(|message| {
        crate::table_diff::remedied(message, request.snapshot.as_deref(), &request.new)
    })?;
    let key = match (&snapshot, &tables) {
        (Some(snapshot), Some(tables))
            if !snapshot.digest.is_empty() && !tables.is_empty() && !after_digest.is_empty() =>
        {
            Some([
                ("snapshot", Value::String(snapshot.digest.clone())),
                ("tables", Value::String(tables.clone())),
                ("font", Value::String(after_digest.clone())),
                ("ordinary_context", Value::from(request.context)),
                ("method", Value::String(request.accept_method.clone())),
                (
                    "combinations",
                    Value::Bool(
                        crate::table_diff::hold_combined(
                            &snapshot.configs,
                            Path::new(&request.new),
                        ) == [true, true],
                    ),
                ),
            ])
        }
        _ => None,
    };
    let sweep = SweepRecord::applicable(request.sweep_record.as_deref(), key)?;
    let (found, fonts) = match &snapshot {
        Some(snapshot) => match find_units(request, snapshot, sweep.as_ref(), workers)? {
            Some((found, fonts)) => (found, Some(fonts)),
            None => {
                return Ok(Json::Map(vec![
                    ("format".into(), Json::str(ANSWER_FORMAT)),
                    ("state".into(), Json::str("unspelled")),
                ]));
            }
        },
        None => (Found::default(), None),
    };
    let digests = [before_digest.as_str(), after_digest.as_str()];
    write_corpus(
        request,
        &out,
        snapshot.as_ref(),
        sweep.as_ref(),
        found,
        fonts.as_ref(),
        &before_font,
        digests,
        tables,
        workers,
    )
}

/// Writes the shards, the fonts, the static files and the manifest, prunes the orphan shards, and returns the answer.
#[allow(clippy::too_many_arguments)]
fn write_corpus(
    request: &Request,
    out: &Path,
    snapshot: Option<&Snapshot>,
    sweep: Option<&SweepRecord>,
    found: Found,
    fonts: Option<&Fonts>,
    before_font: &str,
    [before_digest, after_digest]: [&str; 2],
    tables: Option<String>,
    workers: usize,
) -> Result<Json, String> {
    let universe: Vec<String> = SETTLED_CONFIGS
        .iter()
        .map(|config| (*config).to_owned())
        .collect();
    let is_combination = |config: &String| found.combinations.contains(config);
    let every: Vec<String> = universe
        .iter()
        .chain(&found.combinations)
        .cloned()
        .collect();
    let combinations: Vec<String> = found
        .combinations
        .iter()
        .filter(|config| found.units.iter().any(|unit| unit.configs.contains(config)))
        .cloned()
        .collect();
    let mut by_class: Vec<Vec<(Json, FragmentMeta)>> = CLASSES.iter().map(|_| Vec::new()).collect();
    let mut rows_by_class: Vec<HashSet<(String, &'static str, String)>> =
        CLASSES.iter().map(|_| HashSet::new()).collect();
    let mut ids_seen: HashSet<String> = HashSet::new();
    let unit_count = found.units.len();
    if let Some(fonts) = fonts {
        for unit in &found.units {
            let badged = if unit.configs.iter().any(is_combination) {
                &every
            } else {
                &universe
            };
            let (json, meta) = fragment(unit, fonts, badged)?;
            if !ids_seen.insert(meta.id.clone()) {
                return Err(format!(
                    "two table-diff units share the id {}: {}",
                    meta.id, meta.row_key
                ));
            }
            let class = CLASSES
                .iter()
                .position(|class| class.id == meta.class)
                .expect("every unit's class is a table-diff class");
            unit_rows(unit, &mut rows_by_class[class]);
            by_class[class].push((json, meta));
        }
    }
    let mut present: Vec<usize> = (0..CLASSES.len())
        .filter(|&class| !by_class[class].is_empty())
        .collect();
    let sections: Vec<&'static str> = (0..CLASSES.len())
        .map(|class| {
            class_section(
                CLASSES[class].no_verdict,
                by_class[class]
                    .iter()
                    .filter(|(_, meta)| !meta.needs_no_verdict())
                    .count(),
            )
        })
        .collect();
    present.sort_by_key(|&class| {
        SECTIONS
            .iter()
            .position(|section| *section == sections[class])
    });
    let mut human: Vec<(TriageKey, String)> = Vec::new();
    for (index, &class) in present.iter().enumerate() {
        for (_, meta) in &by_class[class] {
            if !meta.needs_no_verdict() {
                human.push((triage_key(index, meta), meta.id.clone()));
            }
        }
    }
    human.sort();
    let human_unit_ids: Vec<String> = human.into_iter().map(|(_, id)| id).collect();
    let position: std::collections::HashMap<&str, usize> = human_unit_ids
        .iter()
        .enumerate()
        .map(|(at, id)| (id.as_str(), at))
        .collect();
    let batch_size = request.batch_size;
    let descriptions = Json::Map(
        FEATURE_DESCRIPTIONS
            .iter()
            .map(|(tag, text)| ((*tag).to_owned(), Json::str(*text)))
            .chain(
                found
                    .sets
                    .iter()
                    .filter(|(tag, _)| FEATURE_DESCRIPTIONS.iter().all(|(known, _)| known != tag))
                    .map(|(tag, text)| (tag.clone(), Json::str(text))),
            )
            .collect(),
    );
    let batch_value = Json::int(batch_size);
    let mut check = Check::new(&descriptions, Some(&batch_value));
    let mut classes_meta: Vec<Json> = Vec::new();
    let mut machine_by_class: Vec<(&'static str, usize)> = Vec::new();
    let mut machine_rows = 0;
    let mut check_totals = [0usize; 2];
    let mut total_rows = 0;
    for &class in &present {
        let mut shard = std::mem::take(&mut by_class[class]);
        shard.sort_by(|left, right| left.1.id.cmp(&right.1.id));
        let checks = [
            shard.iter().filter(|(_, meta)| meta.ink_identical).count(),
            shard
                .iter()
                .filter(|(_, meta)| meta.picture_identical)
                .count(),
        ];
        let machine_count = shard
            .iter()
            .filter(|(_, meta)| meta.machine_approved())
            .count();
        let id = CLASSES[class].id;
        let name = format!("units/{id}.json");
        let batches: BTreeSet<usize> = shard
            .iter()
            .filter_map(|(_, meta)| position.get(meta.id.as_str()).map(|at| at / batch_size))
            .collect();
        let row_count = rows_by_class[class].len();
        total_rows += row_count;
        if machine_count > 0 {
            machine_by_class.push((id, machine_count));
            machine_rows += row_count;
        }
        check_totals[0] += checks[0];
        check_totals[1] += checks[1];
        let unit_total = shard.len();
        let meta = Json::Map(vec![
            ("id".into(), Json::str(id)),
            ("title".into(), Json::str(CLASSES[class].title)),
            ("summary".into(), Json::str(CLASSES[class].summary)),
            ("section".into(), Json::str(sections[class])),
            ("no_verdict".into(), Json::Bool(CLASSES[class].no_verdict)),
            ("why".into(), Json::str(CLASSES[class].why)),
            ("unit_count".into(), Json::int(unit_total)),
            ("row_count".into(), Json::int(row_count)),
            ("machine_approved_count".into(), Json::int(machine_count)),
            (
                "machine_checks".into(),
                Json::Map(vec![
                    ("ink_identical".into(), Json::int(checks[0])),
                    ("picture_identical".into(), Json::int(checks[1])),
                ]),
            ),
            ("shards".into(), Json::List(vec![Json::str(&name)])),
            (
                "batches".into(),
                Json::List(batches.into_iter().map(Json::int).collect()),
            ),
        ]);
        check.class(&meta, shard.iter().map(|(json, _)| json));
        write_json(
            &out.join(&name),
            &Json::List(shard.into_iter().map(|(json, _)| json).collect()),
        )?;
        classes_meta.push(meta);
    }
    let fonts_meta = Json::Map(vec![
        (
            "before".into(),
            copy_font(
                before_font,
                out,
                "before.otf",
                "AMS Review Before",
                &relative(
                    before_font,
                    &request.resolved.before_font,
                    &request.repo_root,
                ),
                before_digest,
            )?,
        ),
        (
            "after".into(),
            copy_font(
                &request.after_font,
                out,
                "after.otf",
                "AMS Review After",
                &relative(
                    &request.after_font,
                    &request.resolved.after_font,
                    &request.repo_root,
                ),
                after_digest,
            )?,
        ),
    ]);
    let mut inputs: Vec<PathBuf> = vec![
        PathBuf::from(&request.after_font),
        Path::new(&request.new).join("kern.tsv"),
        Path::new(&request.new).join("kern-inventory.json"),
    ];
    if let Some(sweep) = sweep.filter(|sweep| sweep.has_finds()) {
        inputs.push(sweep.path.clone());
    }
    if let Some(snapshot) = snapshot {
        inputs.push(snapshot.record_path.clone());
    }
    for config in SETTLED_CONFIGS.into_iter().chain([EVERY_SET]) {
        let new = Path::new(&request.new);
        inputs.push(new.join(format!("settlement-{config}.tsv")));
        inputs.push(new.join(format!("joins-{config}.tsv")));
        inputs.push(windows_head(&request.new, config));
    }
    let snapshot_component = snapshot
        .map(|snapshot| file_sha256(&snapshot.record_path))
        .transpose()?;
    let baseline = match snapshot {
        Some(snapshot) => Json::Map(vec![
            ("commit".into(), Json::opt_str(request.commit.clone())),
            ("taken_at".into(), Json::opt_str(snapshot.taken_at.clone())),
            ("digest".into(), Json::str(&snapshot.digest)),
            ("present".into(), Json::Bool(true)),
        ]),
        None => Json::Map(vec![
            ("commit".into(), Json::Null),
            ("taken_at".into(), Json::Null),
            ("digest".into(), Json::Null),
            ("present".into(), Json::Bool(false)),
        ]),
    };
    let alphabet_built = request
        .alphabet
        .iter()
        .filter(|point| LETTERS.iter().any(|(code, _)| code == *point))
        .count();
    let methods = [
        ("ink_identical", VERIFICATION_METHOD),
        ("picture_identical", PICTURE_VERIFICATION_METHOD),
    ];
    let counts_of = |map: &BTreeMap<String, usize>| {
        Json::Map(
            map.iter()
                .map(|(kind, count)| (kind.clone(), Json::int(*count)))
                .collect(),
        )
    };
    let batches = human_unit_ids.len().div_ceil(batch_size);
    let manifest = Json::Map(vec![
        ("format".into(), Json::str(MANIFEST_FORMAT)),
        ("mode".into(), Json::str(MODE)),
        (
            "generated_at".into(),
            Json::str(generated_at(
                &inputs,
                &[&request.font_inputs, &request.review_code],
            )?),
        ),
        ("repo_head".into(), Json::str(&request.repo_head)),
        (
            "inputs_fingerprint".into(),
            Json::Map(vec![
                ("snapshot".into(), Json::opt_str(snapshot_component)),
                ("tables".into(), Json::opt_str(tables)),
                ("font_inputs".into(), Json::str(&request.font_inputs)),
                ("review_code".into(), Json::str(&request.review_code)),
                ("static".into(), Json::str(&request.static_value)),
                (
                    "accept_sweep".into(),
                    Json::str(SweepRecord::component(sweep)?),
                ),
            ]),
        ),
        (
            "source".into(),
            Json::Map(vec![
                (
                    "snapshot".into(),
                    Json::opt_str(snapshot.map(|snapshot| {
                        relative(
                            &snapshot.directory,
                            request.resolved.snapshot.as_deref().unwrap_or_default(),
                            &request.repo_root,
                        )
                    })),
                ),
                (
                    "new".into(),
                    Json::str(relative(
                        &request.new,
                        &request.resolved.new,
                        &request.repo_root,
                    )),
                ),
            ]),
        ),
        ("baseline".into(), baseline),
        ("fonts".into(), fonts_meta),
        (
            "alphabet".into(),
            Json::Map(vec![
                ("built".into(), Json::int(alphabet_built)),
                ("total".into(), Json::int(LETTERS.len())),
            ]),
        ),
        ("configs".into(), Json::strs(&universe)),
        ("combinations".into(), Json::strs(&combinations)),
        ("feature_descriptions".into(), descriptions.clone()),
        ("batch_size".into(), Json::int(batch_size)),
        ("human_unit_ids".into(), Json::strs(&human_unit_ids)),
        (
            "totals".into(),
            Json::Map(vec![
                ("units".into(), Json::int(unit_count)),
                ("rows".into(), Json::int(total_rows)),
                ("batches".into(), Json::int(batches)),
            ]),
        ),
        (
            "machine_approved".into(),
            Json::Map(vec![
                (
                    "units".into(),
                    Json::int(machine_by_class.iter().map(|(_, count)| count).sum()),
                ),
                ("rows".into(), Json::int(machine_rows)),
                ("method".into(), Json::str(VERIFICATION_METHOD)),
                (
                    "by_class".into(),
                    Json::Map(
                        machine_by_class
                            .iter()
                            .map(|(class, count)| ((*class).to_owned(), Json::int(*count)))
                            .collect(),
                    ),
                ),
                (
                    "checks".into(),
                    Json::Map(
                        methods
                            .iter()
                            .zip(check_totals)
                            .map(|((check, method), total)| {
                                (
                                    (*check).to_owned(),
                                    Json::Map(vec![
                                        ("units".into(), Json::int(total)),
                                        ("rows".into(), Json::int(total)),
                                        ("method".into(), Json::str(*method)),
                                    ]),
                                )
                            })
                            .collect(),
                    ),
                ),
            ]),
        ),
        (
            "table_rows".into(),
            Json::Map(
                universe
                    .iter()
                    .chain([&EVERY_SET.to_owned()])
                    .filter_map(|config| {
                        found
                            .counts
                            .iter()
                            .find(|(known, _)| known == config)
                            .map(|(_, counts)| (config.clone(), counts.record()))
                    })
                    .collect(),
            ),
        ),
        (
            "font_changes".into(),
            Json::Map(vec![
                ("glyphs".into(), counts_of(&found.glyphs)),
                ("kern".into(), counts_of(&found.kern)),
                ("unshown".into(), Json::strs(&found.unshown)),
            ]),
        ),
        ("classes".into(), Json::List(classes_meta)),
        ("build_command".into(), Json::str(BUILD_COMMAND)),
        ("serve_command".into(), Json::str(SERVE_COMMAND)),
    ]);
    copy_static(out, Path::new(&request.static_dir))?;
    let errors = check.finish(&manifest);
    if !errors.is_empty() {
        return Err(review_check::failure(&errors));
    }
    {
        let held = crate::lifeline::hold();
        write_json(&out.join("manifest.json"), &manifest)?;
        crate::lifeline::committed(&held);
    }
    let pruned = prune_orphan_shards(out, &present)?;
    let sweep_texts = sweep.filter(|sweep| sweep.has_finds()).map_or(0, |sweep| {
        sweep.texts.iter().map(|(_, texts)| texts.len()).sum()
    });
    Ok(Json::Map(vec![
        ("format".into(), Json::str(ANSWER_FORMAT)),
        ("state".into(), Json::str("built")),
        ("units".into(), Json::int(unit_count)),
        ("rows".into(), Json::int(total_rows)),
        ("batches".into(), Json::int(batches)),
        (
            "snapshot".into(),
            Json::opt_str(snapshot.map(|snapshot| snapshot.digest.clone())),
        ),
        ("texts".into(), Json::int(found.texts)),
        (
            "scan_ms".into(),
            Json::int(usize::try_from(found.scan_ms).unwrap_or(usize::MAX)),
        ),
        ("threads".into(), Json::int(workers)),
        ("sweep_texts".into(), Json::int(sweep_texts)),
        ("pruned".into(), Json::strs(&pruned)),
        ("unshown".into(), Json::strs(&found.unshown)),
    ]))
}

/// Deletes the `units/*.json` files no present class lists and returns their names, sorted. It runs only after the manifest is written, so a build that stops leaves orphan files rather than a manifest that names a deleted shard.
fn prune_orphan_shards(out: &Path, present: &[usize]) -> Result<Vec<String>, String> {
    let units = out.join("units");
    if !units.is_dir() {
        return Ok(Vec::new());
    }
    let keep: HashSet<String> = present
        .iter()
        .map(|&class| format!("{}.json", CLASSES[class].id))
        .collect();
    let mut removed = Vec::new();
    let entries =
        std::fs::read_dir(&units).map_err(|error| format!("{}: {error}", units.display()))?;
    for entry in entries {
        let entry = entry.map_err(|error| format!("{}: {error}", units.display()))?;
        let name = entry.file_name().to_string_lossy().into_owned();
        let path = entry.path();
        if name.ends_with(".json")
            && !keep.contains(&name)
            && std::fs::metadata(&path).is_ok_and(|meta| meta.is_file())
        {
            std::fs::remove_file(&path).map_err(|error| format!("{}: {error}", path.display()))?;
            removed.push(name);
        }
    }
    removed.sort();
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::table_diff::remedied;

    /// A modification time to the second as `datetime.fromtimestamp(os.stat(path).st_mtime)` reads it, half a microsecond and less below a second rounding up, as CPython 3.15 rounded these on the M5 Pro MacBook Pro.
    #[test]
    fn a_modification_time_rounds_as_python_reads_it() {
        let directory = std::env::temp_dir().join(format!("ams-mtime-{}", std::process::id()));
        std::fs::create_dir_all(&directory).expect("a temporary directory");
        let path = directory.join("input");
        std::fs::write(&path, b"").expect("a file");
        for (nanos, second) in [
            (1_733_700_000_999_999_500u64, 1_733_700_001),
            (1_733_700_000_999_999_499, 1_733_700_001),
            (1_733_700_000_000_000_500, 1_733_700_000),
            (1_733_700_000_000_001_500, 1_733_700_000),
            (1_733_700_000_999_999_999, 1_733_700_001),
        ] {
            let time = UNIX_EPOCH + std::time::Duration::from_nanos(nanos);
            std::fs::File::options()
                .write(true)
                .open(&path)
                .and_then(|file| file.set_modified(time))
                .expect("the time sets");
            assert_eq!(mtime_second(&path), Some(second), "{nanos}");
        }
        let _ = std::fs::remove_dir_all(&directory);
        assert_eq!(
            generated_at(&[directory.join("gone")], &[])
                .err()
                .as_deref(),
            Some("none of the corpus's inputs exists")
        );
    }

    /// The stamp names the latest input's second, and moves with what an input holds or the code is while every time stays: an input replaced by an older file, or edited within one second, or a change to the units' making, is another corpus.
    #[test]
    fn a_stamp_moves_with_any_input() {
        let directory = scratch("stamp");
        let inputs = [
            directory.join("a"),
            directory.join("b"),
            directory.join("c"),
        ];
        let put = |path: &Path, text: &str, second: u64| {
            std::fs::write(path, text).expect("an input writes");
            std::fs::File::options()
                .write(true)
                .open(path)
                .and_then(|file| {
                    file.set_modified(UNIX_EPOCH + std::time::Duration::from_secs(second))
                })
                .expect("the time sets");
        };
        put(&inputs[0], "one", 1_733_700_000);
        put(&inputs[1], "two", 1_733_600_000);
        let stamp = |code: &str| generated_at(&inputs, &[code]).expect("a stamp");
        let first = stamp("code");
        assert!(
            first.starts_with("2024-12-08T23:20:00Z-") && first.len() == 29,
            "{first}"
        );
        assert_eq!(stamp("code"), first);
        assert_ne!(stamp("other code"), first);
        put(&inputs[1], "three", 1_733_500_000);
        let older = stamp("code");
        assert_ne!(older, first);
        assert_eq!(older[..20], first[..20]);
        put(&inputs[0], "won", 1_733_700_000);
        assert_ne!(stamp("code"), older);
        std::fs::remove_file(&inputs[1]).expect("an input goes");
        assert_ne!(stamp("code"), older);
        assert!(crate::verdict_store::safe_stamp(&first).is_ok());
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// A temporary directory of this test's own, cleared first.
    fn scratch(name: &str) -> PathBuf {
        let directory =
            std::env::temp_dir().join(format!("ams-review-corpus-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("a temporary directory");
        directory
    }

    /// A record applies only when every field of its key is these inputs', and its context is refused for a float or a boolean only in a record that otherwise applies.
    #[test]
    fn a_sweep_record_applies_to_its_key_alone() {
        let directory = scratch("sweep");
        let key = |context: u64| {
            Some([
                ("snapshot", Value::from("s")),
                ("tables", Value::from("t")),
                ("font", Value::from("f")),
                ("ordinary_context", Value::from(context)),
                ("method", Value::from("window-diff/3")),
                ("combinations", Value::from(true)),
            ])
        };
        let record = |context: Value, method: &str| {
            let path = directory.join(format!("{}-{context}.json", method.replace('/', "-")));
            let document = serde_json::json!({
                "format": SWEEP_FORMAT,
                "key": {"snapshot": "s", "tables": "t", "font": "f", "ordinary_context": context, "method": method, "combinations": true},
                "configs": {"default": ["E650:E652"]},
            });
            std::fs::write(&path, document.to_string()).expect("a record");
            path.to_string_lossy().into_owned()
        };
        let applies =
            SweepRecord::applicable(Some(&record(Value::from(2u64), "window-diff/3")), key(2))
                .expect("a record that reads");
        assert!(applies.is_some_and(|record| record.has_finds()));
        let other = record(serde_json::json!(2.0), "window-diff/1");
        assert!(matches!(
            SweepRecord::applicable(Some(&other), key(2)),
            Ok(None)
        ));
        for (context, wanted) in [(serde_json::json!(2.0), 2), (serde_json::json!(true), 1)] {
            let path = record(context, "window-diff/3");
            assert!(SweepRecord::applicable(Some(&path), key(wanted)).is_err());
        }
        assert!(matches!(
            SweepRecord::applicable(Some(&record(Value::from(3u64), "window-diff/3")), key(2)),
            Ok(None)
        ));
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// The stamp is the one every head records, the head of the table for every combination of the stylistic sets where there is one among them. It is none once one head file is gone, as a table build deletes them just before its kernel starts, none when two heads differ, and none for a scratch build's.
    #[test]
    fn a_stamp_is_given_only_for_whole_heads_of_named_sources() {
        let directory = scratch("stamps");
        let new = directory.to_string_lossy().into_owned();
        let stamp_all = |inputs: &str| {
            for config in SETTLED_CONFIGS {
                crate::table_diff::tests::head(&directory, config, inputs, "\"rules\":[]");
            }
        };
        stamp_all("stamp-1");
        assert_eq!(tables_stamp(&new), Ok(Some("stamp-1".to_owned())));
        let head_file = directory.join(crate::windows::head_file_name(SETTLED_CONFIGS[1]));
        std::fs::remove_file(head_file).expect("a head file");
        assert_eq!(tables_stamp(&new), Ok(None));
        stamp_all("stamp-1");
        crate::table_diff::tests::head(&directory, SETTLED_CONFIGS[1], "stamp-2", "\"rules\":[]");
        assert_eq!(tables_stamp(&new), Ok(None));
        stamp_all("stamp-1");
        crate::table_diff::tests::head(&directory, EVERY_SET, "stamp-1", "\"rules\":[]");
        assert_eq!(tables_stamp(&new), Ok(Some("stamp-1".to_owned())));
        crate::table_diff::tests::head(&directory, EVERY_SET, "stamp-2", "\"rules\":[]");
        assert_eq!(tables_stamp(&new), Ok(None));
        std::fs::remove_file(windows_head(&new, EVERY_SET)).expect("a head");
        stamp_all(crate::windows::UNNAMED_INPUTS);
        assert_eq!(tables_stamp(&new), Ok(None));
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// A build with no windows heads has no tables' stamp, and one with a head that does not read is refused.
    #[test]
    fn a_missing_head_gives_no_stamp_and_a_malformed_one_is_refused() {
        let directory = scratch("heads");
        let new = directory.to_string_lossy().into_owned();
        assert_eq!(tables_stamp(&new), Ok(None));
        for config in SETTLED_CONFIGS {
            std::fs::write(windows_head(&new, config), "{\"format\": 1}").expect("a head");
        }
        assert!(tables_stamp(&new).is_err());
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// A path the caller resolved under the checkout is named relative to it, compared as given, so a spelling the file system would fold is not folded; any other is named as the request names it.
    #[test]
    fn a_path_is_named_relative_to_the_checkout_as_resolved() {
        assert_eq!(relative("new", "/r/new", "/r"), "new");
        assert_eq!(relative("/r", "/r", "/r"), ".");
        assert_eq!(relative("../x/new", "/x/new", "/r"), "../x/new");
        assert_eq!(relative("/R/new", "/R/new", "/r"), "/R/new");
        assert_eq!(relative("/rr/new", "/rr/new", "/r"), "/rr/new");
    }

    /// A civil date from days since the epoch, the leap day and the turn of a century among them.
    #[test]
    fn days_are_civil_dates() {
        assert_eq!(civil(0), (1970, 1, 1));
        assert_eq!(civil(11_016), (2000, 2, 29));
        assert_eq!(civil(20_065), (2024, 12, 8));
        assert_eq!(civil(-1), (1969, 12, 31));
    }

    /// The table diff's refusals gain what mends them where they name a file of the build or the snapshot and say nothing of their own.
    #[test]
    fn a_refusal_names_its_mend() {
        assert_eq!(
            remedied("b/x: bad".to_owned(), Some("s"), "b"),
            "b/x: bad; rebuild it with `uv run python -m engine.pipeline.run_build`"
        );
        assert_eq!(
            remedied("s/x: bad".to_owned(), Some("s"), "b"),
            "s/x: bad; take the snapshot again"
        );
        assert_eq!(
            remedied(
                "b/x: bad; take the snapshot again".to_owned(),
                Some("s"),
                "b"
            ),
            "b/x: bad; take the snapshot again"
        );
        assert_eq!(remedied("other".to_owned(), Some("s"), "b"), "other");
    }

    /// The key and texts of a record are written with their keys sorted and no float.
    #[test]
    fn a_record_is_written_with_sorted_keys() {
        let value: Value =
            serde_json::from_str(r#"{"b":[1,"·"],"a":{"d":null,"c":true}}"#).expect("JSON");
        let mut out = String::new();
        sorted_json(&value, &mut out).expect("no float");
        assert_eq!(out, r#"{"a":{"c":true,"d":null},"b":[1,"\u00b7"]}"#);
        assert!(sorted_json(&serde_json::json!(2.5), &mut String::new()).is_err());
    }

    /// A font copy is checked against the digest the build took when it loaded the font: a font that moved since is refused, naming it, and the copy already there stays as it was with no staging file beside it, so the units never describe a font other than the one shipped beside them. A copy of the font the digest names is written once and then left in place.
    #[test]
    fn a_font_that_moved_since_load_is_refused_and_the_copy_left_as_it_was() {
        let directory = scratch("font-copy");
        let fonts = directory.join("fonts");
        std::fs::create_dir_all(&fonts).expect("a fonts directory");
        std::fs::write(fonts.join("after.otf"), b"the font the units describe").expect("a copy");
        let moved = directory.join("moved.otf");
        std::fs::write(&moved, b"a font that moved since the build loaded it").expect("a font");
        let moved = moved.to_string_lossy().into_owned();
        let refused = copy_font(
            &moved,
            &directory,
            "after.otf",
            "AMS Review After",
            "moved.otf",
            &"0".repeat(64),
        )
        .expect_err("a moved font is refused");
        assert!(
            refused.contains(&moved) && refused.contains("rebuild the corpus"),
            "{refused}"
        );
        assert_eq!(
            std::fs::read(fonts.join("after.otf")).expect("the copy reads"),
            b"the font the units describe"
        );
        assert!(!fonts.join("after.otf.partial").exists());
        let font = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/review-corpus/new/Senior-Regular.otf");
        let font = font.to_string_lossy().into_owned();
        let digest = file_sha256(Path::new(&font)).expect("the font reads");
        let record = copy_font(
            &font,
            &directory,
            "before.otf",
            "AMS Review Before",
            "new/Senior-Regular.otf",
            &digest,
        )
        .expect("the font copies");
        assert_eq!(
            record.get("sha256").and_then(Json::as_str),
            Some(digest.as_str())
        );
        let first = std::fs::metadata(fonts.join("before.otf"))
            .expect("the copy")
            .modified()
            .expect("a time");
        copy_font(
            &font,
            &directory,
            "before.otf",
            "AMS Review Before",
            "new/Senior-Regular.otf",
            &digest,
        )
        .expect("the font copies again");
        assert_eq!(
            std::fs::metadata(fonts.join("before.otf"))
                .expect("the copy")
                .modified()
                .expect("a time"),
            first
        );
        let _ = std::fs::remove_dir_all(&directory);
    }

    /// A request names its files, its scan's context, its batch size and its alphabet, the snapshot's commit, and the three components Python computes; anything else is refused, a commit with no snapshot among it.
    #[test]
    fn a_request_is_read_strictly() {
        let document = serde_json::json!({
            "format": REQUEST_FORMAT, "out": "o", "snapshot": null, "new": "n", "after_font": "n/f.otf",
            "spec": null, "repo_root": "/r", "static_dir": "s", "sweep_record": null,
            "accept_method": "window-diff/3", "context": 2, "batch_size": 300, "alphabet": [32, 58960],
            "repo_head": "abc", "commit": null,
            "inputs_fingerprint": {"font_inputs": "f", "review_code": "c", "static": "s"},
            "resolved": {"snapshot": null, "new": "/r/n", "before_font": "/r/n/f.otf", "after_font": "/r/n/f.otf"}
        });
        let request = parse_request(&document.to_string()).expect("a request");
        assert_eq!(
            (request.context, request.batch_size, request.alphabet.len()),
            (2, 300, 2)
        );
        let mut taken = document.clone();
        taken["snapshot"] = serde_json::json!("s");
        taken["resolved"]["snapshot"] = serde_json::json!("/r/s");
        taken["commit"] = serde_json::json!("a46962322a6d2a671b17ccb26832af47389fd4c0");
        assert_eq!(
            parse_request(&taken.to_string())
                .expect("a request")
                .commit
                .as_deref(),
            Some("a46962322a6d2a671b17ccb26832af47389fd4c0")
        );
        for (field, value) in [
            ("batch_size", serde_json::json!(0)),
            ("alphabet", serde_json::json!([32, 32])),
            ("snapshot", serde_json::json!("")),
            ("snapshot", serde_json::json!("s")),
            (
                "commit",
                serde_json::json!("a46962322a6d2a671b17ccb26832af47389fd4c0"),
            ),
            ("commit", serde_json::json!("")),
            (
                "inputs_fingerprint",
                serde_json::json!({"font_inputs": "f"}),
            ),
        ] {
            let mut wrong = document.clone();
            wrong[field] = value;
            assert!(parse_request(&wrong.to_string()).is_err(), "{field}");
        }
        assert!(plan(&["-".to_owned(), "--threads=0".to_owned()]).is_none());
        assert!(plan(&["-".to_owned(), "--lifeline=".to_owned()]).is_none());
        assert!(
            plan(&[
                "-".to_owned(),
                "--lifeline=a".to_owned(),
                "--lifeline=b".to_owned()
            ])
            .is_none()
        );
        assert_eq!(
            plan(&["-".to_owned(), "--lifeline=/dev/fd/3".to_owned()])
                .and_then(|plan| plan.lifeline),
            Some("/dev/fd/3")
        );
        assert_eq!(
            plan(&["r.json".to_owned(), "--threads=4".to_owned()]),
            Some(Plan {
                request: "r.json",
                threads: Some(4),
                lifeline: None,
            })
        );
    }
}
