//! `ams-build kern-inventory`: the kern inventory, `kern-inventory.json`, the witness texts the review app's kerning view draws, built in this process over a build directory's tables. A build builds its inventory inside `ams-build after-tables` ([`crate::after_tables`]), over the cells its glyph chain minted, through this module's [`Sources`], keep check and [`write`]; this subcommand builds one in a process of its own, over hand-written alphabets with canned settlements among them, for the crate's command-line tests (`tests/kern_inventory.rs`). It mints the settled cells and the letters' ss10 copies as the glyph chain does ([`crate::mint`]), builds the kern request in memory with the kern stage's builder ([`crate::kern_stage::kern_request`]) and the inventory section beside it, collects the breaks and resolves the records ([`ams_kernel::kern_breaks`], [`ams_kernel::kern_pairs`]), finds every facing pair's and joined group's witness text ([`ams_kernel::kern_ladder`]), lays out the document ([`ams_kernel::kern_document`]), whose module docs specify the search and the document, and holds the document to its shape ([`inventory_shape`], the authority on it). [`build`] does that over in-memory inputs, and [`write`] puts the document it builds in place, for a caller that holds the chain's records.
//!
//! # The request
//!
//! One JSON object, [`REQUEST_FORMAT`], holding the fields of the glyph chain's request but `emit` and `compile` ([`crate::glyph_chain`], whose docs give them; `glyph_chain_exec.request_document` writes them), with every `outputs` path null and `answered` empty, since the inventory writes no file of the chain's, and `inventory` beside them, exactly `{"pages", "glyph_names", "target"}`:
//!
//! - `pages`: the Manual pages, each `{"name", "path"}`, in `kern_inventory.MANUAL_PAGES` order: the name the stamp's digest carries and the path to read. A page that does not exist is read as missing.
//! - `glyph_names`: the path of the glyph-name map (`postscript_glyph_names.yaml`), which types each kern glyph with its code point. It is read on every run, for the stamp's digest, as missing when it does not exist, and parsed only when the spec has kern glyphs, from the bytes the digest hashed.
//! - `target`: the inventory's path, `kern-inventory.json` under a build directory.
//!
//! No object holds a key twice ([`crate::glyph_chain::unique`]). The document's stamp is `{"tables": inputs, "manual": digest}`: the request's `inputs`, which every windows head must carry, and the digest of the document's other sources, the Manual pages and the glyph-name map ([`sources_digest`]), under the key the kernel crate's document writes (`ams_kernel::kern_document`). `kern_inventory.sources_digest` computes the same digest for the review server's staleness check; `engine/test_kern_inventory.py` holds the two equal.
//!
//! # The run
//!
//! In this order, each step's failure ending the run: the request, then the pages and the glyph-name map; the spec; the kern glyphs' code points (each name, or its part before the first `.`, resolved as the compile resolves a glyph name, [`crate::font_data::resolve_codepoint`]); the Manual's words over the alphabet's code points and those ([`manual_words::words`]); the late-formation guard's whole sweep ([`ams_kernel::guard::sweep`]), so a formation question the guard cannot answer fails the inventory before any text settles, unless the texts settle from canned answers; the tables and the minting; the kern request, the breaks and the resolution; the witnesses, settled through one walk per table configuration in the engine's default modes less the ones `--candidacy-prospect` and `--follower-prefer-slots-off` turn off ([`ams_kernel::kern_ladder::WalkSettle`]), or with `--settle-answers=<path>` from that canned-answer document (`kernel_io.settle_answers_json`, [`ams_kernel::kern_ladder::CannedSettle`]); the document; and its shape check ([`inventory_shape`]).
//!
//! The document is then written at the target through a staging file beside it (the target's name and `.partial`) renamed over it, so a reader never reads it torn, unless the target is a regular file that already holds its bytes, which is left in place, as `output_sink.replace_output(…, keep_if_equal=True)` writes it, and the outcome counted as that module counts it when [`OUTPUT_COUNTS_ENV`] names a file ([`replace_output`]).
//!
//! # The keep check
//!
//! [`Sources::kept`] keeps the document in place when three things hold: it is of the format with exactly this run's stamp; it holds the inventory's shape ([`inventory_shape`]); and its `pairs`, taken as their sides' names, are the facing pairs the run's kern stage resolved, in order. A document is only ever renamed into place whole, so one that carries this run's stamp is what a run over these sources wrote unless the file was edited or damaged where it lies. Of such damage the check finds a file that does not parse, whatever the shape refuses, such as a missing list, an index that names no entry or a text without a field the position check reads, and a facing pair added, lost, moved or renamed. It does not find a change that leaves the shape and the pairs' names: a list that is emptied or cut where nothing left refers to what it lost, such as `rune_pairs`; a pair whose `configs`, `reach`, `members` or witness is cut or altered to a value the shape allows; or a drawing, a label or a text altered the same way. The gates' position check (`run_build_gates.kern_inventory_check_failure`), which shapes each text that is there, finds a text altered so that the font shapes it otherwise than the document says, and none of the rest. Deleting the file has the next build write it anew.
//!
//! `--kern-request` writes the kern request the run builds in memory, as `ams-kernel kern-echo` writes one (`kernel_io.kern_request_json`, its `tables` naming the request's join table paths), with a newline, in place of the answer: the run up to the request, less the guard, settling nothing and writing no file. `tests/kern_inventory.rs` holds it to each command-line case's golden request.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": ANSWER_FORMAT, …}` ([`ANSWER_FORMAT`]), holding after the format one of:
//!
//! - `"state": "built"`, `"texts"`, `"pairs"`, `"settled"` and `"sources"` (the counts a build's `[t] kern_inventory` line prints, the sources by step name in sorted order), and `"file"`: `changed`, `written` or `kept`, as the write's outcome is counted;
//! - `"issues"`, the kern stage's authoring errors as `[code, message]` pairs (`kern.KernError`), and `"configs"`, the configurations of the break collection, the request's in table order;
//! - `"internal"`, the message of an invariant the kern stage rests on that fails (`kern.KernInternalError`);
//! - `"inventory_error"`, what `kern_inventory.KernInventoryError` carries: a kern glyph no code point types, a witness the ladder or the document refuses, in the kernel's words, or a document that breaks its shape, `the kern inventory breaks its own shape: ` and its first five errors joined by `; `.
//!
//! With any but a built answer, no file is written, and the exit status is 0 either way.
//!
//! With `--timings`, one `[t] <stage> <secs>s` line for each stage that ran goes to stderr after the answer, in the format `engine/tools/console.py` defines: `kern_inventory_read` (the request, the pages and the glyph-name map), `kern_inventory_spec`, `manual_words`, `guard_sweep` when it runs, `glyph_minting` (the tables and the minting), `kern_breaks`, `kern_resolve`, `inventory_settle`, `inventory_ladder`, `inventory_document`, `inventory_check`, `inventory_write`, as far as the run got, and `kern_inventory_total`.
//!
//! # Errors
//!
//! A request, a spec, a page, a glyph-name map, a canned-answer document or a table that is not what these docs describe, a file that cannot be read or written, a page reference the Manual words refuse (`<page>:<line>: ` and what to write instead, [`manual_words`]), a formation question the guard cannot answer (`<spec>: <engine message>`, as `ams-kernel guard-sweep` refuses it), a kern request the kernel's collection refuses, a configuration token that is not its features' canonical form or names a feature the spec never mentions, a settlement that fails, and a text the canned answers lack when they say a missing one is an error, exit 1 with `ams-build: ` and a one-line message on stderr, and nothing on stdout. A usage mistake exits 2 with nothing on stdout and, on stderr, `ams-build: ` and the line naming it, if any, then [`USAGE`]: a missing or extra positional, `--settle-answers=` with no path or given twice, and a flag the subcommand does not spell. The binary's entry hands this module every argument after `kern-inventory` ([`main`]), and its own usage lists the subcommand's line.

use std::io::Write as _;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::Path;
use std::process::ExitCode;
use std::time::{Duration, Instant};

use ams_kernel::engine::EngineModes;
use ams_kernel::fold::JoinTable;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_breaks::Collection;
use ams_kernel::kern_input::{InventoryInput, KernPayload, KernRequest, SettleAnswers, Stamp};
use ams_kernel::kern_ladder::{
    CannedSettle, CellSpace, Failure, GlyphSettle, Ladder, Settle, WalkSettle, Witnesses,
    find_witnesses,
};
use ams_kernel::kern_pairs::{self, Outcome};
use ams_kernel::model::Sym;
use serde_json::Value;

use self::inventory_shape::INVENTORY_FORMAT;
use self::manual_words::Page;

use crate::font_data;
use crate::glyph_chain::{self, list, name, object};
use crate::kern_stage;
use crate::mint::{self, Records};
use crate::pyjson::{Json, push_compact};
use crate::settle::Modes;
use crate::tables::{self, Table, TablePaths};
use crate::view::View;

pub mod html4_entities;
pub mod inventory_shape;
pub mod manual_words;

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-kern-inventory-request/1";
/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-kern-inventory-answer/1";
/// The variable that names the artifact cycle's counts file for its pass (`output_sink.OUTPUT_COUNTS_ENV`), which this process inherits.
pub const OUTPUT_COUNTS_ENV: &str = "AMS_OUTPUT_COUNTS";
/// `output_sink.STAGING_SUFFIX`.
pub const STAGING_SUFFIX: &str = ".partial";
const INVENTORY_FIELDS: &[&str] = &["pages", "glyph_names", "target"];
const PAGE_FIELDS: &[&str] = &["name", "path"];
/// How many of a document's shape errors its refusal names.
const SHAPE_ERRORS_NAMED: usize = 5;

/// The usage line a usage mistake writes after the line naming it.
pub const USAGE: &str = "usage: ams-build kern-inventory <spec> <request> [--settle-answers=<path>] [--candidacy-prospect] [--follower-prefer-slots-off] [--timings] [--kern-request]";

/// The subcommand's entry, from the arguments after its name: a usage mistake writes the line naming it, if any, and [`USAGE`] to stderr and exits 2, an error writes `ams-build: ` and its message and exits 1, and a run that answers exits 0.
pub fn main(rest: &[String]) -> ExitCode {
    match plan(rest) {
        Err(line) => {
            if let Some(line) = line {
                eprintln!("ams-build: {line}");
            }
            eprintln!("{USAGE}");
            ExitCode::from(2)
        }
        Ok(plan) => match run(&plan) {
            Ok(()) => ExitCode::SUCCESS,
            Err(message) => {
                eprintln!("ams-build: {message}");
                ExitCode::from(1)
            }
        },
    }
}

/// What `kern-inventory` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub spec: &'a str,
    pub request: &'a str,
    pub answers: Option<&'a str>,
    pub modes: Modes,
    pub timings: bool,
    pub echo: bool,
}

/// Reads `kern-inventory`'s arguments: the spec and the request, `--settle-answers=<path>` at most once, and the two mode flags, `--timings` and `--kern-request`, each given once or more. A usage mistake is `Err` with the line naming it, if any.
pub fn plan(rest: &[String]) -> Result<Plan<'_>, Option<String>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut answers: Option<&str> = None;
    let mut modes = Modes::default();
    let mut timings = false;
    let mut echo = false;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--settle-answers=") {
            if path.is_empty() || answers.replace(path).is_some() {
                return Err(Some("--settle-answers= takes one path, once".to_owned()));
            }
            continue;
        }
        match argument.as_str() {
            "--candidacy-prospect" => modes.simulated_prospect = false,
            "--follower-prefer-slots-off" => modes.follower_prefer_slots = false,
            "--timings" => timings = true,
            "--kern-request" => echo = true,
            _ if argument.starts_with('-') => {
                return Err(Some(format!("unknown flag {argument}")));
            }
            _ => positionals.push(argument),
        }
    }
    let [spec, request] = positionals.as_slice() else {
        return Err(None);
    };
    Ok(Plan {
        spec,
        request,
        answers,
        modes,
        timings,
        echo,
    })
}

/// The inventory section of a request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct InventoryRequest {
    /// Each page's name and path.
    pub pages: Vec<(String, String)>,
    pub glyph_names: String,
    pub target: String,
}

/// One parsed request.
#[derive(Clone, Debug)]
pub struct Request {
    pub chain: glyph_chain::Request,
    pub inventory: InventoryRequest,
}

/// Parses one request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<Request, String> {
    let mut reader = serde_json::Deserializer::from_str(input);
    serde::Deserializer::deserialize_any(&mut reader, glyph_chain::unique::Unique)
        .and_then(|_| reader.end())
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let value: Value = serde_json::from_str(input)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let Value::Object(mut top) = value else {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: it is {}, not an object",
            glyph_chain::shape(&value)
        ));
    };
    if top.get("format").and_then(Value::as_str) != Some(REQUEST_FORMAT) {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top.get("format")
                .map_or("absent".to_owned(), ToString::to_string)
        ));
    }
    for (field, stage) in [("emit", "emission"), ("compile", "compile")] {
        if top.contains_key(field) {
            return Err(format!(
                "the request holds `{field}`, the glyph chain's {stage}, which the kern inventory does not run"
            ));
        }
    }
    let Some(section) = top.remove("inventory") else {
        return Err("the request holds no `inventory` section".to_owned());
    };
    top.insert(
        "format".to_owned(),
        Value::String(glyph_chain::REQUEST_FORMAT.to_owned()),
    );
    let chain = glyph_chain::parse_request(&Value::Object(top).to_string())?;
    let outputs = &chain.outputs;
    if [
        &outputs.kern_tsv,
        &outputs.kern_classes,
        &outputs.glyph_facts,
        &outputs.summary,
    ]
    .iter()
    .any(|path| path.is_some())
        || !chain.answered.is_empty()
    {
        return Err(
            "the request names a glyph chain file to write or answer, which the kern inventory does not write: every `outputs` path is null and `answered` is empty"
                .to_owned(),
        );
    }
    Ok(Request {
        chain,
        inventory: parse_section(&section)?,
    })
}

/// Reads a request's `inventory` section, as the module docstring says: exactly `{"pages", "glyph_names", "target"}`, each page named once.
pub fn parse_section(section: &Value) -> Result<InventoryRequest, String> {
    let section = object(section, "inventory", INVENTORY_FIELDS)?;
    let mut pages: Vec<(String, String)> = Vec::new();
    for (at, item) in list(&section["pages"], "inventory.pages")?
        .iter()
        .enumerate()
    {
        let what = format!("inventory.pages[{at}]");
        let page = object(item, &what, PAGE_FIELDS)?;
        let page_name = name(&page["name"], &format!("{what}.name"))?;
        if pages.iter().any(|(held, _)| *held == page_name) {
            return Err(format!("{what} names the page {page_name} a second time"));
        }
        pages.push((page_name, name(&page["path"], &format!("{what}.path"))?));
    }
    let target = name(&section["target"], "inventory.target")?;
    Ok(InventoryRequest {
        pages,
        glyph_names: name(&section["glyph_names"], "inventory.glyph_names")?,
        target,
    })
}

/// The stage timings `--timings` reports.
#[derive(Default)]
pub struct Timings {
    lines: Vec<(&'static str, f64)>,
}

impl Timings {
    fn record(&mut self, label: &'static str, since: Instant) {
        self.lines.push((label, since.elapsed().as_secs_f64()));
    }

    fn record_span(&mut self, label: &'static str, span: Duration) {
        self.lines.push((label, span.as_secs_f64()));
    }

    /// The `[t] <stage> <secs>s` lines.
    pub fn text(&self) -> String {
        let mut out = String::new();
        for (label, seconds) in &self.lines {
            out.push_str(&format!("[t] {label} {seconds:.1}s\n"));
        }
        out
    }
}

/// How the witness texts settle: through the kernel's walks in the given modes, or from a canned-answer document read from the path given, which names it in an error.
pub enum Settlement {
    Walks(EngineModes),
    Canned(SettleAnswers, String),
}

/// What [`build`] reads beside the spec: the kern records, the minted cells in minting order, each letter's ss10 copy `(rune, copy)` in the spec's rune order, each table configuration's paths, head and join table in table order, and the inventory section (the Manual's words, each kern glyph's code point in the payload's order, and the stamp).
pub struct Inputs<'a> {
    pub view: View<'a>,
    pub payload: &'a KernPayload,
    pub cells: &'a Records,
    pub ss10_copies: &'a [(String, String)],
    pub paths: &'a [TablePaths],
    pub tables: &'a [Table],
    pub joins: &'a [JoinTable],
    pub inventory: InventoryInput,
}

/// The counts the answer and a build's `[t] kern_inventory` line carry.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Summary {
    pub texts: usize,
    pub pairs: usize,
    pub settled: usize,
    pub sources: Vec<(String, usize)>,
}

impl Summary {
    fn of(witnesses: &Witnesses) -> Self {
        Self {
            texts: witnesses.texts.len(),
            pairs: witnesses.pairs.len(),
            settled: witnesses.settled,
            sources: witnesses
                .sources()
                .into_iter()
                .map(|(source, count)| (source.to_owned(), count))
                .collect(),
        }
    }
}

/// What [`build`] comes to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Built {
    /// The document's text, its trailing newline included, and its counts.
    Document(String, Summary),
    /// The kern stage's authoring errors, with the collection's configurations.
    Issues(Vec<String>, Vec<(String, String)>),
    /// The message of an invariant the kern stage rests on that fails.
    Internal(String),
    /// What `kern_inventory.KernInventoryError` carries.
    Refused(String),
}

/// The kern request the kern stage builds over `inputs`' minted cells, ss10 copies and tables ([`kern_stage::kern_request`]), with `inventory` as its inventory section.
pub fn kern_request(
    inputs: &Inputs<'_>,
    inventory: Option<InventoryInput>,
) -> Result<KernRequest, String> {
    kern_stage::kern_request(
        inputs.view,
        inputs.payload,
        inputs.cells,
        inputs.ss10_copies,
        inputs.paths,
        inputs.tables,
        inventory,
    )
    .map(|built| built.request)
}

/// The feature names a configuration token names, `None` unless the token is its features' canonical form: `default` names none, and any other token is feature names joined by `+` in strictly ascending order with no empty part (the kernel's `config_features`).
fn config_features(token: &str) -> Option<Vec<&str>> {
    if token == ams_kernel::stream::DEFAULT_CONFIG {
        return Some(Vec::new());
    }
    let features: Vec<&str> = token.split('+').collect();
    if features.iter().any(|feature| feature.is_empty())
        || features.windows(2).any(|pair| pair[0] >= pair[1])
    {
        return None;
    }
    Some(features)
}

/// The features a table configuration settles under, or the message a batch settled under it fails with, in the kernel's words (its `table_features`).
fn table_features(index: &SpecIndex, spec: &str, token: &str) -> Result<Vec<Sym>, String> {
    let names = config_features(token)
        .ok_or_else(|| format!("{token} is not a configuration token in --configs= form"))?;
    names
        .iter()
        .map(|feature| {
            index
                .sym_of(feature)
                .ok_or_else(|| format!("{spec}: {feature} is a feature this spec never mentions"))
        })
        .collect()
}

/// Finds the witnesses through `settle`, wrapped as [`GlyphSettle`] says, and lays out the document, recording the `inventory_settle`, `inventory_ladder` and `inventory_document` stages; a fault is the error.
fn witnessed<S: Settle>(
    ladder: &Ladder<'_>,
    cells: &mut CellSpace<'_>,
    settle: S,
    timings: &mut Timings,
) -> Result<Built, String> {
    let mut glyphs = GlyphSettle::new(settle, ladder.request, cells, &ladder.inventory.marks);
    let searching = Instant::now();
    let witnesses = match find_witnesses(ladder, cells, &mut glyphs) {
        Ok(witnesses) => witnesses,
        Err(Failure::Refused(message)) => return Ok(Built::Refused(message)),
        Err(Failure::Fault(message)) => return Err(message),
    };
    let searched = searching.elapsed();
    timings.record_span("inventory_settle", witnesses.settling);
    timings.record_span(
        "inventory_ladder",
        searched.saturating_sub(witnesses.settling),
    );
    let writing = Instant::now();
    let built = match ams_kernel::kern_document::inventory_document(ladder, cells, &witnesses) {
        Ok(document) => Built::Document(document, Summary::of(&witnesses)),
        Err(Failure::Refused(message)) => Built::Refused(message),
        Err(Failure::Fault(message)) => return Err(message),
    };
    timings.record("inventory_document", writing);
    Ok(built)
}

/// Builds the inventory over in-memory inputs, as the module docstring's **The run** says from the kern request to the document's shape check. `request_name` names the request in an error of its collection, its resolution or its walks, and `spec` the spec in a feature it never mentions.
pub fn build(
    index: &SpecIndex,
    spec: &str,
    request_name: &str,
    inputs: Inputs<'_>,
    settlement: Settlement,
    timings: &mut Timings,
) -> Result<Built, String> {
    let at_request = |error: String| format!("{request_name}: {error}");
    let inventory = inputs.inventory.clone();
    let request = kern_request(&inputs, Some(inventory)).map_err(at_request)?;
    let collecting = Instant::now();
    let collection = Collection::new(index, &request, inputs.joins).map_err(at_request)?;
    let collected = collection.collect();
    timings.record("kern_breaks", collecting);
    let collected = match collected {
        Ok(collected) => collected,
        Err(message) => return Ok(Built::Internal(message)),
    };
    let resolving = Instant::now();
    let resolution = match kern_pairs::resolve(index, &request, collection.configs(), &collected)
        .map_err(at_request)?
    {
        Outcome::Issues(issues) => {
            return Ok(Built::Issues(collection.configs().to_vec(), issues));
        }
        Outcome::Resolved(resolution) => resolution,
    };
    timings.record("kern_resolve", resolving);
    let mut cells = CellSpace::new(index, &request).map_err(at_request)?;
    let Some(inventory) = request.inventory.as_ref() else {
        return Err(at_request(
            "the kern request carries no inventory section".to_owned(),
        ));
    };
    let ladder = Ladder {
        index,
        request: &request,
        inventory,
        joins: inputs.joins,
        configs: collection.configs(),
        collected: &collected,
        resolution: &resolution,
    };
    let built = match settlement {
        Settlement::Canned(answers, path) => {
            let canned = CannedSettle::new(answers, &mut cells)
                .map_err(|error| format!("{path}: {error}"))?;
            witnessed(&ladder, &mut cells, canned, timings)
                .map_err(|error| format!("{path}: {error}"))?
        }
        Settlement::Walks(modes) => {
            let configs = request
                .tables
                .iter()
                .map(|table| {
                    (
                        table.config.clone(),
                        table_features(index, spec, &table.config),
                    )
                })
                .collect();
            let walks = WalkSettle::new(index, modes, configs);
            witnessed(&ladder, &mut cells, walks, timings).map_err(at_request)?
        }
    };
    let Built::Document(document, summary) = built else {
        return Ok(built);
    };
    let checking = Instant::now();
    let parsed: Value = serde_json::from_str(&document)
        .map_err(|error| format!("the kern inventory is not JSON: {error}"))?;
    let errors = inventory_shape::check_document(&parsed);
    timings.record("inventory_check", checking);
    if !errors.is_empty() {
        let named: Vec<&str> = errors
            .iter()
            .take(SHAPE_ERRORS_NAMED)
            .map(String::as_str)
            .collect();
        return Ok(Built::Refused(format!(
            "the kern inventory breaks its own shape: {}",
            named.join("; ")
        )));
    }
    Ok(Built::Document(document, summary))
}

/// The label the glyph-name map's line carries in [`sources_digest`]: its name in the repository.
pub const GLYPH_NAMES_LABEL: &str = "postscript_glyph_names.yaml";

/// The SHA-256 of `bytes`, in lowercase hexadecimal.
fn sha256_hex(bytes: &[u8]) -> String {
    use sha2::Digest as _;
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// The digest of the inventory's sources besides the tables, which its stamp carries under `manual`: the SHA-256, in lowercase hexadecimal, of one line a Manual page, in the request's order, and then one for the glyph-name map, under [`GLYPH_NAMES_LABEL`], joined by newlines with none after the last. A line is the name, a tab, and the SHA-256 of the bytes, or `missing` for a file that does not exist. `kern_inventory.sources_digest` is the same function.
pub fn sources_digest(pages: &[Page], glyph_names: Option<&[u8]>) -> String {
    let line = |name: &str, bytes: Option<&[u8]>| {
        format!(
            "{name}\t{}",
            bytes.map_or_else(|| "missing".to_owned(), sha256_hex)
        )
    };
    let mut lines: Vec<String> = pages
        .iter()
        .map(|page| line(&page.name, page.bytes.as_deref()))
        .collect();
    lines.push(line(GLYPH_NAMES_LABEL, glyph_names));
    sha256_hex(lines.join("\n").as_bytes())
}

/// The bytes of the file at `path`, `None` for a file that does not exist, and any other failure to read an error naming the path.
fn read_if_present(path: &str) -> Result<Option<Vec<u8>>, String> {
    match std::fs::read(path) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(format!("{path}: {error}")),
    }
}

/// Each kern glyph's code point, in the payload's order, or `Err(Ok(refusal))` for one no code point reaches; the glyph-name map at `path`, whose bytes the run read once as `glyph_names`, is parsed only when there are kern glyphs, and a map that is missing or does not parse is `Err(Err(error))`.
fn glyph_codepoints(
    payload: &KernPayload,
    path: &str,
    glyph_names: Option<&[u8]>,
) -> Result<Vec<(String, u32)>, Result<String, String>> {
    if payload.kern_glyphs.is_empty() {
        return Ok(Vec::new());
    }
    let bytes = glyph_names.ok_or_else(|| {
        Err(format!(
            "{path}: no such file, so no kern glyph has a code point"
        ))
    })?;
    let text = std::str::from_utf8(bytes)
        .map_err(|error| Err(format!("{path}: not UTF-8 text: {error}")))?;
    let names =
        font_data::parse_glyph_names(text).map_err(|error| Err(format!("{path}:{error}")))?;
    let mut found = Vec::with_capacity(payload.kern_glyphs.len());
    for (glyph, _) in &payload.kern_glyphs {
        let stem = glyph.split('.').next().unwrap_or(glyph);
        let Some(codepoint) = font_data::resolve_codepoint(glyph, &names)
            .or_else(|| font_data::resolve_codepoint(stem, &names))
        else {
            return Err(Ok(format!(
                "the kern glyph {glyph} has no code point, so no text can be typed with it"
            )));
        };
        found.push((glyph.clone(), codepoint));
    }
    Ok(found)
}

/// The two members that say whether an inventory is this run's, each as it is last written, since a parsed object keeps a repeated key's last value; every other member is passed over.
#[derive(Default)]
struct Head {
    format: Option<Value>,
    stamp: Option<Value>,
}

impl<'de> serde::Deserialize<'de> for Head {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Members;

        impl<'de> serde::de::Visitor<'de> for Members {
            type Value = Head;

            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                formatter.write_str("an inventory")
            }

            fn visit_map<A: serde::de::MapAccess<'de>>(self, mut map: A) -> Result<Head, A::Error> {
                let mut head = Head::default();
                while let Some(key) = map.next_key::<String>()? {
                    match key.as_str() {
                        "format" => head.format = Some(map.next_value()?),
                        "stamp" => head.stamp = Some(map.next_value()?),
                        _ => {
                            map.next_value::<serde::de::IgnoredAny>()?;
                        }
                    }
                }
                Ok(head)
            }
        }

        deserializer.deserialize_map(Members)
    }
}

/// The inventory at `path`, parsed, when it is one of the format whose stamp is exactly `{"tables": tables, "manual": manual}`: a file that does not read, is no JSON object or is of another format holds no stamp. The document is parsed only once its [`Head`] holds, because the ordinary build finds an inventory of other tables in place, and a parsed document takes many times its file's bytes, which the build that follows would hold its own beside.
fn stamped(path: &str, stamp: &Stamp) -> Option<Value> {
    let bytes = std::fs::read(path).ok()?;
    let head: Head = serde_json::from_slice(&bytes).ok()?;
    let wanted = serde_json::json!({"tables": stamp.tables, "manual": stamp.manual});
    if head.format.as_ref().and_then(Value::as_str) != Some(INVENTORY_FORMAT)
        || head.stamp.as_ref() != Some(&wanted)
    {
        return None;
    }
    serde_json::from_slice(&bytes).ok()
}

/// Whether a document that holds the inventory's shape lists exactly the facing pairs `facing`, in its order, each the names of its leading and its following side.
fn faces(document: &Value, facing: &[(String, String)]) -> bool {
    let side = |pair: &Value, key: &str| -> Option<&str> {
        let at = usize::try_from(pair[key].as_u64()?).ok()?;
        document["sides"][at]["name"].as_str()
    };
    document["pairs"].as_array().is_some_and(|pairs| {
        pairs.len() == facing.len()
            && pairs.iter().zip(facing).all(|(pair, (lead, follow))| {
                side(pair, "lead") == Some(lead) && side(pair, "follow") == Some(follow)
            })
    })
}

/// What writing the document did, as `output_sink` counts it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FileOutcome {
    Changed,
    Written,
    Kept,
}

impl FileOutcome {
    pub fn name(self) -> &'static str {
        match self {
            Self::Changed => "changed",
            Self::Written => "written",
            Self::Kept => "kept",
        }
    }
}

/// Appends `<outcome>\t<bytes>` and a newline to the counts file [`OUTPUT_COUNTS_ENV`] names, when it names one, in one write opened for appending; it never creates the file, and a line that cannot be written is lost rather than failing the write it counts (`output_sink._count`).
pub(crate) fn count(outcome: FileOutcome, bytes: usize) {
    let Some(path) = std::env::var_os(OUTPUT_COUNTS_ENV).filter(|path| !path.is_empty()) else {
        return;
    };
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .append(true)
        .custom_flags(libc::O_NONBLOCK)
        .open(path)
    {
        let _ = file.write_all(format!("{}\t{bytes}\n", outcome.name()).as_bytes());
    }
}

/// How bytes are put at a target through its staging file, the target's name and [`STAGING_SUFFIX`]: [`put_over`] or [`put_fresh`].
pub type Put = fn(&str, &[u8]) -> Result<(), String>;

/// Fills the staging file as `output_sink.replace_output` does, whatever stands at its path, renames it over `target`, and removes it if either fails.
pub fn put_over(target: &str, bytes: &[u8]) -> Result<(), String> {
    let staging = format!("{target}{STAGING_SUFFIX}");
    let written = std::fs::write(&staging, bytes)
        .and_then(|()| std::fs::rename(&staging, target))
        .map_err(|error| format!("{target}: {error}"));
    if written.is_err() {
        let _ = std::fs::remove_file(&staging);
    }
    written
}

/// Fills a staging file of its own making and renames it over `target` ([`stage_fresh`]).
pub fn put_fresh(target: &str, bytes: &[u8]) -> Result<(), String> {
    stage_fresh(target, |file| file.write_all(bytes))
}

/// Makes the staging file of `target`, has `fill` write it and renames it over `target`, so the path holds what it held or the whole new file. What stands at the staging path, a file a stopped run left or a link, is unlinked, never written through, and the file is created exclusively, so the bytes go to no file but this one. A `fill` or a rename that fails removes the staging file and leaves `target` as it was.
pub fn stage_fresh(
    target: &str,
    fill: impl FnOnce(&mut std::fs::File) -> std::io::Result<()>,
) -> Result<(), String> {
    let staging = format!("{target}{STAGING_SUFFIX}");
    let at_staging = |error: std::io::Error| format!("{staging}: {error}");
    match std::fs::remove_file(&staging) {
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
            return Err(at_staging(error));
        }
        _ => {}
    }
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&staging)
        .map_err(at_staging)?;
    let written = fill(&mut file)
        .and_then(|()| std::fs::rename(&staging, target))
        .map_err(|error| format!("{target}: {error}"));
    if written.is_err() {
        let _ = std::fs::remove_file(&staging);
    }
    written
}

/// Puts `bytes` at `target` as `output_sink.replace_output(target, bytes, keep_if_equal=True)` does: a regular file already holding them is left in place; otherwise a staging file beside it is filled and renamed over it, and removed if anything fails, by `put` ([`put_over`], or [`put_fresh`] for a run that holds the staging path to be its own). A missing target or another regular file is `Changed`, anything else at the path (which is never opened) `Written`.
pub fn replace_output(target: &str, bytes: &[u8], put: Put) -> Result<FileOutcome, String> {
    let outcome = match std::fs::metadata(target) {
        Err(_) => FileOutcome::Changed,
        Ok(found) if !found.is_file() => FileOutcome::Written,
        Ok(found) if found.len() != bytes.len() as u64 => FileOutcome::Changed,
        Ok(_) => match std::fs::read(target) {
            Ok(held) if held == bytes => FileOutcome::Kept,
            _ => FileOutcome::Changed,
        },
    };
    if outcome == FileOutcome::Kept {
        count(outcome, bytes.len());
        return Ok(outcome);
    }
    let path = Path::new(target);
    if let Some(parent) = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
    {
        std::fs::create_dir_all(parent)
            .map_err(|error| format!("{}: {error}", parent.display()))?;
    }
    put(target, bytes)?;
    count(outcome, bytes.len());
    Ok(outcome)
}

fn answer(fields: Vec<(&str, Json)>) -> String {
    let mut members = vec![("format".to_owned(), Json::str(ANSWER_FORMAT))];
    members.extend(
        fields
            .into_iter()
            .map(|(key, value)| (key.to_owned(), value)),
    );
    let mut line = String::new();
    push_compact(&mut line, &Json::Object(members));
    line.push('\n');
    line
}

fn built_answer(summary: &Summary, written: FileOutcome) -> String {
    answer(vec![
        ("state", Json::str("built")),
        ("texts", Json::count(summary.texts)),
        ("pairs", Json::count(summary.pairs)),
        ("settled", Json::count(summary.settled)),
        (
            "sources",
            Json::Object(
                summary
                    .sources
                    .iter()
                    .map(|(source, count)| (source.clone(), Json::count(*count)))
                    .collect(),
            ),
        ),
        ("file", Json::str(written.name())),
    ])
}

/// The answer a run gives for what [`write`] did: the built document's, or a refusal's of the kern stage or of the inventory.
fn written_answer(written: &Written) -> String {
    match written {
        Written::Built(summary, file) => built_answer(summary, *file),
        Written::Issues(configs, issues) => answer(vec![
            (
                "issues",
                Json::List(
                    issues
                        .iter()
                        .map(|(code, message)| Json::strs([code.as_str(), message.as_str()]))
                        .collect(),
                ),
            ),
            ("configs", Json::strs(configs.iter().map(String::as_str))),
        ]),
        Written::Internal(message) => answer(vec![("internal", Json::str(message))]),
        Written::Refused(message) => answer(vec![("inventory_error", Json::str(message))]),
    }
}

fn write_stdout(text: &str) -> Result<(), String> {
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(text.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))
}

fn read_index(path: &str) -> Result<SpecIndex, String> {
    let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    let spec = ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{path}: {error}"))?;
    Ok(SpecIndex::new(spec))
}

/// Runs the subcommand as the module docstring says, writing the answer and then the timings when asked.
pub fn run(plan: &Plan<'_>) -> Result<(), String> {
    let mut timings = Timings::default();
    let started = Instant::now();
    let result = run_timed(plan, &mut timings);
    timings
        .lines
        .push(("kern_inventory_total", started.elapsed().as_secs_f64()));
    let out = result?;
    write_stdout(&out)?;
    if plan.timings {
        let mut stderr = std::io::stderr().lock();
        stderr
            .write_all(timings.text().as_bytes())
            .and_then(|()| stderr.flush())
            .map_err(|error| format!("stderr: {error}"))?;
    }
    Ok(())
}

/// The inventory's sources besides the tables, read once: the Manual pages, the glyph-name map's bytes, `None` for a map that does not exist, and the stamp a document built from them over tables stamped `inputs` carries.
pub struct Sources {
    pub pages: Vec<Page>,
    pub glyph_names: Option<Vec<u8>>,
    pub stamp: Stamp,
}

impl Sources {
    /// Reads the pages and the glyph-name map `section` names.
    pub fn read(section: &InventoryRequest, inputs: &str) -> Result<Self, String> {
        let pages: Vec<Page> = manual_words::read_pages(&section.pages)?;
        let glyph_names = read_if_present(&section.glyph_names)?;
        let stamp = Stamp {
            tables: inputs.to_owned(),
            manual: sources_digest(&pages, glyph_names.as_deref()),
        };
        Ok(Self {
            pages,
            glyph_names,
            stamp,
        })
    }

    /// The keep check: whether the file at `target` is an inventory of the format with exactly these sources' stamp that holds the inventory's shape ([`inventory_shape`]) and lists the facing pairs `facing` the run's kern stage resolved over the same tables, in its order, each the names of its leading and its following side. The document is dropped before this returns, so a run that builds another holds none of it. The module docs' **The keep check** says what it finds and what it does not.
    pub fn kept(&self, target: &str, facing: &[(String, String)]) -> bool {
        stamped(target, &self.stamp).is_some_and(|document| {
            inventory_shape::check_document(&document).is_empty() && faces(&document, facing)
        })
    }

    /// The inventory section of the kern request over these sources: each kern glyph's code point, the Manual's words over the alphabet's code points and those, and the stamp. `Ok(Err(refusal))` is what `kern_inventory.KernInventoryError` carries for a kern glyph no code point types; an error is a glyph-name map or a page the run refuses.
    pub fn section(
        self,
        view: View<'_>,
        payload: &KernPayload,
        glyph_names_path: &str,
    ) -> Result<Result<InventoryInput, String>, String> {
        let marks = match glyph_codepoints(payload, glyph_names_path, self.glyph_names.as_deref()) {
            Ok(marks) => marks,
            Err(Ok(refusal)) => return Ok(Err(refusal)),
            Err(Err(error)) => return Err(error),
        };
        let letters: std::collections::HashSet<u32> = view
            .runes()
            .filter_map(|(_, rune)| rune.codepoint)
            .filter_map(|codepoint| u32::try_from(codepoint).ok())
            .collect();
        let mark_points: Vec<u32> = marks.iter().map(|(_, point)| *point).collect();
        let words = manual_words::words(&self.pages, &letters, &mark_points)?;
        Ok(Ok(InventoryInput {
            words,
            marks,
            stamp: self.stamp,
        }))
    }
}

/// What [`write`] did: the document's counts and what putting it at the target did, or the refusal that wrote nothing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Written {
    Built(Summary, FileOutcome),
    /// The kern stage's authoring errors, with the collection's configurations.
    Issues(Vec<String>, Vec<(String, String)>),
    /// The message of an invariant the kern stage rests on that fails.
    Internal(String),
    /// What `kern_inventory.KernInventoryError` carries.
    Refused(String),
}

/// Builds the inventory over `inputs` ([`build`]) and puts the document at `target`'s path as [`replace_output`] does, through its [`Put`], recording the `inventory_write` stage; a refusal writes nothing.
pub fn write(
    index: &SpecIndex,
    spec: &str,
    request_name: &str,
    inputs: Inputs<'_>,
    settlement: Settlement,
    target: (&str, Put),
    timings: &mut Timings,
) -> Result<Written, String> {
    match build(index, spec, request_name, inputs, settlement, timings)? {
        Built::Issues(configs, issues) => Ok(Written::Issues(configs, issues)),
        Built::Internal(message) => Ok(Written::Internal(message)),
        Built::Refused(message) => Ok(Written::Refused(message)),
        Built::Document(document, summary) => {
            let writing = Instant::now();
            let written = replace_output(target.0, document.as_bytes(), target.1)?;
            timings.record("inventory_write", writing);
            Ok(Written::Built(summary, written))
        }
    }
}

fn run_timed(plan: &Plan<'_>, timings: &mut Timings) -> Result<String, String> {
    let reading = Instant::now();
    let text = std::fs::read_to_string(plan.request)
        .map_err(|error| format!("{}: {error}", plan.request))?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    drop(text);
    let section = &request.inventory;
    let sources = Sources::read(section, &request.chain.inputs)?;
    timings.record("kern_inventory_read", reading);

    let parsing = Instant::now();
    let index = read_index(plan.spec)?;
    let view = View::new(&index);
    timings.record("kern_inventory_spec", parsing);

    let wording = Instant::now();
    let inventory = match sources.section(view, &request.chain.kern, &section.glyph_names)? {
        Ok(inventory) => inventory,
        Err(refusal) => return Ok(answer(vec![("inventory_error", Json::str(&refusal))])),
    };
    timings.record("manual_words", wording);

    let answers = match plan.answers {
        Some(path) if !plan.echo => {
            let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
            Some(
                ams_kernel::kern_input::parse_settle_answers(&text)
                    .map_err(|error| format!("{path}: {error}"))?,
            )
        }
        _ => None,
    };
    if answers.is_none() && !plan.echo {
        let sweeping = Instant::now();
        ams_kernel::guard::sweep(&index).map_err(|error| format!("{}: {error}", plan.spec))?;
        timings.record("guard_sweep", sweeping);
    }

    let minting = Instant::now();
    let chain = &request.chain;
    let mut tables: Vec<Table> = Vec::with_capacity(chain.tables.len());
    let mut joins: Vec<JoinTable> = Vec::with_capacity(chain.tables.len());
    for paths in &chain.tables {
        let (table, join, _) = tables::read_table(paths, &chain.inputs, None)?;
        tables.push(table);
        joins.push(join);
    }
    let cells = mint::mint_cells(view, tables.iter().flat_map(|table| table.cells.iter()))?;
    let (_, _, ss10_copies) = mint::mint_raw(view)?;
    timings.record("glyph_minting", minting);
    let inputs = Inputs {
        view,
        payload: &chain.kern,
        cells: &cells,
        ss10_copies: &ss10_copies,
        paths: &chain.tables,
        tables: &tables,
        joins: &joins,
        inventory,
    };
    if plan.echo {
        let inventory = inputs.inventory.clone();
        let echoed = kern_request(&inputs, Some(inventory))
            .map_err(|error| format!("{}: {error}", plan.request))?;
        let mut line = ams_kernel::kern_input::emit_request(&echoed);
        line.push('\n');
        return Ok(line);
    }
    let settlement = match (answers, plan.answers) {
        (Some(answers), Some(path)) => Settlement::Canned(answers, path.to_owned()),
        _ => Settlement::Walks(EngineModes {
            simulated_prospect: plan.modes.simulated_prospect,
            follower_prefer_slots: plan.modes.follower_prefer_slots,
            ..EngineModes::default()
        }),
    };
    let written = write(
        &index,
        plan.spec,
        plan.request,
        inputs,
        settlement,
        (&section.target, put_over),
        timings,
    )?;
    Ok(written_answer(&written))
}

#[cfg(test)]
mod tests {
    use super::*;
    use ams_kernel::kern_input::Beside;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    /// A line names its spec and its request; the canned answers once, the mode flags, `--timings` and `--kern-request` any number of times; any other flag, a second or empty answers path, and a missing or extra positional are usage mistakes.
    #[test]
    fn a_line_names_its_spec_its_request_and_its_flags() {
        let line = words(&[
            "spec.json",
            "request.json",
            "--settle-answers=/dev/fd/3",
            "--follower-prefer-slots-off",
            "--timings",
            "--timings",
        ]);
        let plan = plan(&line).expect("a whole line");
        assert_eq!(
            plan,
            Plan {
                spec: "spec.json",
                request: "request.json",
                answers: Some("/dev/fd/3"),
                modes: Modes {
                    simulated_prospect: true,
                    follower_prefer_slots: false,
                },
                timings: true,
                echo: false,
            }
        );
        for (stray, reason) in [
            (
                &["--settle-answers="][..],
                Some("--settle-answers= takes one path, once"),
            ),
            (
                &["--settle-answers=a", "--settle-answers=b"],
                Some("--settle-answers= takes one path, once"),
            ),
            (&["--help"], Some("unknown flag --help")),
            (&["-"], Some("unknown flag -")),
            (&["extra"], None),
        ] {
            let mut line = words(&["spec.json", "request.json"]);
            line.extend(words(stray));
            assert_eq!(
                super::plan(&line).err(),
                Some(reason.map(str::to_owned)),
                "{stray:?}"
            );
        }
        assert_eq!(super::plan(&words(&["spec.json"])).err(), Some(None));
    }

    fn request() -> Value {
        serde_json::json!({
            "format": REQUEST_FORMAT,
            "inputs": "stamp",
            "tables": [{"config": "default", "head": "h", "head_file": "f", "joins": "j"}],
            "kern": {"narrowed": false, "runes": {}, "kern_glyphs": {}, "kern_groups": {}},
            "cosmetic": {},
            "variation_sequences": [],
            "namer_dots": [
                {"name": "periodcentered", "bitmap": ["#"], "y_offset": 3},
                {"name": "periodcentered.lowered", "bitmap": ["#"], "y_offset": 2},
            ],
            "allow": [],
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "inventory": {
                "pages": [{"name": "site/the-manual.html", "path": "/m"}, {"name": "site/index.html", "path": "/i"}],
                "glyph_names": "/g",
                "target": "/out/kern-inventory.json",
            },
        })
    }

    #[test]
    fn a_request_reads_the_chain_s_fields_and_the_inventory_section() {
        let read = parse_request(&request().to_string()).expect("reads");
        assert_eq!(read.chain.inputs, "stamp");
        assert_eq!(read.chain.tables[0].joins, "j");
        assert_eq!(
            read.inventory,
            InventoryRequest {
                pages: vec![
                    ("site/the-manual.html".to_owned(), "/m".to_owned()),
                    ("site/index.html".to_owned(), "/i".to_owned()),
                ],
                glyph_names: "/g".to_owned(),
                target: "/out/kern-inventory.json".to_owned(),
            }
        );
    }

    /// Each departure from the request's shape is refused by name: another format, a key held twice, the emission or the compile, a chain file to write or answer, no inventory section, an inventory section of other fields, and a page named twice.
    #[test]
    fn a_request_the_writer_never_writes_is_refused() {
        let refused = |value: &Value| parse_request(&value.to_string()).expect_err("refused");
        let mut other = request();
        other["format"] = serde_json::json!("ams-glyph-chain-request/1");
        assert!(refused(&other).contains("its format is \"ams-glyph-chain-request/1\""));
        let twice = request().to_string().replacen(
            "\"inputs\":\"stamp\"",
            "\"inputs\":\"stamp\",\"inputs\":\"x\"",
            1,
        );
        assert!(
            parse_request(&twice)
                .expect_err("twice")
                .contains("an object holds \"inputs\" twice")
        );
        let mut emitting = request();
        emitting["emit"] = Value::Null;
        assert!(refused(&emitting).contains("the request holds `emit`"));
        let mut compiling = request();
        compiling["compile"] = Value::Null;
        assert!(
            refused(&compiling).contains("the request holds `compile`, the glyph chain's compile")
        );
        let mut writing = request();
        writing["outputs"]["kern_tsv"] = serde_json::json!("k");
        assert!(refused(&writing).contains("every `outputs` path is null"));
        let mut answering = request();
        answering["answered"] = serde_json::json!(["kern_tsv"]);
        assert!(refused(&answering).contains("`answered` is empty"));
        let mut bare = request();
        bare.as_object_mut().expect("object").remove("inventory");
        assert_eq!(refused(&bare), "the request holds no `inventory` section");
        let mut short = request();
        short["inventory"]
            .as_object_mut()
            .expect("object")
            .remove("glyph_names");
        assert!(refused(&short).starts_with("inventory holds the fields"));
        let mut again = request();
        again["inventory"]["pages"][1]["name"] = serde_json::json!("site/the-manual.html");
        assert_eq!(
            refused(&again),
            "inventory.pages[1] names the page site/the-manual.html a second time"
        );
    }

    /// A configuration token is read as the kernel reads one: `default` names nothing, and any other is its features in strictly ascending order with no empty part.
    #[test]
    fn a_configuration_token_is_its_features_canonical_form() {
        assert_eq!(config_features("default"), Some(Vec::new()));
        assert_eq!(config_features("ss03+ss05"), Some(vec!["ss03", "ss05"]));
        for token in ["ss05+ss03", "ss03+ss03", "+ss03", "ss03+", ""] {
            assert_eq!(config_features(token), None, "{token}");
        }
    }

    fn scratch(name: &str) -> std::path::PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/kern-inventory-unit")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        directory
    }

    /// The stamp's sources digest names each Manual page and then the glyph-name map, each by its bytes' SHA-256 or `missing`, so an edit to a page or to the map, or a file going missing, moves it.
    #[test]
    fn the_sources_digest_names_each_page_and_the_glyph_name_map() {
        let page = |bytes: Option<&[u8]>| Page {
            name: "site/the-manual.html".to_owned(),
            bytes: bytes.map(<[u8]>::to_vec),
        };
        assert_eq!(
            sources_digest(&[page(None)], None),
            sha256_hex(b"site/the-manual.html\tmissing\npostscript_glyph_names.yaml\tmissing")
        );
        assert_eq!(
            sources_digest(&[], Some(b"x")),
            sha256_hex(format!("postscript_glyph_names.yaml\t{}", sha256_hex(b"x")).as_bytes())
        );
        let digests = [
            sources_digest(&[page(Some(b"x"))], Some(b"period: 0x2E\n")),
            sources_digest(&[page(Some(b"y"))], Some(b"period: 0x2E\n")),
            sources_digest(&[page(Some(b"x"))], Some(b"period: 0x2F\n")),
            sources_digest(&[page(Some(b"x"))], None),
            sources_digest(&[page(None)], Some(b"period: 0x2E\n")),
        ];
        let distinct: std::collections::HashSet<&String> = digests.iter().collect();
        assert_eq!(distinct.len(), digests.len(), "{digests:?}");
    }

    /// The keep check reads a target's stamp as exactly the two keys with these values, in a document of the format; a missing, unparsed or other-format file, or a stamp with another key, holds none.
    #[test]
    fn the_keep_check_holds_only_exactly_this_stamp() {
        let directory = scratch("keep");
        let path = directory.join("kern-inventory.json");
        let path = path.to_str().expect("Unicode");
        let stamp = Stamp {
            tables: "t".to_owned(),
            manual: "m".to_owned(),
        };
        assert!(stamped(path, &stamp).is_none());
        for (text, held) in [
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"manual\":\"m\",\"tables\":\"t\"}}",
                true,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\",\"x\":1}}",
                false,
            ),
            (
                "{\"format\":\"ams-kern-inventory/2\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"}}",
                false,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"n\"}}",
                false,
            ),
            ("[1]", false),
            ("{", false),
            // A key written twice holds its last value.
            (
                "{\"format\":\"x\",\"format\":\"ams-kern-inventory/1\",\"stamp\":1,\"stamp\":{\"tables\":\"u\",\"tables\":\"t\",\"manual\":\"m\"}}",
                true,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"},\"stamp\":1}",
                false,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"},\"format\":\"x\"}",
                false,
            ),
            // A stamp that holds over a rest that does not parse: cut short, followed by more, and with half a surrogate pair.
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"},\"texts\":[",
                false,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"}}{",
                false,
            ),
            (
                "{\"format\":\"ams-kern-inventory/1\",\"stamp\":{\"tables\":\"t\",\"manual\":\"m\"},\"ink_x\":\"\\ud800\"}",
                false,
            ),
        ] {
            std::fs::write(path, text).expect("writable");
            assert_eq!(stamped(path, &stamp).is_some(), held, "{text}");
        }
    }

    /// Of documents under one stamp that still holds, the keep check keeps the one built, and none that breaks the inventory's shape, that lost its pairs and texts, whose shape holds, or that lists other pairs, or the same in another order, than the kern stage resolved. One that lost its rune pairs alone, or a configuration of a pair, is kept.
    #[test]
    fn the_keep_check_holds_a_document_to_its_shape_and_to_the_facing_pairs() {
        let shapes: Value = serde_json::from_str(
            &std::fs::read_to_string(
                Path::new(env!("CARGO_MANIFEST_DIR"))
                    .join("tests/fixtures/kern-inventory/shapes.json"),
            )
            .expect("readable"),
        )
        .expect("JSON");
        let whole = &shapes["document"];
        let held = |key: &str| whole["stamp"][key].as_str().expect("a stamp").to_owned();
        let sources = Sources {
            pages: Vec::new(),
            glyph_names: None,
            stamp: Stamp {
                tables: held("tables"),
                manual: held("manual"),
            },
        };
        let name = |side: &Value| {
            whole["sides"][side.as_u64().expect("an index") as usize]["name"]
                .as_str()
                .expect("a name")
                .to_owned()
        };
        let facing: Vec<(String, String)> = whole["pairs"]
            .as_array()
            .expect("pairs")
            .iter()
            .map(|pair| (name(&pair["lead"]), name(&pair["follow"])))
            .collect();
        assert!(facing.len() > 1 && facing[0] != facing[1]);
        let directory = scratch("keep-document");
        let path = directory.join("kern-inventory.json");
        let path = path.to_str().expect("Unicode");
        let kept = |document: &Value, facing: &[(String, String)]| {
            std::fs::write(path, document.to_string()).expect("writable");
            sources.kept(path, facing)
        };
        assert!(kept(whole, &facing));
        let mut emptied = whole.clone();
        for list in ["pairs", "joined", "texts", "rune_pairs"] {
            emptied[list] = serde_json::json!([]);
        }
        assert_eq!(
            inventory_shape::check_document(&emptied),
            Vec::<String>::new()
        );
        assert!(!kept(&emptied, &facing));
        assert!(kept(&emptied, &[]));
        // Damage the check does not find, as the module docs say.
        let mut listless = whole.clone();
        listless["rune_pairs"] = serde_json::json!([]);
        assert!(kept(&listless, &facing));
        let mut cut = whole.clone();
        let configs = cut["pairs"]
            .as_array_mut()
            .expect("pairs")
            .iter_mut()
            .filter_map(|pair| pair["configs"].as_array_mut())
            .find(|configs| configs.len() > 1)
            .expect("a pair under two configurations");
        configs.truncate(1);
        assert!(kept(&cut, &facing));
        // A text whose empty `zwnj` is gone, which the position check cannot read.
        let mut unread = whole.clone();
        assert_eq!(unread["texts"][0]["zwnj"], serde_json::json!([]));
        unread["texts"][0]
            .as_object_mut()
            .expect("a text")
            .shift_remove("zwnj");
        assert!(!kept(&unread, &facing));
        let mut broken = whole.clone();
        broken["texts"][0]["glyphs"] = serde_json::json!([]);
        assert!(!kept(&broken, &facing));
        assert!(!kept(whole, &facing[1..]));
        let mut swapped = facing.clone();
        swapped.swap(0, 1);
        assert!(!kept(whole, &swapped));
        let mut renamed = facing.clone();
        renamed[1].1.push('x');
        assert!(!kept(whole, &renamed));
    }

    /// Writes configuration `config`'s head file around `line`, its windows head stamped `stamp` over it, and its join table under `directory`, as a build leaves them (`tests/support`'s `write_tables`).
    fn write_tables(directory: &Path, config: &str, line: &str, joins: &str, stamp: &str) {
        use sha2::Digest as _;
        let packed = crate::gzip::pack(line.as_bytes());
        let head_file = format!("windows-{config}.head.json.gz");
        std::fs::write(directory.join(&head_file), &packed).expect("writable");
        let digest: String = sha2::Sha256::digest(&packed)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let output = format!("windows-{config}.tsv.gz");
        let head = serde_json::json!({
            "format": "ams-row-delta-head/1",
            "output": output,
            "generation": 1,
            "content": 0,
            "stamps": {
                "inputs": stamp,
                "table_digest": "unread",
                "head_file": {"name": head_file, "size": packed.len(), "sha256": digest},
            },
            "base": {"name": format!("{output}.1.base"), "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
            "segments": [],
            "merge": "key",
        });
        std::fs::write(directory.join(format!("{output}.head")), head.to_string())
            .expect("writable");
        std::fs::write(directory.join(format!("joins-{config}.tsv")), joins).expect("writable");
    }

    /// One of the command-line fixtures (`tests/fixtures/kern-inventory/<case>/`) read as a run reads it: its spec, its request, its tables and its minted glyphs.
    struct Fixture {
        index: SpecIndex,
        request: Request,
        tables: Vec<Table>,
        joins: Vec<JoinTable>,
        minted: mint::Minted,
    }

    fn fixture(case: &str) -> Fixture {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/kern-inventory")
            .join(case);
        let read = |name: &str| {
            std::fs::read_to_string(root.join(name))
                .unwrap_or_else(|error| panic!("{case}/{name}: {error}"))
        };
        let directory = scratch(&format!("fixture-{case}"));
        let case_json: Value = serde_json::from_str(&read("case.json")).expect("case.json");
        let mut entries = Vec::new();
        for config in case_json["configs"].as_array().expect("configs") {
            let config = config.as_str().expect("a configuration");
            write_tables(
                &directory,
                config,
                &read(&format!("head-{config}.txt")),
                &read(&format!("joins-{config}.tsv")),
                "kern-inventory-cli",
            );
            let path = |name: String| directory.join(name).to_str().expect("Unicode").to_owned();
            entries.push(serde_json::json!({
                "config": config,
                "head": path(format!("windows-{config}.tsv.gz.head")),
                "head_file": path(format!("windows-{config}.head.json.gz")),
                "joins": path(format!("joins-{config}.tsv")),
            }));
        }
        let mut value = serde_json::json!({
            "format": REQUEST_FORMAT,
            "inputs": "kern-inventory-cli",
            "tables": entries,
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "inventory": {"pages": [], "glyph_names": "-", "target": "-"},
        });
        let extras: Value = serde_json::from_str(&read("extras.json")).expect("extras.json");
        for (key, item) in extras.as_object().expect("an object") {
            value[key] = item.clone();
        }
        let request = parse_request(&value.to_string()).expect("the fixture's request");
        let spec = ams_kernel::parse::parse_spec(&read("spec.json")).expect("the fixture's spec");
        let index = SpecIndex::new(spec);
        let mut tables = Vec::new();
        let mut joins = Vec::new();
        for paths in &request.chain.tables {
            let (table, join, _) = tables::read_table(paths, &request.chain.inputs, None)
                .expect("the fixture's tables");
            tables.push(table);
            joins.push(join);
        }
        let minted = mint::mint(
            View::new(&index),
            &request.chain.extras,
            tables.iter().flat_map(|table| table.cells.iter()),
        )
        .expect("minted");
        Fixture {
            index,
            request,
            tables,
            joins,
            minted,
        }
    }

    /// The resolution of a kern request as the glyph chain's kern stage answers it: the authoring errors, an invariant's message, or `kern_pairs::answer`'s line.
    fn resolved(
        index: &SpecIndex,
        request: &KernRequest,
        joins: &[JoinTable],
    ) -> Result<String, String> {
        let collection =
            Collection::new(index, request, joins).expect("a request the collection reads");
        let collected = collection
            .collect()
            .map_err(|message| format!("internal {message}"))?;
        match kern_pairs::resolve(index, request, collection.configs(), &collected)
            .expect("resolves")
        {
            Outcome::Issues(issues) => Err(format!("issues {issues:?}")),
            Outcome::Resolved(resolution) => {
                let records = ams_kernel::kern_records::Records::new(index, &request.kern);
                Ok(kern_pairs::answer(
                    collection.configs(),
                    &collected,
                    &resolution,
                    &records,
                ))
            }
        }
    }

    /// The inventory hands the kern stage's builder (`kern_stage::kern_request`) what the glyph chain's kern stage hands it (`kern_stage::run`), over every command-line fixture: the minting's cells and ss10 copies and the tables' paths, heads and join tables, so its request's cells, realized overlay sources and copies' source cells are the stage's, its tables carry each head's beside lists and join path, and its resolution, or its refusal, is the stage's answer. It also holds two of the builder's own rules on every fixture, since the two sides share the builder and a change to it moves both alike: no realized source is a settled cell, or realized twice, and every copy names its rune's isolated cell. `tests/kern_inventory.rs` holds each fixture's whole request to its golden.
    #[test]
    fn the_kern_request_is_the_kern_stage_s() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/kern-inventory");
        let mut cases: Vec<String> = std::fs::read_dir(&root)
            .expect("the fixtures")
            .map(|entry| entry.expect("an entry").path())
            .filter(|path| path.is_dir())
            .map(|path| {
                path.file_name()
                    .expect("a name")
                    .to_str()
                    .expect("Unicode")
                    .to_owned()
            })
            .collect();
        cases.sort();
        assert!(cases.len() >= 17, "{cases:?}");
        let mut kinds = (0, 0, 0);
        for case in &cases {
            let found = fixture(case);
            let view = View::new(&found.index);
            let chain = &found.request.chain;
            let inputs = Inputs {
                view,
                payload: &chain.kern,
                cells: &found.minted.cells,
                ss10_copies: &found.minted.ss10_copies,
                paths: &chain.tables,
                tables: &found.tables,
                joins: &found.joins,
                inventory: InventoryInput {
                    words: Vec::new(),
                    marks: Vec::new(),
                    stamp: Stamp {
                        tables: String::new(),
                        manual: String::new(),
                    },
                },
            };
            let ours = kern_request(&inputs, None).expect("the inventory's request");
            let settled: std::collections::HashSet<&crate::view::Cell> =
                ours.cells.iter().map(|entry| &entry.cell).collect();
            let mut realized_once = std::collections::HashSet::new();
            for entry in &ours.realized {
                assert!(
                    !settled.contains(&entry.cell) && realized_once.insert(&entry.cell),
                    "{case}: {:?} is realized beside a settled cell or twice",
                    entry.cell
                );
            }
            for (copy, (rune, _)) in ours.ss10.iter().zip(&found.minted.ss10_copies) {
                let source = ours
                    .cells
                    .iter()
                    .chain(&ours.realized)
                    .nth(copy.source)
                    .map(|entry| &entry.cell);
                assert_eq!(
                    source,
                    Some(&crate::surface::isolated_cell(view, rune).expect("isolated")),
                    "{case}: {}",
                    copy.copy
                );
            }
            for ((entry, paths), table) in ours.tables.iter().zip(&chain.tables).zip(&found.tables)
            {
                assert_eq!(entry.config, table.config, "{case}");
                assert_eq!(entry.joins, paths.joins, "{case}");
                assert_eq!(
                    entry.beside,
                    Some(Beside {
                        lists: table.beside.clone()
                    }),
                    "{case}"
                );
            }
            let stage = crate::kern_stage::run(
                view,
                &found.index,
                &chain.kern,
                &found.minted,
                &chain.tables,
                &found.tables,
                &found.joins,
            )
            .expect("the kern stage runs");
            let ours_resolved = resolved(&found.index, &ours, &found.joins);
            match stage {
                crate::kern_stage::Stage::Resolved(stage) => {
                    kinds.0 += 1;
                    let mut cells: Vec<crate::view::Cell> =
                        ours.cells.iter().map(|entry| entry.cell.clone()).collect();
                    cells.extend(ours.realized.iter().map(|entry| entry.cell.clone()));
                    cells.extend(
                        chain
                            .kern
                            .kern_glyphs
                            .iter()
                            .map(|(name, _)| crate::kern_stage::kern_glyph_cell(name)),
                    );
                    assert_eq!(cells, stage.cells, "{case}");
                    let realized: Records = ours
                        .realized
                        .iter()
                        .map(|entry| (entry.cell.clone(), entry.record.clone()))
                        .collect();
                    assert_eq!(realized, stage.realized, "{case}");
                    let copies: Vec<(String, crate::view::Cell)> = ours
                        .ss10
                        .iter()
                        .map(|copy| (copy.copy.clone(), cells[copy.source].clone()))
                        .collect();
                    assert_eq!(copies, stage.ss10_sources, "{case}");
                    assert_eq!(ours_resolved, Ok(stage.answer.clone()), "{case}");
                }
                crate::kern_stage::Stage::Issues(issues) => {
                    kinds.1 += 1;
                    assert_eq!(ours_resolved, Err(format!("issues {issues:?}")), "{case}");
                }
                crate::kern_stage::Stage::Internal(message) => {
                    kinds.2 += 1;
                    assert_eq!(ours_resolved, Err(format!("internal {message}")), "{case}");
                }
            }
        }
        assert!(kinds.0 >= 14 && kinds.1 >= 1 && kinds.2 >= 1, "{kinds:?}");
    }

    /// Over the `world-overlay` fixture's alphabet with its copies left out and every text refused, nothing witnesses any facing pair or joined group: the document has no text, every facing pair is bare and keeps its member with no witness and no gap, and the document holds its shape.
    #[test]
    fn a_pair_nothing_witnesses_has_no_witness_text() {
        let found = fixture("world-overlay");
        let chain = &found.request.chain;
        let inputs = Inputs {
            view: View::new(&found.index),
            payload: &chain.kern,
            cells: &found.minted.cells,
            ss10_copies: &[],
            paths: &chain.tables,
            tables: &found.tables,
            joins: &found.joins,
            inventory: InventoryInput {
                words: Vec::new(),
                marks: Vec::new(),
                stamp: Stamp {
                    tables: "t".to_owned(),
                    manual: "m".to_owned(),
                },
            },
        };
        let answers = ams_kernel::kern_input::parse_settle_answers(
            "{\"format\":\"ams-settle-answers/1\",\"unlisted\":\"refused\",\"answers\":[]}",
        )
        .expect("an answer document");
        let built = build(
            &found.index,
            "spec.json",
            "request.json",
            inputs,
            Settlement::Canned(answers, "answers.json".to_owned()),
            &mut Timings::default(),
        )
        .expect("builds");
        let Built::Document(text, summary) = built else {
            panic!("a document: {built:?}");
        };
        let document: Value = serde_json::from_str(&text).expect("JSON");
        assert_eq!(document["texts"], serde_json::json!([]));
        for key in ["pairs", "joined"] {
            for item in document[key].as_array().expect("a list") {
                assert_eq!(
                    (&item["witness"], &item["at"]),
                    (&Value::Null, &Value::Null)
                );
            }
        }
        assert_eq!(summary.sources, vec![("bare".to_owned(), summary.pairs)]);
        assert_eq!(
            inventory_shape::check_document(&document),
            Vec::<String>::new()
        );
        let glyph = |name: &str| {
            document["glyphs"]
                .as_array()
                .expect("a list")
                .iter()
                .position(|glyph| glyph["name"] == name)
                .expect("a glyph")
        };
        let (flipped, half) = (glyph("qsNo.flipped.en-y0"), glyph("qsTea.half"));
        let holds = |side: &Value, cell: usize| {
            document["sides"][side.as_u64().expect("an index") as usize]["cells"]
                .as_array()
                .expect("a list")
                .contains(&Value::from(cell))
        };
        let pair = document["pairs"]
            .as_array()
            .expect("a list")
            .iter()
            .find(|pair| holds(&pair["lead"], flipped) && holds(&pair["follow"], half))
            .expect("the facing pair of flipped ·No and half ·Tea");
        assert_eq!(pair["member"], serde_json::json!([flipped, half]));
    }

    /// A key held twice is refused in the glyph chain's words, wherever it is, as `glyph_chain::parse_request` refuses it, since this module reads the request through the glyph chain's reader (the position after the words differs by the formats' lengths).
    #[test]
    fn a_key_held_twice_is_refused_as_the_glyph_chain_refuses_it() {
        for (needle, doubled) in [
            (
                "\"inputs\":\"stamp\"",
                "\"inputs\":\"stamp\",\"inputs\":\"x\"",
            ),
            ("\"narrowed\":false", "\"narrowed\":false,\"narrowed\":true"),
            ("\"y_offset\":3", "\"y_offset\":3,\"y_offset\":3"),
        ] {
            let ours = request().to_string().replacen(needle, doubled, 1);
            let mut theirs: Value = request();
            theirs["format"] = Value::from(glyph_chain::REQUEST_FORMAT);
            theirs
                .as_object_mut()
                .expect("an object")
                .remove("inventory");
            let theirs = theirs.to_string().replacen(needle, doubled, 1);
            let ours = parse_request(&ours).expect_err("refused");
            let theirs = glyph_chain::parse_request(&theirs).expect_err("refused");
            let suffix = |error: &str| {
                error
                    .split_once("request: ")
                    .and_then(|(_, rest)| rest.split_once(" at line "))
                    .map(|(said, _)| said.to_owned())
            };
            assert!(ours.contains("twice"), "{ours}");
            assert_eq!(suffix(&ours), suffix(&theirs), "{needle}");
        }
    }

    /// A configuration token reads back to the features the kernel's `stream::config_token` writes it from, and no other spelling reads, as the kernel's own `config_features` holds it (its unit tests check the two agree).
    #[test]
    fn a_configuration_token_reads_as_the_kernel_writes_it() {
        for features in [
            &[][..],
            &["ss03"],
            &["ss03", "ss05"],
            &["ss05", "ss03"],
            &["ss10", "ss03", "ss07"],
        ] {
            let token = ams_kernel::stream::config_token(features.iter().copied());
            let mut sorted: Vec<&str> = features.to_vec();
            sorted.sort_unstable();
            assert_eq!(config_features(&token), Some(sorted), "{token}");
        }
        let index = crate::fixture::index();
        assert_eq!(
            table_features(&index, "spec.json", "ss99"),
            Err("spec.json: ss99 is a feature this spec never mentions".to_owned())
        );
        assert_eq!(
            table_features(&index, "spec.json", "ss05+ss03"),
            Err("ss05+ss03 is not a configuration token in --configs= form".to_owned())
        );
        assert!(
            table_features(&index, "spec.json", "ss04").is_ok_and(|features| features.len() == 1)
        );
    }

    /// The write keeps a file already holding the bytes, with its modification time, replaces another by a rename, so a reader never sees it torn, and leaves no staging file.
    #[test]
    fn the_write_keeps_equal_bytes_and_renames_new_ones_into_place() {
        for (name, put) in [("over", put_over as Put), ("fresh", put_fresh)] {
            let directory = scratch(&format!("write-{name}"));
            let target = directory.join("deeper/kern-inventory.json");
            let target_text = target.to_str().expect("Unicode");
            assert_eq!(
                replace_output(target_text, b"one\n", put),
                Ok(FileOutcome::Changed)
            );
            let before = std::fs::metadata(&target).expect("written");
            assert_eq!(
                replace_output(target_text, b"one\n", put),
                Ok(FileOutcome::Kept)
            );
            let after = std::fs::metadata(&target).expect("kept");
            assert_eq!(before.modified().ok(), after.modified().ok());
            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt as _;
                assert_eq!(
                    replace_output(target_text, b"two\n", put),
                    Ok(FileOutcome::Changed)
                );
                let renamed = std::fs::metadata(&target).expect("renamed");
                assert_ne!(before.ino(), renamed.ino());
            }
            assert_eq!(std::fs::read(&target).expect("reads"), b"two\n");
            assert!(!Path::new(&format!("{target_text}{STAGING_SUFFIX}")).exists());
        }
    }

    /// A fresh staging file is one of the run's own: a link at the staging path is unlinked and the file it reaches keeps its bytes, and so is a file a stopped run left; a fill that fails, or a staging path that cannot be cleared, leaves the target as it was.
    #[test]
    fn a_fresh_staging_file_is_never_written_through_what_stands_there() {
        let directory = scratch("fresh");
        let at = |name: &str| directory.join(name).to_str().expect("Unicode").to_owned();
        let (target, staging, input) = (at("k.json"), at("k.json.partial"), at("input.txt"));
        std::fs::write(&input, "held\n").expect("writable");
        std::os::unix::fs::symlink(&input, &staging).expect("linkable");
        put_fresh(&target, b"one\n").expect("written");
        assert_eq!(std::fs::read(&input).expect("reads"), b"held\n");
        assert_eq!(std::fs::read(&target).expect("reads"), b"one\n");
        assert!(std::fs::symlink_metadata(&staging).is_err());
        std::fs::hard_link(&input, &staging).expect("linkable");
        put_fresh(&target, b"two\n").expect("written");
        assert_eq!(std::fs::read(&input).expect("reads"), b"held\n");
        assert_eq!(std::fs::read(&target).expect("reads"), b"two\n");
        let refused = stage_fresh(&target, |file| {
            file.write_all(b"short")?;
            Err(std::io::Error::other("no room"))
        });
        assert_eq!(refused, Err(format!("{target}: no room")));
        assert_eq!(std::fs::read(&target).expect("reads"), b"two\n");
        assert!(std::fs::symlink_metadata(&staging).is_err());
        std::fs::create_dir(&staging).expect("makeable");
        assert!(
            put_fresh(&target, b"three\n")
                .expect_err("no place to stage")
                .starts_with(&staging)
        );
        assert_eq!(std::fs::read(&target).expect("reads"), b"two\n");
    }

    /// The answers' lines: a built document with its counts, and each refusal, as one JSON line after the format.
    #[test]
    fn the_answers_are_one_line_each() {
        let summary = Summary {
            texts: 4,
            pairs: 3,
            settled: 9,
            sources: vec![("letters".to_owned(), 2), ("zwnj".to_owned(), 1)],
        };
        assert_eq!(
            written_answer(&Written::Built(summary, FileOutcome::Changed)),
            "{\"format\":\"ams-kern-inventory-answer/1\",\"state\":\"built\",\"texts\":4,\"pairs\":3,\"settled\":9,\"sources\":{\"letters\":2,\"zwnj\":1},\"file\":\"changed\"}\n"
        );
        assert_eq!(
            written_answer(&Written::Issues(
                vec!["default".to_owned(), "ss10".to_owned()],
                vec![(
                    "E-KERN-UNMATCHED".to_owned(),
                    "a record matches nothing".to_owned()
                )]
            )),
            "{\"format\":\"ams-kern-inventory-answer/1\",\"issues\":[[\"E-KERN-UNMATCHED\",\"a record matches nothing\"]],\"configs\":[\"default\",\"ss10\"]}\n"
        );
        assert_eq!(
            written_answer(&Written::Internal("broken".to_owned())),
            "{\"format\":\"ams-kern-inventory-answer/1\",\"internal\":\"broken\"}\n"
        );
        assert_eq!(
            written_answer(&Written::Refused("·Tea".to_owned())),
            "{\"format\":\"ams-kern-inventory-answer/1\",\"inventory_error\":\"\\u00b7Tea\"}\n"
        );
    }
}
