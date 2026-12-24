//! `ams-build after-tables`: everything a build does once its tables are written, in one process, which a build, a `--kern-only` pass and the accept's remake run (`run_build._run_glyph_chain`, through `engine/pipeline/after_tables_exec.py`): the glyph chain with its emission and its compile of Senior Regular and Bold ([`crate::glyph_chain::stages`], the stages `ams-build glyph-chain` runs, minting once), the chain's own files, read-back of the two fonts from their files against the emission's plan and the build's intent ([`read_back`]), and the kern inventory over the cells the chain minted ([`crate::kern_inventory`]).
//!
//! # The request
//!
//! `ams-build after-tables <spec> <request> [--candidacy-prospect] [--follower-prefer-slots-off] [--timings]` reads an `ams-spec/1` dump and one JSON object, [`REQUEST_FORMAT`], holding exactly these fields, no object in it holding a key twice:
//!
//! - `chain`: the glyph chain's request ([`crate::glyph_chain`], whose docs give its fields; `glyph_chain_exec.request_document` writes it, and `after_tables_exec.request_document` the rest), with every `outputs` path null and `answered` empty, since this run writes the chain's files itself, and with both an `emit` and a `compile`. The `emit` answers the plan (`answered` lists `plan`), and, exactly when `ship` names a path, the shipped order too (`emitted_order`) with `contexts` true; its `outputs` may name `behavior_classes.json`'s place, as a build's does. The `compile` names Bold's path, which read-back reads.
//! - `outputs`: `{"kern_tsv", "readback_summary", "kern_classes", "glyph_facts", "pipeline_summary"}`, each the path of that file: `kern.tsv`, `readback_summary.json`, `kern-classes.json`, the glyph-facts sidecar and `pipeline_summary.json`.
//! - `leftover`: null, or the path of a file to remove once the fonts are compiled (`after_tables_exec.LAYOUT_BASE_LEFTOVER`), whether or not it exists.
//! - `ship`: null, or the path the shipped order and each configuration's label context are written at ([`Shipped`]), a file or a pipe the caller hands the binary (`/dev/fd/<number>`).
//! - `commit`: null, or the commit the `[t] readback` line names (`run_build.head_commit`).
//! - `root`: the checkout the glyph files lie under, which a refusal of the intent's sources names a glyph file relative to.
//! - `inventory`: null for a run that writes no kern inventory, as the accept's remake runs, or the kern inventory request's `inventory` section, `{"pages", "glyph_names", "target"}` ([`crate::kern_inventory`]).
//!
//! **One rule holds every path the run touches: what it writes, stages, appends to, removes or hands over is a file of its own**, distinct from every other such file, from every file the run reads, and from the run's own stdout and stderr. The run refuses a request that breaks it before it writes or removes anything ([`distinct_files`]).
//!
//! - Written, removed or handed over: the paths of `outputs`, the ones the chain's `emit` and `compile` name for their files, `leftover`, `ship` and the inventory's `target`.
//! - Appended to: the file [`crate::kern_inventory::OUTPUT_COUNTS_ENV`] names, when it names one.
//! - Staged: the inventory's target and a `ship` that is a file to make are each filled at the path with [`crate::kern_inventory::STAGING_SUFFIX`] after it, and no other path of the run may name that one. The compile stages its files beside them under names that carry its process id, and removes a stopped run's ([`crate::compile::write_files`]), so no path of the run may have a name of that form in a directory the compile writes into. The compile writes through what stands at a staging name of its own, so anything there but a regular file with no other name, a symbolic link or a hard link among them, is refused; a plain file, which a stopped run that had this process id leaves, is written over.
//! - Read: the spec, the request, a table's head, head file or join table, a glyph file, the glyph-name map, a Manual page and the inventory's glyph-name map.
//!
//! Two paths are one file when they reach one device and inode, a symbolic link followed and a descriptor's path (`/dev/fd/<number>`) taken for the file or pipe open on it; or when, as spelled or with every link followed, they name one directory entry, its name compared in lower case, so two names of one directory that differ only in case are refused on any volume, whether or not it tells them apart and whether or not either file exists. A path to write, append to, remove or hand over that nothing stands at must have an ASCII name, since a volume may take two Unicode spellings of a name, composed and decomposed, for one, and this crate holds nothing to tell them by; where a file stands, its inode tells. Two fields that spell one path alike are refused as the request is parsed. A path that is a symbolic link to no file is refused, one the run reads among them, since a file the run makes could become what it reaches. So are a path to write or hand over whose directory does not exist, the inventory's target among them, which `ams-build kern-inventory` makes a directory for (a `leftover` in a directory that is not there is nothing to remove); and a `ship` outside `/dev/` and `/proc/` that is a symbolic link, whose file an earlier run may have left.
//!
//! # The run
//!
//! Four phases. A phase's refusal ends the run with what was written before it and nothing after.
//!
//! - **`glyph_chain`.** Every stage of the chain runs before any file is written, so a spec, a table or a glyph file the chain refuses, a stage's own error, and the kern stage's refusal write nothing. Then, as `glyph-chain`'s entry writes them, the texts the `emit` names a path for, unless the emission refused, and the two fonts and the feature file, unless the emission or the compile refused ([`crate::compile::write_files`]). Then `kern.tsv`; then the emission's refusal; then the shipped order is handed over (written at `ship`); then the compile's refusal; then `leftover` is removed.
//! - **`font_intent`.** The build's intent, computed from the records the chain minted (the groups a compile request lists, a later group's glyph replacing an earlier one's under the same cell in that cell's place), the glyph files and the glyph-name map the `compile` names, each rune's code point from the spec, and `root`, by read-back's own reading of those files.
//! - **`readback`.** Regular and Bold are read from the files the compile wrote and held to the plan's text as the emission serialized it, to the intent, and the sidecar's text to the font's glyph order. A refusal writes `readback_summary.json` with the summary that names it (`readback_exec.failure_summary`); otherwise the report is written there, and a report that does not pass ends the run. Then `kern-classes.json`, the coverage check's refusal, and the sidecar.
//! - **`kern_inventory`**, when the request has an `inventory`: the keep check ([`crate::kern_inventory::Sources::kept`]) leaves a document stamped for these tables, Manual pages and glyph-name map that holds the inventory's shape and lists the facing pairs the chain's kern stage resolved; otherwise the document is built over the chain's minted cells, ss10 copies, tables and join tables ([`crate::kern_inventory::write`], after the late-formation guard's whole sweep), its witnesses settled through the kernel's walks in the engine's default modes less the ones the two mode flags turn off, and put in place.
//!
//! Then `pipeline_summary.json`: the chain's summary fields with the emission's `gsub_rule_count` after `total_glyphs` and `kern_rules` after `kern_facing_pairs`, and `font` and `bold_font`, the two paths the `compile` names, after them, indented by two spaces with a trailing newline.
//!
//! Before read-back the run drops everything the chain made but what the later phases read: the plan's text, the sidecar's and `kern-classes.json`'s texts, the summary, the variation sequences, the intent's sources, and, when the request has an `inventory`, the settled cells' records, the ss10 copies, the tables, the join tables and the facing pairs' names. A run with no `inventory` keeps none of those five: its chain drops the tables and the join tables before its compile, as `glyph-chain` does.
//!
//! `kern.tsv`, `readback_summary.json`, `kern-classes.json`, the sidecar and `pipeline_summary.json` are each written in place unless the file there already holds the same bytes, and counted when [`crate::kern_inventory::OUTPUT_COUNTS_ENV`] names a file, as `output_sink.write_output(…, keep_if_equal=True)` writes and counts them ([`write_output`]); the inventory is put in place and counted as `ams-build kern-inventory` does it, but for its staging file, which this run makes exclusively and never writes through what stands at its path ([`crate::kern_inventory::put_fresh`]); the chain's own files are written as `glyph-chain` writes them, uncounted.
//!
//! # The shipped order
//!
//! At `ship`, one line of compact JSON, `{"format": "ams-shipped-order/1", "order": <bytes>, "contexts": [[<configuration>, <bytes>], …]}` and a newline, then the shipped settlement order's bytes (`emitted_order`, [`crate::emit`]), then each configuration's context's bytes in table order, each as many bytes as the line counts. A run inside this crate takes the order as a value instead ([`phases_in`]'s `ship`).
//!
//! - **A pipe** the caller hands the binary (`/dev/fd/<number>`) is the hand-off a build uses. The reader takes the line and then the counted bytes, so it holds the whole order while the run goes on to read-back, and it does not wait for the end of the stream, which comes only when the process exits, since the binary writes through a second descriptor and keeps the one it inherited. Fewer bytes than the line counts at the end of the stream are a short order, and no byte at all means the run handed none over: it refused before or in its emission. The binary writes the order in one piece and waits in that write until the pipe is drained, so the reader drains it beside stdout and stderr.
//! - **A regular file** is for the tests and for a caller that reads the order once the run is over: a `ship` outside `/dev/` and `/proc/` that names a regular file or nothing. It is filled at its staging path and renamed into place ([`crate::kern_inventory::stage_fresh`]), so the path holds the whole order or none, and a write that fails leaves neither file. A regular file already at the path is removed when the run starts, before any phase and once the request's paths are known to be distinct, so a run that hands no order over leaves no earlier run's order there to be read as its own.
//! - **Anything else at the path** is written as it stands and never removed: a path under `/dev/` or `/proc/`, which names a descriptor the caller holds, whatever is open on it, and a named pipe. So a regular file handed over as `/dev/fd/<number>` is written in place, keeps what it held when the run hands no order over, and holds a short order when the write fails.
//!
//! # The lines
//!
//! On stderr, each written whole as it happens: every `[warn] the feature text: <warning>` of the feature compiler; then, when a policy record, a `from:` or `toward:` scope or an unlock is exercised by no window, one `[warn]` line that names the first of them and counts the rest, which `unused_records` in the summary lists whole; when a kern record decides no pair, one `[warn]` line that names every such record; and with `--timings` the build's console lines, in `engine/tools/console.py`'s format: `[phase] <name>` as each phase starts; the chain's own `[t]` lines after its stages ([`crate::glyph_chain`]); `[t] glyph_chain <secs>s facing_pairs=<n> kern_rules=<n> rss_gb=<peak>` (no kern rule for a refused emission); `[t] font_intent <secs>s`; `[t] readback <secs>s` with the commit, the settlement lookup's figures and the peak, written before a report that does not pass ends the run; and `[t] kern_inventory <secs>s kept=true`, or `facing_pairs=<n> texts=<n> settled=<n>`, each source's count and the peak. A peak is this process's resident peak when the line is written ([`crate::peak`]), the highest of every phase so far and no phase's own, left out where it cannot be read.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-after-tables/1", "phases", …}` ([`ANSWER_FORMAT`]): `phases` lists each phase that ran to its `[t]` line, in order, `{"name", "seconds", "resident", "footprint"}`, its seconds, and this process's resident peak and peak footprint in bytes at its end, each null where it cannot be read; then one of:
//!
//! - `summary`: the object `pipeline_summary.json` holds, for a run that wrote everything, and after it, when the font's rules are the table `every-set`'s, `ships`, that name ([`crate::emit::Emitted::ships`]); a run whose font holds the fold of the configurations' tables has no `ships`, so a caller that asked for the one table can tell that it did not get it;
//! - `refused`: `{"class", "message"}`, the exception `after_tables_exec.run` raises for the refusal and its message, and for `KernError` `issues` after them, the authoring errors as `[code, message]` pairs. The classes: `GlyphChainError` (the chain refuses the spec, a table, a glyph file, or a stage fails; or one of its own files cannot be written), `KernError` and `KernInternalError` (the kern stage's, the chain's or the inventory's), `KernPlanError` and `EmitError` (the emission's), `FontCompileError`, `FontSourceError` (the intent's sources), `ReadbackRunError` (read-back refuses the font, the plan, the sidecar or the intent), `ReadbackError` (the report does not pass), `GlyphFactsError` (the sidecar does not cover the font), `KernInventoryRefusal` (the inventory refuses its input: a page reference, a formation question the guard cannot answer, a file it cannot read or write) and `KernInventoryError` (the inventory cannot be built).
//!
//! The exit status is 0 either way.
//!
//! # Errors
//!
//! A request that is not what these docs describe or cannot be read, a path that breaks the rule of **The request**, one of this run's own files that cannot be written, a `leftover` that is there and cannot be removed, a regular file at `ship` that cannot be removed, a shipped order that cannot be written and a line that cannot be written exit 1 with `ams-build: ` and a one-line message on stderr and nothing on stdout, whatever the run wrote before it. A usage mistake exits 2 with nothing on stdout and, on stderr, `ams-build: ` and the line naming it, if any, then [`USAGE`]: a missing or extra positional, and a flag the subcommand does not spell.

mod read_back;

use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

use ams_kernel::engine::EngineModes;
use ams_kernel::fold::JoinTable;
use ams_kernel::hash::HashMap;
use ams_kernel::index::SpecIndex;
use serde_json::Value;

use crate::compile;
use crate::emit::Emission;
use crate::glyph_chain::{self, ChainCompiled, Chained, name, object, unique};
use crate::kern_inventory::{self, FileOutcome, InventoryRequest, Settlement, Sources, Written};
use crate::mint::{Minted, Records};
use crate::peak;
use crate::pyjson::{Json, indented, push_compact, push_string};
use crate::settle::Modes;
use crate::tables::Table;
use crate::view::{Cell, View};

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-after-tables-request/1";
/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-after-tables/1";
/// The `format` of the line a shipped order starts with.
pub const SHIPPED_FORMAT: &str = "ams-shipped-order/1";
/// The usage line a usage mistake writes after the line naming it.
pub const USAGE: &str = "usage: ams-build after-tables <spec> <request> [--candidacy-prospect] [--follower-prefer-slots-off] [--timings]";

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "chain",
    "outputs",
    "leftover",
    "ship",
    "commit",
    "root",
    "inventory",
];
const OUTPUT_FIELDS: &[&str] = &[
    "kern_tsv",
    "readback_summary",
    "kern_classes",
    "glyph_facts",
    "pipeline_summary",
];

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

/// What `after-tables` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub spec: &'a str,
    pub request: &'a str,
    pub modes: Modes,
    pub timings: bool,
}

/// Reads `after-tables`' arguments: the spec and the request, and the two mode flags and `--timings`, each given once or more. A usage mistake is `Err` with the line naming it, if any.
pub fn plan(rest: &[String]) -> Result<Plan<'_>, Option<String>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut modes = Modes::default();
    let mut timings = false;
    for argument in rest {
        match argument.as_str() {
            "--candidacy-prospect" => modes.simulated_prospect = false,
            "--follower-prefer-slots-off" => modes.follower_prefer_slots = false,
            "--timings" => timings = true,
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
        modes,
        timings,
    })
}

/// Where each of the run's own files is written.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Outputs {
    pub kern_tsv: String,
    pub readback_summary: String,
    pub kern_classes: String,
    pub glyph_facts: String,
    pub pipeline_summary: String,
}

/// One parsed request.
#[derive(Clone, Debug)]
pub struct Request {
    pub chain: glyph_chain::Request,
    pub outputs: Outputs,
    pub leftover: Option<String>,
    pub ship: Option<String>,
    pub commit: Option<String>,
    pub root: String,
    pub inventory: Option<InventoryRequest>,
    /// Whether the emission's shipped order is handed over, at `ship` or, for a run whose caller takes it in memory, nowhere on disk ([`parse_handing`]).
    pub hands: bool,
}

impl Request {
    /// The chain's `compile`, which a parsed request always holds.
    fn compile(&self) -> &glyph_chain::CompileField {
        self.chain
            .compile
            .as_ref()
            .expect("a parsed request holds a compile")
    }
}

/// Parses one request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<Request, String> {
    parse(input, false)
}

/// Parses the request of a run that hands its shipped order to its caller in memory ([`phases_in`]): one whose `ship` is null, and whose emission answers the order and its contexts all the same.
pub fn parse_handing(input: &str) -> Result<Request, String> {
    parse(input, true)
}

fn parse(input: &str, in_memory: bool) -> Result<Request, String> {
    let mut reader = serde_json::Deserializer::from_str(input);
    serde::Deserializer::deserialize_any(&mut reader, unique::Unique)
        .and_then(|_| reader.end())
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let value: Value = serde_json::from_str(input)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    if let Value::Object(top) = &value
        && top.get("format").and_then(Value::as_str) != Some(REQUEST_FORMAT)
    {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top.get("format")
                .map_or("absent".to_owned(), ToString::to_string)
        ));
    }
    let top = object(&value, "the request", REQUEST_FIELDS)?;
    let chain = glyph_chain::parse_request(&top["chain"].to_string())
        .map_err(|error| format!("chain: {error}"))?;
    let chain_outputs = &chain.outputs;
    if [
        &chain_outputs.kern_tsv,
        &chain_outputs.kern_classes,
        &chain_outputs.glyph_facts,
        &chain_outputs.summary,
    ]
    .iter()
    .any(|path| path.is_some())
        || !chain.answered.is_empty()
    {
        return Err(
            "chain names a glyph chain file to write or answer, which this run writes itself: every `chain.outputs` path is null and `chain.answered` is empty"
                .to_owned(),
        );
    }
    let optional = |field: &str| -> Result<Option<String>, String> {
        match &top[field] {
            Value::Null => Ok(None),
            other => name(other, field).map(Some),
        }
    };
    let ship = optional("ship")?;
    let Some(emit) = &chain.emit else {
        return Err("chain asks for no emission, whose plan read-back reads".to_owned());
    };
    let answers = |text: &str| emit.answered.iter().any(|held| held == text);
    if !answers("plan") {
        return Err(
            "chain.emit.answered does not list plan, which read-back reads as the emission serialized it"
                .to_owned(),
        );
    }
    if in_memory && ship.is_some() {
        return Err(
            "ship names a path, where the run hands the shipped order over itself".to_owned(),
        );
    }
    let hands = in_memory || ship.is_some();
    if answers("emitted_order") != hands || emit.contexts != hands {
        return Err(if in_memory {
            "chain.emit does not answer the shipped order and its contexts, which the run hands over: `emitted_order` in `chain.emit.answered` and `chain.emit.contexts` true"
        } else {
            "chain.emit answers the shipped order and its contexts exactly when `ship` names where they go: `emitted_order` in `chain.emit.answered` and `chain.emit.contexts` true with a `ship` path, neither with a null `ship`"
        }
        .to_owned());
    }
    let Some(compile) = &chain.compile else {
        return Err("chain asks for no compile, whose fonts read-back reads".to_owned());
    };
    if compile.bold.is_none() {
        return Err(
            "chain.compile.outputs.bold is null, where the run compiles Bold beside Regular and reads both back"
                .to_owned(),
        );
    }
    let outputs = object(&top["outputs"], "outputs", OUTPUT_FIELDS)?;
    let path = |field: &str| name(&outputs[field], &format!("outputs.{field}"));
    let outputs = Outputs {
        kern_tsv: path("kern_tsv")?,
        readback_summary: path("readback_summary")?,
        kern_classes: path("kern_classes")?,
        glyph_facts: path("glyph_facts")?,
        pipeline_summary: path("pipeline_summary")?,
    };
    let leftover = optional("leftover")?;
    let commit = optional("commit")?;
    let root = name(&top["root"], "root")?;
    let inventory = match &top["inventory"] {
        Value::Null => None,
        section => Some(kern_inventory::parse_section(section)?),
    };
    let request = Request {
        chain,
        outputs,
        leftover,
        ship,
        commit,
        root,
        inventory,
        hands,
    };
    let named = request.named_paths();
    for (at, (field, path)) in named.iter().enumerate() {
        if let Some((earlier, _)) = named[..at].iter().find(|(_, held)| held == path) {
            return Err(format!("{field} names the path {earlier} names, {path}"));
        }
    }
    drop(named);
    Ok(request)
}

impl Request {
    /// Every path the request names for a file the run writes, removes or hands over, each with the field that names it: the chain's `emit` outputs and `compile` paths, then this run's own.
    fn named_paths(&self) -> Vec<(String, &str)> {
        let compile = self.compile();
        let mut named: Vec<(String, &str)> = self
            .chain
            .emit
            .iter()
            .flat_map(|emit| emit.outputs.iter())
            .filter_map(|(field, path)| {
                path.as_deref()
                    .map(|path| (format!("chain.emit.outputs.{field}"), path))
            })
            .collect();
        let own: [(&str, Option<&str>); 11] = [
            ("chain.compile.outputs.regular", Some(&compile.regular)),
            ("chain.compile.outputs.bold", compile.bold.as_deref()),
            ("chain.compile.fea", compile.fea.as_deref()),
            ("outputs.kern_tsv", Some(&self.outputs.kern_tsv)),
            (
                "outputs.readback_summary",
                Some(&self.outputs.readback_summary),
            ),
            ("outputs.kern_classes", Some(&self.outputs.kern_classes)),
            ("outputs.glyph_facts", Some(&self.outputs.glyph_facts)),
            (
                "outputs.pipeline_summary",
                Some(&self.outputs.pipeline_summary),
            ),
            ("leftover", self.leftover.as_deref()),
            ("ship", self.ship.as_deref()),
            (
                "inventory.target",
                self.inventory
                    .as_ref()
                    .map(|section| section.target.as_str()),
            ),
        ];
        named.extend(
            own.into_iter()
                .filter_map(|(field, path)| path.map(|path| (field.to_owned(), path))),
        );
        named
    }
}

impl Request {
    /// Every file the run reads, each with what names it: the spec dump at `spec`, the request at `request_name`, each configuration's head, head file and join table, the glyph files and the glyph-name map the compile and the intent read, and the inventory's Manual pages and glyph-name map.
    fn read_paths<'a>(&'a self, spec: &'a str, request_name: &'a str) -> Vec<(String, &'a str)> {
        let mut read = vec![
            ("the spec".to_owned(), spec),
            ("the request".to_owned(), request_name),
        ];
        for (at, table) in self.chain.tables.iter().enumerate() {
            for (field, path) in [
                ("head", &table.head),
                ("head_file", &table.head_file),
                ("joins", &table.joins),
            ] {
                read.push((format!("chain.tables[{at}].{field}"), path.as_str()));
            }
        }
        let compile = self.compile();
        for (at, path) in compile.glyph_files.iter().flatten().enumerate() {
            read.push((format!("chain.compile.glyph_files[{at}]"), path.as_str()));
        }
        read.push((
            "chain.compile.glyph_names".to_owned(),
            compile.glyph_names.as_str(),
        ));
        if let Some(section) = &self.inventory {
            for (at, (_, path)) in section.pages.iter().enumerate() {
                read.push((format!("inventory.pages[{at}].path"), path.as_str()));
            }
            read.push((
                "inventory.glyph_names".to_owned(),
                section.glyph_names.as_str(),
            ));
        }
        read
    }
}

/// A directory entry: the device and inode of the directory and the entry's name in lower case, so two names of one directory that differ only in case are one place on any volume.
pub type Place = (u64, u64, String);

/// What a path reaches, for telling two paths to one file: the device and inode of what is there, `None` for a path nothing is at, and the places that name it, as the path is spelled and, for what is there, with every link followed.
#[derive(Debug)]
pub struct Reached {
    pub inode: Option<(u64, u64)>,
    pub places: Vec<Place>,
}

impl Reached {
    /// Whether the two are one file, as the module docstring's **The request** says.
    pub fn is(&self, other: &Self) -> bool {
        (self.inode.is_some() && self.inode == other.inode)
            || self.places.iter().any(|place| other.places.contains(place))
    }
}

/// Why a path cannot be told from another: a symbolic link to no file, or an error of the file system's.
#[derive(Debug)]
pub enum Untold {
    Dangling,
    Error(String),
}

/// The [`Place`] `path` names as it is spelled: `None` for a path with no last name or whose directory does not exist.
fn place(path: &Path) -> std::io::Result<Option<Place>> {
    use std::os::unix::fs::MetadataExt as _;
    let Some(name) = path.file_name() else {
        return Ok(None);
    };
    match std::fs::metadata(directory_of(path)) {
        Ok(meta) => Ok(Some((
            meta.dev(),
            meta.ino(),
            name.to_string_lossy().to_lowercase(),
        ))),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// The directory `path` lies in, the working directory for a bare name.
fn directory_of(path: &Path) -> &Path {
    path.parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
}

/// The device and inode of the file at `path`, whose metadata is `meta` and whose path with every link followed is `real`. On macOS a path under `/dev/fd` has a device of its own and the low half of the inode, so there the file open on the descriptor is asked: opening such a path there duplicates the descriptor, which neither waits nor truncates.
fn inode_of(path: &Path, meta: &std::fs::Metadata, real: Option<&Path>) -> (u64, u64) {
    use std::os::unix::fs::MetadataExt as _;
    if cfg!(target_os = "macos") && real.unwrap_or(path).starts_with("/dev/fd") {
        for write in [true, false] {
            let opened = std::fs::OpenOptions::new()
                .write(write)
                .read(!write)
                .open(path);
            if let Ok(held) = opened.and_then(|file| file.metadata()) {
                return (held.dev(), held.ino());
            }
        }
    }
    (meta.dev(), meta.ino())
}

/// What `path` reaches: `Ok(None)` for a path in a directory that does not exist.
pub fn reached(path: &Path) -> Result<Option<Reached>, Untold> {
    let told = |error: std::io::Error| Untold::Error(format!("{}: {error}", path.display()));
    match std::fs::metadata(path) {
        Ok(meta) => {
            let real = std::fs::canonicalize(path).ok();
            let mut places: Vec<Place> = Vec::new();
            for spelled in [Some(path), real.as_deref()].into_iter().flatten() {
                places.extend(place(spelled).map_err(told)?);
            }
            Ok(Some(Reached {
                inode: Some(inode_of(path, &meta, real.as_deref())),
                places,
            }))
        }
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => Err(told(error)),
        Err(_) if std::fs::symlink_metadata(path).is_ok() => Err(Untold::Dangling),
        Err(_) if path.file_name().is_none() => {
            Err(Untold::Error(format!("{} names no file", path.display())))
        }
        Err(_) => Ok(place(path).map_err(told)?.map(|place| Reached {
            inode: None,
            places: vec![place],
        })),
    }
}

/// This process's stdout and stderr, each with the device and inode of what is open on it.
pub fn own_streams() -> Vec<(&'static str, (u64, u64))> {
    use std::os::fd::AsFd as _;
    use std::os::unix::fs::MetadataExt as _;
    let (stdout, stderr) = (std::io::stdout(), std::io::stderr());
    [("stdout", stdout.as_fd()), ("stderr", stderr.as_fd())]
        .into_iter()
        .filter_map(|(name, stream)| {
            let file = std::fs::File::from(stream.try_clone_to_owned().ok()?);
            let meta = file.metadata().ok()?;
            Some((name, (meta.dev(), meta.ino())))
        })
        .collect()
}

/// Holds a request to the rule of the module docstring's **The request**, over the spec dump at `spec` and the request at `request_name`, naming in a refusal the fields and their paths. Of a file the run reads only a symbolic link to no file is refused: one that is not there or cannot be told is left to its reader.
pub fn distinct_files(spec: &str, request_name: &str, request: &Request) -> Result<(), String> {
    let dangling = |what: &str, path: &str| {
        format!(
            "{what} names {path}, a symbolic link to no file, which could become a link to one the run writes"
        )
    };
    let mut read: Vec<(Reached, String, String)> = Vec::new();
    for (what, path) in request.read_paths(spec, request_name) {
        match reached(Path::new(path)) {
            Ok(Some(found)) => read.push((found, what, path.to_owned())),
            Err(Untold::Dangling) => return Err(dangling(&what, path)),
            Ok(None) | Err(Untold::Error(_)) => {}
        }
    }
    let streams = own_streams();
    let own_stream = |found: &Reached| {
        streams
            .iter()
            .find(|(_, inode)| found.inode == Some(*inode))
            .map(|(name, _)| *name)
    };
    let mut named: Vec<(String, PathBuf)> = request
        .named_paths()
        .into_iter()
        .map(|(field, path)| (field, PathBuf::from(path)))
        .collect();
    if let Some(counts) =
        std::env::var_os(kern_inventory::OUTPUT_COUNTS_ENV).filter(|path| !path.is_empty())
    {
        named.push((
            kern_inventory::OUTPUT_COUNTS_ENV.to_owned(),
            PathBuf::from(counts),
        ));
    }
    let mut written: Vec<(Reached, String, String)> = Vec::new();
    for (field, file) in named {
        let path = file.display().to_string();
        let found = match reached(&file) {
            Ok(Some(found)) => found,
            // Nothing is removed from a directory that is not there, and nothing appended.
            Ok(None) if field == "leftover" || field == kern_inventory::OUTPUT_COUNTS_ENV => {
                continue;
            }
            Ok(None) => {
                return Err(format!(
                    "{field} names {path}, whose directory does not exist"
                ));
            }
            Err(Untold::Dangling) => return Err(dangling(&field, &path)),
            Err(Untold::Error(error)) => return Err(error),
        };
        if let Some(stream) = own_stream(&found) {
            return Err(format!("{field} names the run's own {stream}: {path}"));
        }
        if let Some((_, earlier, other)) = written.iter().find(|(known, _, _)| known.is(&found)) {
            return Err(format!(
                "{field} names the file {earlier} names: {path} and {other} are one file"
            ));
        }
        if let Some((_, what, other)) = read.iter().find(|(known, _, _)| known.is(&found)) {
            return Err(format!(
                "{field} names a file the run reads, {what}: {path} and {other} are one file"
            ));
        }
        if found.inode.is_none() && found.places.iter().any(|(_, _, name)| !name.is_ascii()) {
            return Err(format!(
                "{field} names {path}, where nothing stands and whose name is not ASCII, so another spelling of it could not be told from it"
            ));
        }
        written.push((found, field, path));
    }
    if let Some(path) = &request.ship
        && !names_a_descriptor(path)
        && std::fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_symlink())
    {
        return Err(format!(
            "ship names {path}, a symbolic link, where it names the file or the pipe itself"
        ));
    }
    let target = request.inventory.as_ref().map(|section| &section.target);
    let order = request.ship.as_ref().filter(|path| is_staged_order(path));
    let mut staged: Vec<Reached> = Vec::new();
    for (field, path) in [("inventory.target", target), ("ship", order)] {
        let Some(path) = path else { continue };
        let staging = format!("{path}{}", kern_inventory::STAGING_SUFFIX);
        let entry = staging_entry(Path::new(&staging)).map_err(|e| format!("{staging}: {e}"))?;
        if let Some((_, what, other)) = written
            .iter()
            .chain(&read)
            .find(|(known, _, _)| known.is(&entry))
        {
            return Err(format!(
                "{what} names the file {field} is staged at: {other} and {staging} are one file"
            ));
        }
        if let Some(stream) = own_stream(&entry) {
            return Err(format!(
                "{field} is staged at the run's own {stream}: {staging}"
            ));
        }
        staged.push(entry);
    }
    if let [target, order] = staged.as_slice()
        && target.is(order)
    {
        return Err("inventory.target and ship are staged at one file".to_owned());
    }
    let compile = request.compile();
    let compiled: Vec<(&str, &String)> = [
        ("chain.compile.outputs.regular", Some(&compile.regular)),
        ("chain.compile.outputs.bold", compile.bold.as_ref()),
        ("chain.compile.fea", compile.fea.as_ref()),
    ]
    .into_iter()
    .filter_map(|(field, path)| path.map(|path| (field, path)))
    .collect();
    let mut directories: Vec<(u64, u64)> = Vec::new();
    for (field, path) in &compiled {
        let held = place(Path::new(path)).ok().flatten();
        directories.extend(held.map(|(device, inode, _)| (device, inode)));
        // Every index a compile of these files gives one, so the check rests on no order of theirs.
        for index in 0..compiled.len() {
            let staging = compile::staging_path(path, index);
            let told = |e: std::io::Error| format!("{}: {e}", staging.display());
            if let Some(stream) = own_stream(&staging_entry(&staging).map_err(told)?) {
                return Err(format!(
                    "{field} is staged at the run's own {stream}: {}",
                    staging.display()
                ));
            }
            if !is_free_to_fill(&staging).map_err(told)? {
                return Err(format!(
                    "{field} is staged at {}, where a link or something other than a regular file stands, which the compile would write through",
                    staging.display()
                ));
            }
        }
    }
    for (found, what, path) in written.iter().chain(&read) {
        if found.places.iter().any(|(device, inode, name)| {
            directories.contains(&(*device, *inode)) && compile::is_staged_name(name)
        }) {
            return Err(format!(
                "{what} names {path}, a name the compile stages its files under in that directory"
            ));
        }
    }
    Ok(())
}

/// Whether creating the file at `path` as [`compile::write_files`] does, which opens and truncates what is there, reaches no other path's file: nothing stands there, or a regular file with no other name.
fn is_free_to_fill(path: &Path) -> std::io::Result<bool> {
    use std::os::unix::fs::MetadataExt as _;
    match std::fs::symlink_metadata(path) {
        Ok(meta) => Ok(meta.file_type().is_file() && meta.nlink() == 1),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(true),
        Err(error) => Err(error),
    }
}

/// What stands at a staging path, a symbolic link taken for itself, since the run unlinks what is there and makes a file of its own.
pub fn staging_entry(path: &Path) -> std::io::Result<Reached> {
    use std::os::unix::fs::MetadataExt as _;
    let inode = match std::fs::symlink_metadata(path) {
        Ok(meta) => Some((meta.dev(), meta.ino())),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
        Err(error) => return Err(error),
    };
    Ok(Reached {
        inode,
        places: place(path)?.into_iter().collect(),
    })
}

/// Whether the `ship` path `path` lies under `/dev/` or `/proc/`, where a path names a descriptor the caller holds.
fn names_a_descriptor(path: &str) -> bool {
    std::fs::canonicalize(directory_of(Path::new(path)))
        .is_ok_and(|directory| directory.starts_with("/dev") || directory.starts_with("/proc"))
}

/// Whether the shipped order at the `ship` path `path` is a file the run makes, staged and renamed: a regular file or nothing at a path that names no descriptor.
fn is_staged_order(path: &str) -> bool {
    !names_a_descriptor(path)
        && std::fs::symlink_metadata(path).map_or(true, |meta| meta.file_type().is_file())
}

/// Removes the regular file an earlier run left at the `ship` path `path`, as the module docstring's **The shipped order** says: only a regular file the path itself names, never a symbolic link, and never a path that names a descriptor the caller holds.
fn remove_stale_order(path: &str) -> Result<(), String> {
    if !names_a_descriptor(path)
        && std::fs::symlink_metadata(path).is_ok_and(|meta| meta.file_type().is_file())
    {
        std::fs::remove_file(path).map_err(|error| format!("{path}: {error}"))?;
    }
    Ok(())
}

/// The shipped settlement order and each configuration's label context, in table order, as the emission wrote them: what the shipped-order walks read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Shipped {
    pub order: String,
    pub contexts: Vec<(String, String)>,
}

impl Shipped {
    /// The line a shipped order written at a path starts with, as the module docstring says, its newline included.
    pub fn header(&self) -> String {
        let contexts = Json::List(
            self.contexts
                .iter()
                .map(|(config, text)| Json::List(vec![Json::str(config), Json::count(text.len())]))
                .collect(),
        );
        let mut line = String::new();
        push_compact(
            &mut line,
            &Json::Object(vec![
                ("format".to_owned(), Json::str(SHIPPED_FORMAT)),
                ("order".to_owned(), Json::count(self.order.len())),
                ("contexts".to_owned(), contexts),
            ]),
        );
        line.push('\n');
        line
    }

    /// Writes the order at `path`, as the module docstring's **The shipped order** says.
    pub fn write(&self, path: &str) -> Result<(), String> {
        let fill = |file: &mut std::fs::File| {
            file.write_all(self.header().as_bytes())?;
            file.write_all(self.order.as_bytes())?;
            for (_, text) in &self.contexts {
                file.write_all(text.as_bytes())?;
            }
            file.flush()
        };
        if is_staged_order(path) {
            return kern_inventory::stage_fresh(path, fill);
        }
        std::fs::File::create(path)
            .and_then(|mut file| fill(&mut file))
            .map_err(|error| format!("{path}: {error}"))
    }
}

/// One phase that ran to its `[t]` line: its seconds, and this process's resident peak and peak footprint in bytes at its end.
#[derive(Clone, Debug, PartialEq)]
pub struct Phase {
    pub name: &'static str,
    pub seconds: f64,
    pub resident: Option<u64>,
    pub footprint: Option<u64>,
}

/// A refusal: the exception `after_tables_exec.run` raises for it, its message, and for the kern stage's authoring errors each `(code, message)`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Refusal {
    pub class: &'static str,
    pub message: String,
    pub issues: Option<Vec<(String, String)>>,
}

impl Refusal {
    fn new(class: &'static str, message: String) -> Self {
        Self {
            class,
            message,
            issues: None,
        }
    }

    /// `kern.KernError` over `issues`, its message each `<code>: <message>` on a line of its own.
    fn kern(issues: Vec<(String, String)>) -> Self {
        let lines: Vec<String> = issues
            .iter()
            .map(|(code, message)| format!("{code}: {message}"))
            .collect();
        Self {
            class: "KernError",
            message: lines.join("\n"),
            issues: Some(issues),
        }
    }
}

/// What a run that wrote everything made: the object `pipeline_summary.json` holds, and the one table whose rules are in the font, `None` for the fold ([`crate::emit::Emitted::ships`]).
#[derive(Clone, Debug)]
pub struct Made {
    pub summary: Json,
    pub ships: Option<&'static str>,
}

/// What a run came to: the phases that ran, and what it made or the refusal that ended it.
pub struct Ended {
    pub phases: Vec<Phase>,
    pub result: Result<Made, Refusal>,
}

/// The lines a run writes on stderr, as the module docstring's **The lines** says: each written whole in one call and flushed.
pub struct Lines<'w> {
    out: &'w mut dyn std::io::Write,
    timings: bool,
}

impl<'w> Lines<'w> {
    /// Lines written to `out`, the `[phase]` and `[t]` lines among them only with `timings`.
    pub fn new(out: &'w mut dyn std::io::Write, timings: bool) -> Self {
        Self { out, timings }
    }

    fn write(&mut self, text: &str) -> Result<(), String> {
        self.out
            .write_all(text.as_bytes())
            .and_then(|()| self.out.flush())
            .map_err(|error| format!("stderr: {error}"))
    }

    fn phase(&mut self, name: &str) -> Result<(), String> {
        if !self.timings {
            return Ok(());
        }
        self.write(&format!("[phase] {name}\n"))
    }

    /// The chain's own `[t]` lines, as its timings write them.
    fn chain(&mut self, lines: &str) -> Result<(), String> {
        if !self.timings {
            return Ok(());
        }
        self.write(lines)
    }

    /// `console.timing`'s line: the label, the seconds to a tenth, and a tail that is not empty after a space.
    fn timing(&mut self, label: &str, seconds: f64, tail: &str) -> Result<(), String> {
        if !self.timings {
            return Ok(());
        }
        let suffix = if tail.is_empty() {
            String::new()
        } else {
            format!(" {tail}")
        };
        self.write(&format!("[t] {label} {seconds:.1}s{suffix}\n"))
    }

    fn warn(&mut self, warning: &str) -> Result<(), String> {
        self.write(&format!("[warn] the feature text: {warning}\n"))
    }

    /// The line that names the chain's unused records, when `summary` lists any.
    fn unused_records(&mut self, summary: &Json) -> Result<(), String> {
        match unused_records_line(&unused_records(summary)) {
            Some(line) => self.write(&line),
            None => Ok(()),
        }
    }

    /// The line that names the kern records that decide no pair ([`crate::kern_stage::Resolved`]'s `undecided`), when there are any.
    fn undecided_kern(&mut self, records: &[String]) -> Result<(), String> {
        if records.is_empty() {
            return Ok(());
        }
        self.write(&format!(
            "[warn] another record decides every pair these kern records match, so they change nothing: {}\n",
            records.join(", ")
        ))
    }
}

/// How many unused records the line names before it counts the rest: a build of a few runes leaves most of the others' records unused.
const UNUSED_RECORDS_NAMED: usize = 8;

/// The records the chain's summary lists as exercised by no window ([`crate::defects`]'s dead-policy check). A policy record or an unlock among them does nothing. A label that ends in `.scope` is a `from:` or `toward:` no join passed, which may still be what keeps other joins out.
fn unused_records(summary: &Json) -> Vec<&str> {
    let Json::Object(fields) = summary else {
        return Vec::new();
    };
    let listed = fields.iter().find(|(key, _)| key == "unused_records");
    let Some((_, Json::List(records))) = listed else {
        return Vec::new();
    };
    records
        .iter()
        .filter_map(|record| match record {
            Json::Str(record) => Some(record.as_str()),
            _ => None,
        })
        .collect()
}

/// The `[warn]` line for the unused records, or None for none.
fn unused_records_line(records: &[&str]) -> Option<String> {
    let named = records.get(..UNUSED_RECORDS_NAMED).unwrap_or(records);
    let rest = match records.len() - named.len() {
        0 => String::new(),
        more => format!(", and {more} more"),
    };
    (!records.is_empty()).then(|| {
        format!(
            "[warn] no window uses these (unused_records in pipeline_summary.json): {}{rest}\n",
            named.join(", ")
        )
    })
}

/// `peak_rss.rss_token`: the resident peak in decimal gigabytes to two places.
fn rss_token(bytes: u64) -> String {
    format!("rss_gb={:.2}", bytes as f64 / 1e9)
}

/// Ends the phase `name`, begun at `since`: records it with this process's peaks and returns its seconds and its resident peak.
fn end_phase(done: &mut Vec<Phase>, name: &'static str, since: Instant) -> (f64, Option<u64>) {
    let seconds = since.elapsed().as_secs_f64();
    let resident = peak::resident_peak_bytes();
    done.push(Phase {
        name,
        seconds,
        resident,
        footprint: peak::footprint_peak_bytes(),
    });
    (seconds, resident)
}

#[cfg(test)]
thread_local! {
    /// Under test, each path a run on this thread wrote, kept, handed over or removed, in the order it did.
    static SEQUENCE: std::cell::RefCell<Vec<String>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// Notes that the run has just written, kept, handed over or removed the file at `path`. Under test the paths are recorded in their order (`SEQUENCE`), which holds the order of the run's writes, the uncounted ones among them, without reading a clock; a build of the binary records nothing.
#[cfg_attr(not(test), allow(unused_variables))]
fn wrote(path: &str) {
    #[cfg(test)]
    SEQUENCE.with(|sequence| sequence.borrow_mut().push(path.to_owned()));
}

/// What a run waits and writes through. A run of the subcommand waits for nothing and writes in place ([`InPlace`]); one that runs beside others in its process may be given up between two steps, and each of its files stands whole or not at all whatever ends the process.
pub trait Host {
    /// Asked before each step that writes, removes or starts a phase: an error ends the run there.
    fn go_on(&self) -> Result<(), String>;
    /// Waits for `config`'s tables, or tells why they will not come.
    fn ready(&self, config: &str) -> Result<(), String>;
    /// Puts `text` at `path`, unless the file there holds it already, and counts it ([`write_output`]).
    fn put(&self, path: &str, text: &str) -> Result<(), String>;
    /// Puts one of the emission's files, which nothing counts ([`glyph_chain::write_output`]).
    fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String>;
    /// Is told once both fonts at their paths are this run's.
    fn fonts_placed(&self) {}
}

struct InPlace;

impl Host for InPlace {
    fn go_on(&self) -> Result<(), String> {
        Ok(())
    }

    fn ready(&self, _config: &str) -> Result<(), String> {
        Ok(())
    }

    fn put(&self, path: &str, text: &str) -> Result<(), String> {
        write_output(path, text).map(drop)
    }

    fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String> {
        glyph_chain::write_output(path, text)
    }
}

/// Writes `text` at `path` in place unless the file there is a regular file that already holds those bytes, and counts what it did, as `output_sink.write_output(path, text, keep_if_equal=True)` does: a file left in place is `kept`, a missing file or another regular file `changed`, and anything else at the path, which is never opened to compare, `written`.
pub fn write_output(path: &str, text: &str) -> Result<FileOutcome, String> {
    let bytes = text.as_bytes();
    let outcome = match std::fs::metadata(path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => FileOutcome::Changed,
        Err(error) => return Err(format!("{path}: {error}")),
        Ok(found) if !found.is_file() => FileOutcome::Written,
        Ok(found) if found.len() != bytes.len() as u64 => FileOutcome::Changed,
        Ok(_) => match std::fs::read(path) {
            Ok(held) if held == bytes => FileOutcome::Kept,
            Ok(_) => FileOutcome::Changed,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => FileOutcome::Changed,
            Err(error) => return Err(format!("{path}: {error}")),
        },
    };
    if outcome != FileOutcome::Kept {
        std::fs::write(path, bytes).map_err(|error| format!("{path}: {error}"))?;
    }
    kern_inventory::count(outcome, bytes.len());
    Ok(outcome)
}

/// What the kern inventory reads of the chain: the settled cells' records, each letter's ss10 copy, each configuration's tables and join table, and the kern stage's facing pairs.
struct Minting {
    cells: Records,
    ss10_copies: Vec<(String, String)>,
    tables: Vec<Table>,
    joins: Vec<JoinTable>,
    /// The facing pairs the kern stage resolved, in its order, each the names of its leading and its following side, which the keep check holds a kept document to.
    facing: Vec<(String, String)>,
}

/// What the phases after the chain read of it, the rest of what the chain made dropped: the plan's text as the emission serialized it, the sidecar's and `kern-classes.json`'s texts, `pipeline_summary.json`'s object, the one table that ships, if one does, the variation sequences in the chain's order, the spec's runes, the intent's sources, and, for a request with an `inventory` and no other, what the kern inventory reads.
struct Carried {
    plan: String,
    facts: String,
    classes: String,
    summary: Json,
    ships: Option<&'static str>,
    variation_sequences: Vec<(i64, Vec<(i64, String)>)>,
    runes: Vec<String>,
    intent: read_back::Sources,
    inventory: Option<Minting>,
}

/// The glyph records a compile request lists, as the glyph chain's docs give them: the groups but `realized`, in order, a later group's glyph replacing an earlier one's under the same cell in that cell's place. The intent takes them from the minted records here, apart from the compile's own request.
fn font_glyphs(minted: &Minted) -> Vec<read_back::Glyph<'_>> {
    let mut glyphs: Vec<read_back::Glyph<'_>> = Vec::new();
    let mut at: HashMap<&Cell, usize> = HashMap::default();
    for (cell, record) in minted
        .cells
        .iter()
        .chain(&minted.bare)
        .chain(&minted.copies)
        .chain(&minted.cosmetic)
        .chain(&minted.variation)
        .chain(&minted.dots)
    {
        let glyph = read_back::Glyph {
            name: &record.name,
            bitmap: &record.bitmap,
            y_offset: record.y_offset,
            advance_width: record.advance_width,
        };
        match at.get(cell) {
            Some(&position) => glyphs[position] = glyph,
            None => {
                at.insert(cell, glyphs.len());
                glyphs.push(glyph);
            }
        }
    }
    glyphs
}

/// `pipeline_summary.json`'s object: the chain's summary fields with the emission's two counts and the two fonts' paths, as the module docstring says.
fn pipeline_summary(
    chain: Json,
    gsub_rule_count: usize,
    kern_rules: usize,
    font: &str,
    bold: &str,
) -> Json {
    let Json::Object(fields) = chain else {
        unreachable!("the chain's summary is an object");
    };
    let mut summary = Vec::with_capacity(fields.len() + 4);
    for (key, value) in fields {
        let after = match key.as_str() {
            "total_glyphs" => Some(("gsub_rule_count", gsub_rule_count)),
            "kern_facing_pairs" => Some(("kern_rules", kern_rules)),
            _ => None,
        };
        summary.push((key, value));
        if let Some((key, count)) = after {
            summary.push((key.to_owned(), Json::count(count)));
        }
    }
    summary.push(("font".to_owned(), Json::str(font)));
    summary.push(("bold_font".to_owned(), Json::str(bold)));
    Json::Object(summary)
}

/// What every phase reads of a run: the indexed spec and the name of its dump, the request and the name it was read from, each named in an error, and the settlement modes the inventory's walks run in.
struct Asked<'a> {
    index: &'a SpecIndex,
    spec: &'a str,
    request_name: &'a str,
    request: &'a Request,
    modes: Modes,
    host: &'a dyn Host,
}

impl Asked<'_> {
    /// Puts one of the run's own files.
    fn put(&self, path: &str, text: &str) -> Result<(), String> {
        self.host.put(path, text)?;
        wrote(path);
        Ok(())
    }
}

/// The `glyph_chain` phase, as the module docstring says, begun at `started`: what the later phases read of the chain, or the refusal that ends the run. `ship` is handed the shipped order when the request names where it goes.
fn chain_phase(
    asked: &Asked<'_>,
    lines: &mut Lines<'_>,
    done: &mut Vec<Phase>,
    ship: &mut dyn FnMut(Shipped) -> Result<(), String>,
    started: Instant,
) -> Result<Result<Carried, Refusal>, String> {
    let Asked {
        index,
        request_name,
        request,
        host,
        ..
    } = *asked;
    let refused = |class: &'static str, message: String| Ok(Err(Refusal::new(class, message)));
    let mut timings = glyph_chain::Timings::default();
    // What kept the host from readying a configuration's tables, which is no refusal of the chain's.
    let unready = std::cell::Cell::new(None);
    let ready = |config: &str| {
        host.ready(config)
            .inspect_err(|error| unready.set(Some(error.clone())))
    };
    let chained = match glyph_chain::stages(
        index,
        request_name,
        &request.chain,
        &glyph_chain::Keeping {
            tables: request.inventory.is_some(),
            ready: Some(&ready),
        },
        &mut timings,
        started,
    ) {
        Ok(chained) => chained,
        Err(message) => {
            return match unready.take() {
                Some(error) => Err(error),
                None => refused("GlyphChainError", message),
            };
        }
    };
    let ran = match chained {
        Chained::KernIssues(issues) => {
            lines.chain(&timings.text())?;
            return Ok(Err(Refusal::kern(issues)));
        }
        Chained::KernInternal(message) => {
            lines.chain(&timings.text())?;
            return refused("KernInternalError", message);
        }
        Chained::Ran(ran) => *ran,
    };
    let glyph_chain::Ran {
        minted,
        resolved,
        facts,
        summary,
        emission,
        compiled,
        compiled_files,
        tables,
        ..
    } = ran;
    let mut emitted = match emission.expect("a parsed request asks for the emission") {
        Emission::Emitted(emitted) => Ok(*emitted),
        Emission::Refused(class, message) => Err((class, message)),
    };
    host.go_on()?;
    // The chain's own files, written as `glyph-chain`'s entry writes them.
    if let Ok(emitted) = &mut emitted {
        for (path, text) in std::mem::take(&mut emitted.files) {
            if let Err(message) = host.put_uncounted(&path, &text) {
                // A host that gave the run up is what stopped the write, and no refusal of the chain's.
                host.go_on()?;
                return refused("GlyphChainError", message);
            }
            wrote(&path);
        }
    }
    let files: Vec<(&str, &[u8])> = compiled_files
        .iter()
        .map(|(path, bytes)| (path.as_str(), bytes.as_slice()))
        .collect();
    if let Err(message) = compile::write_files(&files) {
        return refused("GlyphChainError", message);
    }
    for (path, _) in &files {
        wrote(path);
    }
    if !files.is_empty() {
        host.fonts_placed();
    }
    drop(files);
    drop(compiled_files);
    timings.total(started);
    lines.chain(&timings.text())?;
    let kern_rules = emitted.as_ref().map_or(0, |emitted| emitted.kern_rules);
    let (seconds, resident) = end_phase(done, "glyph_chain", started);
    let mut tokens = format!(
        "facing_pairs={} kern_rules={kern_rules}",
        resolved.facing_pairs
    );
    if let Some(resident) = resident {
        tokens.push(' ');
        tokens.push_str(&rss_token(resident));
    }
    lines.timing("glyph_chain", seconds, &tokens)?;
    asked.put(&request.outputs.kern_tsv, &resolved.tsv)?;
    let mut emitted = match emitted {
        Ok(emitted) => emitted,
        Err((class, message)) => return refused(class, message),
    };
    let mut order = None;
    let mut plan = None;
    for (field, text) in emitted.answered.drain(..) {
        match field.as_str() {
            "emitted_order" => order = Some(text),
            "plan" => plan = Some(text),
            _ => {}
        }
    }
    if request.hands {
        ship(Shipped {
            order: order.expect("a parsed request that hands the order over answers it"),
            contexts: std::mem::take(&mut emitted.contexts),
        })?;
        if let Some(path) = &request.ship {
            wrote(path);
        }
    }
    let warnings = match compiled.expect("a parsed request asks for the compile") {
        ChainCompiled::Refused(message) => return refused("FontCompileError", message),
        ChainCompiled::Skipped => {
            unreachable!("the compile runs whenever the emission does not refuse")
        }
        ChainCompiled::Written { warnings, .. } => warnings,
    };
    host.go_on()?;
    if let Some(leftover) = &request.leftover {
        match std::fs::remove_file(leftover) {
            Ok(()) => wrote(leftover),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(format!("{leftover}: {error}")),
        }
    }
    for warning in &warnings {
        lines.warn(warning)?;
    }
    lines.unused_records(&summary)?;
    lines.undecided_kern(&resolved.undecided)?;
    let view = View::new(index);
    let compile = request.compile();
    let intent = read_back::Sources::new(
        font_glyphs(&minted),
        view.runes()
            .map(|(name, rune)| (name.to_owned(), rune.codepoint)),
        compile.glyph_files.clone(),
        compile.glyph_names.clone(),
        request.root.clone(),
    );
    let summary = pipeline_summary(
        summary,
        emitted.gsub_rule_count,
        emitted.kern_rules,
        &compile.regular,
        compile
            .bold
            .as_deref()
            .expect("a parsed request names Bold"),
    );
    let Minted {
        cells,
        ss10_copies,
        sequences,
        ..
    } = minted;
    // The chain kept its tables exactly when the request has an inventory; with none, the cells and the ss10 copies are dropped here with the rest, before read-back.
    let inventory = tables.map(|(tables, joins)| Minting {
        cells,
        ss10_copies,
        tables,
        joins,
        facing: resolved
            .sides
            .pairs
            .iter()
            .map(|(leading, following, _)| {
                let name = |side: &usize| resolved.sides.names[*side].clone();
                (name(leading), name(following))
            })
            .collect(),
    });
    Ok(Ok(Carried {
        plan: plan.expect("a parsed request answers the plan"),
        facts,
        classes: resolved.classes,
        summary,
        ships: emitted.ships,
        variation_sequences: sequences,
        runes: view.runes().map(|(name, _)| name.to_owned()).collect(),
        intent,
        inventory,
    }))
}

/// The phases after the chain's, as the module docstring says, over what the chain left them: what the run made, or the refusal that ends the run.
fn later_phases(
    asked: &Asked<'_>,
    carried: Carried,
    lines: &mut Lines<'_>,
    done: &mut Vec<Phase>,
) -> Result<Result<Made, Refusal>, String> {
    let Asked {
        index,
        spec,
        request_name,
        request,
        modes,
        host,
    } = *asked;
    let refused = |class: &'static str, message: String| Ok(Err(Refusal::new(class, message)));
    let Carried {
        plan,
        facts,
        classes,
        summary,
        ships,
        variation_sequences,
        runes,
        intent,
        inventory: minting,
    } = carried;
    let outputs = &request.outputs;
    let compile = request.compile();

    host.go_on()?;
    lines.phase("font_intent")?;
    let start = Instant::now();
    let computed = match intent.computed() {
        Ok(computed) => computed,
        Err(message) => return refused("FontSourceError", message),
    };
    drop(intent);
    let (seconds, _) = end_phase(done, "font_intent", start);
    lines.timing("font_intent", seconds, "")?;

    host.go_on()?;
    lines.phase("readback")?;
    let start = Instant::now();
    let read = read_back::read_back(
        &read_back::Subject {
            font: &compile.regular,
            bold: compile.bold.as_deref(),
            plan: &plan,
            variation_sequences: &variation_sequences,
            facts: &facts,
            runes: &runes,
        },
        &computed,
    );
    drop(plan);
    drop(computed);
    let outcome = match read {
        Ok(outcome) => outcome,
        Err(message) => {
            asked.put(
                &outputs.readback_summary,
                &read_back::failure_summary(&compile.regular, &message),
            )?;
            return refused("ReadbackRunError", message);
        }
    };
    asked.put(&outputs.readback_summary, &outcome.summary)?;
    let (seconds, resident) = end_phase(done, "readback", start);
    let mut tokens = read_back::tokens(&outcome, request.commit.as_deref());
    if let Some(resident) = resident {
        tokens = format!("{tokens} {}", rss_token(resident))
            .trim()
            .to_owned();
    }
    lines.timing("readback", seconds, &tokens)?;
    if !outcome.pass {
        return refused(
            "ReadbackError",
            read_back::divergence_message(&outcome, &outputs.readback_summary),
        );
    }
    asked.put(&outputs.kern_classes, &classes)?;
    if let Some(message) = outcome.coverage {
        return refused("GlyphFactsError", message);
    }
    asked.put(&outputs.glyph_facts, &facts)?;

    if let Some(section) = &request.inventory {
        let Minting {
            cells,
            ss10_copies,
            tables,
            joins,
            facing,
        } = minting.expect("the chain keeps what the inventory reads when the request has one");
        host.go_on()?;
        lines.phase("kern_inventory")?;
        let start = Instant::now();
        let sources = match Sources::read(section, &request.chain.inputs) {
            Ok(sources) => sources,
            Err(message) => return refused("KernInventoryRefusal", message),
        };
        let built = if sources.kept(&section.target, &facing) {
            None
        } else {
            let view = View::new(index);
            let inventory = match sources.section(view, &request.chain.kern, &section.glyph_names) {
                Ok(Ok(inventory)) => inventory,
                Ok(Err(message)) => return refused("KernInventoryError", message),
                Err(message) => return refused("KernInventoryRefusal", message),
            };
            if let Err(error) = ams_kernel::guard::sweep(index) {
                return refused("KernInventoryRefusal", format!("{spec}: {error}"));
            }
            let inputs = kern_inventory::Inputs {
                view,
                payload: &request.chain.kern,
                cells: &cells,
                ss10_copies: &ss10_copies,
                paths: &request.chain.tables,
                tables: &tables,
                joins: &joins,
                inventory,
            };
            host.go_on()?;
            let settlement = Settlement::Walks(EngineModes {
                simulated_prospect: modes.simulated_prospect,
                follower_prefer_slots: modes.follower_prefer_slots,
                ..EngineModes::default()
            });
            match kern_inventory::write(
                index,
                spec,
                request_name,
                inputs,
                settlement,
                (&section.target, kern_inventory::put_fresh),
                &mut kern_inventory::Timings::default(),
            ) {
                Ok(Written::Built(counts, _)) => {
                    wrote(&section.target);
                    Some(counts)
                }
                Ok(Written::Issues(_, issues)) => return Ok(Err(Refusal::kern(issues))),
                Ok(Written::Internal(message)) => return refused("KernInternalError", message),
                Ok(Written::Refused(message)) => return refused("KernInventoryError", message),
                Err(message) => return refused("KernInventoryRefusal", message),
            }
        };
        let (seconds, resident) = end_phase(done, "kern_inventory", start);
        let tokens = match built {
            None => "kept=true".to_owned(),
            // The sources' counts come after one space whether or not there is one, then the peak after another.
            Some(counts) => {
                let sources: Vec<String> = counts
                    .sources
                    .iter()
                    .map(|(source, count)| format!("{source}={count}"))
                    .collect();
                let peak = resident.map_or(String::new(), |bytes| format!(" {}", rss_token(bytes)));
                format!(
                    "facing_pairs={} texts={} settled={} {}{peak}",
                    counts.pairs,
                    counts.texts,
                    counts.settled,
                    sources.join(" ")
                )
            }
        };
        lines.timing("kern_inventory", seconds, &tokens)?;
    }

    asked.put(
        &outputs.pipeline_summary,
        &format!("{}\n", indented(&summary, 2)),
    )?;
    Ok(Ok(Made { summary, ships }))
}

/// What a run is over: its spec dump, named `spec`, and its request, read from `request_name`.
pub struct Subject<'a> {
    pub spec: &'a str,
    /// The dump's text, or `None` for one that is read at `spec`.
    pub dump: Option<&'a str>,
    pub request_name: &'a str,
    pub request: &'a Request,
    pub modes: Modes,
}

/// Runs every phase over `subject`, as the module docstring's **The run** says, for a caller that has held every path it touches to be a file of its own ([`distinct_files`]): the lines go to `lines`, each phase that ends to `done`, and the shipped order to `ship`, which is called once, with the order, when the request hands it over and the emission did not refuse. An error is one the module docstring's **Errors** lists or `host`'s; a refusal is what the run came to.
pub fn phases_in(
    subject: &Subject<'_>,
    host: &dyn Host,
    lines: &mut Lines<'_>,
    done: &mut Vec<Phase>,
    ship: &mut dyn FnMut(Shipped) -> Result<(), String>,
) -> Result<Result<Made, Refusal>, String> {
    let Subject {
        spec,
        dump,
        request_name,
        request,
        modes,
    } = *subject;
    lines.phase("glyph_chain")?;
    let started = Instant::now();
    let read = match dump {
        Some(dump) => glyph_chain::index_spec(spec, dump),
        None => glyph_chain::read_spec(spec),
    };
    let index = match read {
        Ok(index) => index,
        Err(message) => return Ok(Err(Refusal::new("GlyphChainError", message))),
    };
    let asked = Asked {
        index: &index,
        spec,
        request_name,
        request,
        modes,
        host,
    };
    match chain_phase(&asked, lines, done, ship, started)? {
        Ok(carried) => later_phases(&asked, carried, lines, done),
        Err(refusal) => Ok(Err(refusal)),
    }
}

/// The answer line for what a run came to, as the module docstring says.
pub fn answer(ended: &Ended) -> String {
    let bytes = |value: Option<u64>| value.map_or("null".to_owned(), |bytes| bytes.to_string());
    let mut line = String::from("{\"format\":");
    push_string(&mut line, ANSWER_FORMAT);
    line.push_str(",\"phases\":[");
    for (position, phase) in ended.phases.iter().enumerate() {
        if position > 0 {
            line.push(',');
        }
        line.push_str("{\"name\":");
        push_string(&mut line, phase.name);
        line.push_str(&format!(
            ",\"seconds\":{},\"resident\":{},\"footprint\":{}}}",
            phase.seconds,
            bytes(phase.resident),
            bytes(phase.footprint)
        ));
    }
    line.push(']');
    match &ended.result {
        Ok(made) => {
            line.push_str(",\"summary\":");
            push_compact(&mut line, &made.summary);
            if let Some(ships) = made.ships {
                line.push_str(",\"ships\":");
                push_string(&mut line, ships);
            }
        }
        Err(refusal) => {
            let mut fields = vec![
                ("class".to_owned(), Json::str(refusal.class)),
                ("message".to_owned(), Json::str(&refusal.message)),
            ];
            if let Some(issues) = &refusal.issues {
                fields.push((
                    "issues".to_owned(),
                    Json::List(
                        issues
                            .iter()
                            .map(|(code, message)| Json::strs([code.as_str(), message.as_str()]))
                            .collect(),
                    ),
                ));
            }
            line.push_str(",\"refused\":");
            push_compact(&mut line, &Json::Object(fields));
        }
    }
    line.push_str("}\n");
    line
}

/// Runs the subcommand as the module docstring says, writing the lines as they happen and then the answer.
pub fn run(plan: &Plan<'_>) -> Result<(), String> {
    let text = std::fs::read_to_string(plan.request)
        .map_err(|error| format!("{}: {error}", plan.request))?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    drop(text);
    distinct_files(plan.spec, plan.request, &request)?;
    // A regular file an earlier run left at `ship` goes before any phase, so a run that hands no order over leaves none there.
    if let Some(path) = &request.ship {
        remove_stale_order(path)?;
    }
    let mut stderr = std::io::stderr();
    let mut lines = Lines::new(&mut stderr, plan.timings);
    let mut ship = |shipped: Shipped| match &request.ship {
        Some(path) => shipped.write(path),
        None => Ok(()),
    };
    let subject = Subject {
        spec: plan.spec,
        dump: None,
        request_name: plan.request,
        request: &request,
        modes: plan.modes,
    };
    let mut done: Vec<Phase> = Vec::new();
    let result = phases_in(&subject, &InPlace, &mut lines, &mut done, &mut ship)?;
    let line = answer(&Ended {
        phases: done,
        result,
    });
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(line.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))
}

#[cfg(test)]
mod tests {
    use sha2::Digest as _;

    use super::*;

    const FIXTURE: &str = "tests/fixtures/kern-inventory/mini-kernable";
    /// The stamp the fixture's head lines carry.
    const STAMP: &str = "kern-inventory-cli";
    const CHAIN_FILES: [&str; 5] = [
        "behavior_classes.json",
        "Senior-Regular.otf",
        "Senior-Bold.otf",
        "Senior.fea",
        "kern.tsv",
    ];

    /// The heads [`Committing::ready`] puts in place, by configuration: where each stands until then and where it goes.
    struct Committing(std::collections::HashMap<String, (PathBuf, PathBuf)>);

    /// The line names every unused record of a build that has a few, counts those past [`UNUSED_RECORDS_NAMED`], and is not written for a build that has none, with or without `--timings`.
    #[test]
    fn a_build_names_the_records_no_window_uses() {
        let written = |records: &[&str]| {
            let summary = Json::Object(vec![
                ("total_glyphs".to_owned(), Json::Int(3)),
                (
                    "unused_records".to_owned(),
                    Json::strs(records.iter().copied()),
                ),
            ]);
            let mut out = Vec::new();
            Lines::new(&mut out, false)
                .unused_records(&summary)
                .expect("a vector takes every write");
            String::from_utf8(out).expect("the line is text")
        };
        assert_eq!(written(&[]), "");
        assert_eq!(
            written(&["qsWay.yaml:policy.refuse[0]", "qsPea.half.entries.y6.scope"]),
            "[warn] no window uses these (unused_records in pipeline_summary.json): qsWay.yaml:policy.refuse[0], qsPea.half.entries.y6.scope\n"
        );
        let many = written(&["r"; UNUSED_RECORDS_NAMED + 3]);
        assert!(
            many.ends_with(": r, r, r, r, r, r, r, r, and 3 more\n"),
            "{many}"
        );
        assert_eq!(many.lines().count(), 1);
    }

    impl Host for Committing {
        fn go_on(&self) -> Result<(), String> {
            InPlace.go_on()
        }

        fn ready(&self, config: &str) -> Result<(), String> {
            let (aside, head) = &self.0[config];
            std::fs::rename(aside, head).map_err(|error| error.to_string())
        }

        fn put(&self, path: &str, text: &str) -> Result<(), String> {
            InPlace.put(path, text)
        }

        fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String> {
            InPlace.put_uncounted(path, text)
        }
    }

    /// Writes in place, and notes among the run's writes each time it is asked whether to go on.
    struct Asking;

    impl Host for Asking {
        fn go_on(&self) -> Result<(), String> {
            wrote("go on?");
            InPlace.go_on()
        }

        fn ready(&self, config: &str) -> Result<(), String> {
            InPlace.ready(config)
        }

        fn put(&self, path: &str, text: &str) -> Result<(), String> {
            InPlace.put(path, text)
        }

        fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String> {
            InPlace.put_uncounted(path, text)
        }
    }

    /// The host is asked whether to go on before the chain's files, the removal of the leftover, each later phase, and the inventory's making once its sources are read, so a run that is given up ends at the next of them.
    #[test]
    fn a_run_asks_whether_to_go_on_before_each_step() {
        let (_, result, _, _) = ran_over("asks", true, &Asking, &|_| {});
        result.expect("a passing run");
        let steps: Vec<String> = SEQUENCE.with(|sequence| {
            let sequence = sequence.borrow();
            let names = sequence.iter().map(|path| path.rsplit('/').next());
            names
                .map(|name| name.unwrap_or_default().to_owned())
                .collect()
        });
        assert_eq!(
            steps,
            [
                "go on?",
                "behavior_classes.json",
                "Senior-Regular.otf",
                "Senior-Bold.otf",
                "Senior.fea",
                "kern.tsv",
                "shipped-order",
                "go on?",
                "Senior-Regular.layout-base.json",
                "go on?", // the font's intent
                "go on?", // read-back
                "readback_summary.json",
                "kern-classes.json",
                "Senior.glyph-facts.json",
                "go on?", // the inventory's sources
                "go on?",
                "kern-inventory.json",
                "pipeline_summary.json",
            ]
        );
    }

    /// Gives the run up at one question: a configuration's tables, or a file of the emission's.
    struct GivesUp {
        at: &'static str,
        given_up: std::cell::Cell<bool>,
    }

    impl GivesUp {
        fn asked(&self, what: &str) -> Result<(), String> {
            if what == self.at {
                self.given_up.set(true);
            }
            self.go_on()
        }
    }

    impl Host for GivesUp {
        fn go_on(&self) -> Result<(), String> {
            if self.given_up.get() {
                return Err("given up".to_owned());
            }
            Ok(())
        }

        fn ready(&self, config: &str) -> Result<(), String> {
            self.asked(config)
        }

        fn put(&self, path: &str, text: &str) -> Result<(), String> {
            InPlace.put(path, text)
        }

        fn put_uncounted(&self, path: &str, text: &str) -> Result<(), String> {
            self.asked(path.rsplit('/').next().unwrap_or_default())?;
            InPlace.put_uncounted(path, text)
        }
    }

    /// A run its host gives up, at a wait for tables or at a write, is a run that failed with the host's message, and no refusal of what it was given, and no font is in place.
    #[test]
    fn a_run_given_up_is_no_refusal() {
        for at in ["ss03", "behavior_classes.json"] {
            let host = GivesUp {
                at,
                given_up: std::cell::Cell::new(false),
            };
            let (directory, request) = staged("gives-up", false);
            let ended = chained_over(&directory, &request, &host).map(|chained| chained.is_ok());
            assert_eq!(ended, Err("given up".to_owned()), "{at}");
            assert!(!directory.join("out/Senior-Regular.otf").exists(), "{at}");
        }
    }

    /// Each configuration's tables are read only once the host says they are ready: here no head is there before.
    #[test]
    fn a_configuration_s_tables_are_read_once_they_are_ready() {
        let (directory, request) = staged("ready", false);
        let heads = ["default", "ss03"].map(|config| {
            let head = directory.join(format!("in/windows-{config}.tsv.gz.head"));
            let aside = directory.join(format!("in/aside-{config}"));
            std::fs::rename(&head, &aside).expect("there");
            (config.to_owned(), (aside, head))
        });
        let host = Committing(heads.into_iter().collect());
        let ran = chained_over(&directory, &request, &host);
        assert!(ran.expect("the tables read").is_ok());
    }

    /// The chain's phase alone, over what [`staged`] left in `directory` and `host`.
    fn chained_over(
        directory: &Path,
        request: &Request,
        host: &dyn Host,
    ) -> Result<Result<Carried, Refusal>, String> {
        let spec = text(&directory.join("in/spec.json"));
        let index = glyph_chain::read_spec(&spec).expect("the spec reads");
        let asked = Asked {
            index: &index,
            spec: &spec,
            request_name: "the request",
            request,
            modes: Modes::default(),
            host,
        };
        chain_phase(
            &asked,
            &mut Lines::new(&mut Vec::<u8>::new(), true),
            &mut Vec::new(),
            &mut |_| Ok(()),
            Instant::now(),
        )
    }

    fn fixture(name: &str) -> String {
        let path = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join(FIXTURE)
            .join(name);
        std::fs::read_to_string(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
    }

    fn text(path: &Path) -> String {
        path.to_str().expect("Unicode").to_owned()
    }

    /// Where the unit test `name` stages its run.
    fn scratch(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit")
            .join(name)
    }

    /// A scratch directory holding the `mini-kernable` fixture's spec, its tables as a build leaves them and a glyph store of two letters under `in/`, and the request of a run that writes under `out/`, ships its order, removes a leftover and, with `inventory`, builds the fixture's inventory.
    fn staged(name: &str, inventory: bool) -> (PathBuf, Request) {
        let directory = scratch(name);
        let _ = std::fs::remove_dir_all(&directory);
        let (input, out) = (directory.join("in"), directory.join("out"));
        std::fs::create_dir_all(&input).expect("makeable");
        std::fs::create_dir_all(&out).expect("makeable");
        std::fs::write(input.join("spec.json"), fixture("spec.json")).expect("writable");
        let mut tables = Vec::new();
        for config in ["default", "ss03"] {
            let packed = crate::gzip::pack(fixture(&format!("head-{config}.txt")).as_bytes());
            let head_file = format!("windows-{config}.head.json.gz");
            std::fs::write(input.join(&head_file), &packed).expect("writable");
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
                "stamps": {"inputs": STAMP, "table_digest": "unread", "head_file": {"name": head_file, "size": packed.len(), "sha256": digest}},
                "base": {"name": format!("{output}.1.base"), "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
                "segments": [],
                "merge": "key",
            });
            std::fs::write(input.join(format!("{output}.head")), head.to_string())
                .expect("writable");
            std::fs::write(
                input.join(format!("joins-{config}.tsv")),
                fixture(&format!("joins-{config}.tsv")),
            )
            .expect("writable");
            tables.push(serde_json::json!({
                "config": config,
                "head": text(&input.join(format!("{output}.head"))),
                "head_file": text(&input.join(&head_file)),
                "joins": text(&input.join(format!("joins-{config}.tsv"))),
            }));
        }
        std::fs::write(
            input.join("metadata.yaml"),
            "metadata:\n  font_name: F\n  version: 2.000\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n  strikeout_thickness: 50\n  underline_position: -100\n  underline_thickness: 50\n",
        )
        .expect("writable");
        std::fs::write(
            input.join("letters.yaml"),
            "glyphs:\n  A.prop:\n    bitmap: [\" # \", \"# #\", \"###\", \"# #\"]\n  a.prop:\n    bitmap: [\"## \", \"###\"]\n",
        )
        .expect("writable");
        // The letters' code points, as `postscript_glyph_names.yaml` names them, so the compile maps each rune where its rune file does.
        let spec: Value = serde_json::from_str(&fixture("spec.json")).expect("JSON");
        let mut names = String::new();
        for (name, rune) in spec["runes"].as_object().expect("the dump's runes") {
            if let Some(codepoint) = rune["codepoint"].as_u64() {
                names.push_str(&format!("{name}: {codepoint}\n"));
            }
        }
        std::fs::write(input.join("names.yaml"), names).expect("writable");
        let at = |name: &str| text(&out.join(name));
        let mut chain = serde_json::json!({
            "format": glyph_chain::REQUEST_FORMAT,
            "inputs": STAMP,
            "tables": tables,
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "emit": {
                "midword": null,
                "outputs": {"substitution": null, "cursive": null, "kern": null, "behavior_classes": at("behavior_classes.json"), "emitted_order": null, "plan": null},
                "answered": ["emitted_order", "plan"],
                "contexts": true,
            },
            "compile": {
                "glyph_files": [text(&input.join("letters.yaml")), text(&input.join("metadata.yaml"))],
                "glyph_names": text(&input.join("names.yaml")),
                "outputs": {"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")},
                "fea": at("Senior.fea"),
            },
        });
        let extras: Value = serde_json::from_str(&fixture("extras.json")).expect("JSON");
        for (key, value) in extras.as_object().expect("an object") {
            chain[key] = value.clone();
        }
        let request = serde_json::json!({
            "format": REQUEST_FORMAT,
            "chain": chain,
            "outputs": {
                "kern_tsv": at("kern.tsv"),
                "readback_summary": at("readback_summary.json"),
                "kern_classes": at("kern-classes.json"),
                "glyph_facts": at("Senior.glyph-facts.json"),
                "pipeline_summary": at("pipeline_summary.json"),
            },
            "leftover": at("Senior-Regular.layout-base.json"),
            "ship": at("shipped-order"),
            "commit": null,
            "root": text(&input),
            "inventory": if inventory {
                serde_json::json!({
                    "pages": [{
                        "name": "site/the-manual.html",
                        "path": text(&Path::new(env!("CARGO_MANIFEST_DIR")).join(FIXTURE).join("site/the-manual.html")),
                    }],
                    "glyph_names": text(&Path::new(env!("CARGO_MANIFEST_DIR")).join(FIXTURE).join("glyph-names.yaml")),
                    "target": at("kern-inventory.json"),
                })
            } else {
                Value::Null
            },
        });
        let request = parse_request(&request.to_string()).expect("the request reads");
        (directory, request)
    }

    /// Runs the chain's phase over a staged request, changes what it leaves the later phases through `doctor`, and runs those: what the run came to, the names of the files under `out/`, and the lines it wrote.
    fn doctored(
        name: &str,
        doctor: &dyn Fn(&mut Carried),
    ) -> (PathBuf, Result<Made, Refusal>, Vec<String>, String) {
        ran(name, false, doctor)
    }

    /// `doctored` over a request with an inventory or without one. The shipped order is handed to a closure that writes nothing, so no file stands at the request's `ship` path.
    fn ran(
        name: &str,
        inventory: bool,
        doctor: &dyn Fn(&mut Carried),
    ) -> (PathBuf, Result<Made, Refusal>, Vec<String>, String) {
        ran_over(name, inventory, &InPlace, doctor)
    }

    /// [`ran`], over `host`.
    fn ran_over(
        name: &str,
        inventory: bool,
        host: &dyn Host,
        doctor: &dyn Fn(&mut Carried),
    ) -> (PathBuf, Result<Made, Refusal>, Vec<String>, String) {
        let (directory, request) = staged(name, inventory);
        std::fs::write(
            directory.join("out/Senior-Regular.layout-base.json"),
            "{}\n",
        )
        .expect("writable");
        SEQUENCE.with(|sequence| sequence.borrow_mut().clear());
        let spec = text(&directory.join("in/spec.json"));
        let index = glyph_chain::read_spec(&spec).expect("the spec reads");
        let mut written: Vec<u8> = Vec::new();
        let mut lines = Lines::new(&mut written, true);
        let mut done = Vec::new();
        let mut shipped = Vec::new();
        let mut ship = |order: Shipped| {
            shipped.push(order);
            Ok(())
        };
        let asked = Asked {
            index: &index,
            spec: &spec,
            request_name: "the request",
            request: &request,
            modes: Modes::default(),
            host,
        };
        let mut carried = chain_phase(&asked, &mut lines, &mut done, &mut ship, Instant::now())
            .expect("the chain runs")
            .expect("the chain refuses nothing");
        assert_eq!(shipped.len(), 1);
        assert_eq!(shipped[0].contexts.len(), 2);
        assert_eq!(carried.inventory.is_some(), inventory);
        doctor(&mut carried);
        let result =
            later_phases(&asked, carried, &mut lines, &mut done).expect("the later phases run");
        let mut files: Vec<String> = std::fs::read_dir(directory.join("out"))
            .expect("listable")
            .map(|entry| {
                entry
                    .expect("an entry")
                    .file_name()
                    .into_string()
                    .expect("Unicode")
            })
            .collect();
        files.sort();
        (
            directory,
            result,
            files,
            String::from_utf8(written).expect("UTF-8"),
        )
    }

    fn sorted(names: &[&str]) -> Vec<String> {
        let mut names: Vec<String> = names.iter().map(|name| (*name).to_owned()).collect();
        names.sort();
        names
    }

    /// The phases as they stand pass over the fixture, so each doctored run below fails for what it doctors alone; and a run with no inventory carries nothing the inventory reads into read-back (`ran` holds that of every run).
    #[test]
    fn the_phases_pass_over_what_the_chain_leaves_them() {
        let (_, result, files, lines) = doctored("undoctored", &|_| {});
        assert!(result.is_ok());
        let mut expected = CHAIN_FILES.to_vec();
        expected.extend([
            "readback_summary.json",
            "kern-classes.json",
            "Senior.glyph-facts.json",
            "pipeline_summary.json",
        ]);
        assert_eq!(files, sorted(&expected));
        let labels: Vec<&str> = lines
            .lines()
            .filter(|line| line.starts_with("[phase] "))
            .collect();
        assert_eq!(labels, ["[phase] font_intent", "[phase] readback"]);
    }

    /// The order a run writes its files in: the emission's file, the fonts and the feature file; `kern.tsv`; the shipped order's hand-off and the leftover's removal; then read-back's files, the inventory and the summary.
    const WRITE_ORDER: [&str; 12] = [
        "behavior_classes.json",
        "Senior-Regular.otf",
        "Senior-Bold.otf",
        "Senior.fea",
        "kern.tsv",
        "shipped-order",
        "Senior-Regular.layout-base.json",
        "readback_summary.json",
        "kern-classes.json",
        "Senior.glyph-facts.json",
        "kern-inventory.json",
        "pipeline_summary.json",
    ];

    /// A run writes its files in `WRITE_ORDER`, held by the sequence the writers record as they write, which no two writes can share a place in, where a modification time can tie.
    #[test]
    fn a_run_writes_its_files_in_the_build_s_order() {
        let (directory, result, files, lines) = ran("ordered", true, &|_| {});
        assert!(result.is_ok());
        let out = text(&directory.join("out"));
        let sequence: Vec<String> = SEQUENCE.with(|sequence| {
            sequence
                .borrow()
                .iter()
                .map(|path| {
                    path.strip_prefix(&format!("{out}/"))
                        .expect("a path under out/")
                        .to_owned()
                })
                .collect()
        });
        assert_eq!(sequence, WRITE_ORDER);
        let mut expected = WRITE_ORDER.to_vec();
        expected
            .retain(|name| !["shipped-order", "Senior-Regular.layout-base.json"].contains(name));
        assert_eq!(files, sorted(&expected));
        assert!(lines.contains("\n[phase] kern_inventory\n"), "{lines}");
    }

    /// A plan the compiled font does not hold, here one that plans one ss10 copy fewer than the font carries, ends the run once the report is written, as `readback.ReadbackError` with the message that counts the divergences and names the summary, after the `[t] readback` line: `kern-classes.json`, the sidecar and the summary are not written.
    #[test]
    fn a_report_that_does_not_pass_ends_the_run_after_its_summary() {
        let (directory, result, files, lines) = doctored("doctored-plan", &|carried| {
            let mut plan: Value = serde_json::from_str(&carried.plan).expect("JSON");
            let copies = plan["gsub"]["ss10_input"]
                .as_object_mut()
                .expect("a mapping");
            let first = copies.keys().next().expect("a copy").clone();
            copies.remove(&first);
            carried.plan = format!("{plan}\n");
        });
        let refusal = result.expect_err("the report does not pass");
        assert_eq!(refusal.class, "ReadbackError");
        let summary = directory.join("out/readback_summary.json");
        let report: Value =
            serde_json::from_str(&std::fs::read_to_string(&summary).expect("written"))
                .expect("JSON");
        assert_eq!(report["pass"], false);
        let count = report["divergence_count"].as_u64().expect("a count");
        assert!(count > 0);
        assert_eq!(
            refusal.message,
            format!(
                "{count} read-back divergence(s) between the compiled font and the plan; see {}",
                text(&summary)
            )
        );
        let mut expected = CHAIN_FILES.to_vec();
        expected.push("readback_summary.json");
        assert_eq!(files, sorted(&expected));
        assert!(
            lines.lines().last().is_some_and(
                |line| line.starts_with("[t] readback ") && line.contains(" settle_format2=")
            ),
            "{lines}"
        );
    }

    /// A report lists the first divergences and a line counting the rest, and the refusal's message counts every one: here Bold is Regular's file, whose every glyph is a divergence.
    #[test]
    fn a_red_read_back_counts_the_divergences_its_report_leaves_out() {
        let name = "doctored-bold";
        let out = scratch(name).join("out");
        let (directory, result, _, _) = doctored(name, &|_| {
            std::fs::copy(out.join("Senior-Regular.otf"), out.join("Senior-Bold.otf"))
                .expect("copyable");
        });
        assert_eq!(directory.join("out"), out);
        let summary = directory.join("out/readback_summary.json");
        let report: Value =
            serde_json::from_str(&std::fs::read_to_string(&summary).expect("written"))
                .expect("JSON");
        let listed = report["divergences"].as_array().expect("a list");
        let count = report["divergence_count"].as_u64().expect("a count");
        let left_out = count - (listed.len() as u64 - 1);
        assert_eq!(
            listed.last().and_then(Value::as_str),
            Some(format!("\u{2026} and {left_out} more").as_str())
        );
        let refusal = result.expect_err("the report does not pass");
        assert!(
            refusal
                .message
                .starts_with(&format!("{count} read-back divergence(s) between ")),
            "{}",
            refusal.message
        );
    }

    /// A sidecar that lacks a rune glyph of the font ends the run as `glyph_facts.GlyphFactsError` with the coverage check's message once `kern-classes.json` is written, since the report itself passes; the sidecar is not published.
    #[test]
    fn a_sidecar_that_does_not_cover_the_font_ends_the_run_after_the_classes() {
        let (_, result, files, _) = doctored("doctored-sidecar", &|carried| {
            let mut facts: Value = serde_json::from_str(&carried.facts).expect("JSON");
            let glyphs = facts["glyphs"].as_object_mut().expect("a mapping");
            assert!(glyphs.shift_remove("qsTea").is_some());
            carried.facts = facts.to_string();
        });
        let refusal = result.expect_err("the sidecar does not cover the font");
        assert_eq!(refusal.class, "GlyphFactsError");
        assert_eq!(
            refusal.message,
            "the glyph-facts sidecar does not cover the font: no facts for 1 rune glyph(s) of the font, ['qsTea']"
        );
        let mut expected = CHAIN_FILES.to_vec();
        expected.extend(["readback_summary.json", "kern-classes.json"]);
        assert_eq!(files, sorted(&expected));
    }

    /// A sidecar read-back refuses ends the run as `readback_exec.ReadbackRunError`, with the summary that names the refusal written in a report's place and no `[t] readback` line.
    #[test]
    fn a_refusal_of_read_back_leaves_the_summary_that_names_it() {
        let (directory, result, files, lines) = doctored("refused-sidecar", &|carried| {
            carried.facts = "{\"glyphs\": 3}".to_owned();
        });
        let refusal = result.expect_err("read-back refuses the sidecar");
        assert_eq!(refusal.class, "ReadbackRunError");
        assert_eq!(
            refusal.message,
            "the glyph-facts sidecar's glyphs are neither a mapping nor a list of names"
        );
        let mut expected = CHAIN_FILES.to_vec();
        expected.push("readback_summary.json");
        assert_eq!(files, sorted(&expected));
        assert_eq!(
            std::fs::read_to_string(directory.join("out/readback_summary.json")).expect("written"),
            read_back::failure_summary(
                &text(&directory.join("out/Senior-Regular.otf")),
                &refusal.message
            )
        );
        assert_eq!(lines.lines().last(), Some("[phase] readback"));
    }

    /// The answer holds its format, each phase with its seconds and peaks, a peak that cannot be read null, and the summary or the refusal, a kern error's with its issues.
    #[test]
    fn the_answer_is_one_line_of_its_form() {
        let phases = vec![
            Phase {
                name: "glyph_chain",
                seconds: 1.5,
                resident: Some(300),
                footprint: None,
            },
            Phase {
                name: "font_intent",
                seconds: 0.0,
                resident: None,
                footprint: Some(7),
            },
        ];
        let summary = Json::Object(vec![("configs".to_owned(), Json::strs(["default"]))]);
        assert_eq!(
            answer(&Ended {
                phases: phases.clone(),
                result: Ok(Made {
                    summary: summary.clone(),
                    ships: None,
                }),
            }),
            "{\"format\":\"ams-after-tables/1\",\"phases\":[{\"name\":\"glyph_chain\",\"seconds\":1.5,\"resident\":300,\"footprint\":null},{\"name\":\"font_intent\",\"seconds\":0,\"resident\":null,\"footprint\":7}],\"summary\":{\"configs\":[\"default\"]}}\n"
        );
        assert_eq!(
            answer(&Ended {
                phases: Vec::new(),
                result: Ok(Made {
                    summary,
                    ships: Some("every-set"),
                }),
            }),
            "{\"format\":\"ams-after-tables/1\",\"phases\":[],\"summary\":{\"configs\":[\"default\"]},\"ships\":\"every-set\"}\n"
        );
        let issues = vec![
            ("E-KERN-UNMATCHED".to_owned(), "one".to_owned()),
            ("E-KERN-NARROWER".to_owned(), "two".to_owned()),
        ];
        assert_eq!(
            answer(&Ended {
                phases: Vec::new(),
                result: Err(Refusal::kern(issues)),
            }),
            "{\"format\":\"ams-after-tables/1\",\"phases\":[],\"refused\":{\"class\":\"KernError\",\"message\":\"E-KERN-UNMATCHED: one\\nE-KERN-NARROWER: two\",\"issues\":[[\"E-KERN-UNMATCHED\",\"one\"],[\"E-KERN-NARROWER\",\"two\"]]}}\n"
        );
        assert_eq!(
            answer(&Ended {
                phases: Vec::new(),
                result: Err(Refusal::new("EmitError", "a \"quoted\" message".to_owned())),
            }),
            "{\"format\":\"ams-after-tables/1\",\"phases\":[],\"refused\":{\"class\":\"EmitError\",\"message\":\"a \\\"quoted\\\" message\"}}\n"
        );
    }

    /// A shipped order's line counts the order's bytes and each context's, in table order.
    #[test]
    fn a_shipped_order_s_line_counts_its_bytes() {
        let shipped = Shipped {
            order: "a\tb\n·\n".to_owned(),
            contexts: vec![
                ("default".to_owned(), "x\n".to_owned()),
                ("ss03+ss05".to_owned(), String::new()),
            ],
        };
        assert_eq!(
            shipped.header(),
            "{\"format\":\"ams-shipped-order/1\",\"order\":7,\"contexts\":[[\"default\",2],[\"ss03+ss05\",0]]}\n"
        );
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit/shipped");
        std::fs::create_dir_all(&directory).expect("makeable");
        let path = text(&directory.join("order.bin"));
        shipped.write(&path).expect("writable");
        assert_eq!(
            std::fs::read_to_string(&path).expect("written"),
            format!("{}a\tb\n·\nx\n", shipped.header())
        );
    }

    /// A shipped order written to a file is staged and renamed: a file an earlier order stands in keeps its bytes under its own inode, so no reader finds a part of the new order at the path, and an order that cannot be staged leaves nothing at a path that held nothing.
    #[test]
    fn a_shipped_order_reaches_its_path_whole_or_not_at_all() {
        use std::io::Read as _;
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit/shipped-whole");
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        let shipped = Shipped {
            order: "a\n".to_owned(),
            contexts: Vec::new(),
        };
        let path = directory.join("order.bin");
        std::fs::write(&path, "earlier\n").expect("writable");
        let mut held = std::fs::File::open(&path).expect("openable");
        shipped.write(&text(&path)).expect("writable");
        let mut earlier = String::new();
        held.read_to_string(&mut earlier).expect("readable");
        assert_eq!(earlier, "earlier\n");
        assert!(
            std::fs::read_to_string(&path)
                .expect("written")
                .ends_with("\na\n")
        );
        std::fs::remove_file(&path).expect("removable");
        std::fs::create_dir(directory.join("order.bin.partial")).expect("makeable");
        shipped.write(&text(&path)).expect_err("no place to stage");
        assert!(!path.exists());
    }

    /// Two names of one directory that differ only in case are one place, whether or not a file stands at either, so a file that exists and one still to be made are told to be one on a volume that would keep both; two files of other names are not, and a hard link is the file it links.
    #[test]
    fn a_name_is_compared_in_lower_case_with_a_file_that_exists() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit/places");
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        std::fs::write(directory.join("Foo"), "held").expect("writable");
        let existing = reached(&directory.join("Foo"))
            .expect("told")
            .expect("there");
        // What a volume that tells the two names apart says of the second: no inode, and the place its spelling names.
        let absent = Reached {
            inode: None,
            places: place(&directory.join("foo"))
                .expect("told")
                .into_iter()
                .collect(),
        };
        assert!(existing.is(&absent) && absent.is(&existing));
        let other = reached(&directory.join("bar"))
            .expect("told")
            .expect("a place");
        assert!(!existing.is(&other) && !other.is(&absent));
        std::fs::hard_link(directory.join("Foo"), directory.join("linked")).expect("linkable");
        let linked = reached(&directory.join("linked"))
            .expect("told")
            .expect("there");
        assert!(linked.is(&existing) && !linked.is(&absent));
        std::os::unix::fs::symlink(directory.join("Foo"), directory.join("through"))
            .expect("linkable");
        let through = reached(&directory.join("through"))
            .expect("told")
            .expect("there");
        assert!(through.is(&absent));
        std::os::unix::fs::symlink(directory.join("gone"), directory.join("dangling"))
            .expect("linkable");
        assert!(matches!(
            reached(&directory.join("dangling")),
            Err(Untold::Dangling)
        ));
    }

    /// The summary gains the emission's counts after the fields `pipeline_summary.json` puts them after, and the fonts' paths at its end.
    #[test]
    fn the_summary_takes_the_emission_s_counts_and_the_fonts_in_the_file_s_order() {
        let chain = Json::Object(vec![
            ("configs".to_owned(), Json::List(Vec::new())),
            ("total_glyphs".to_owned(), Json::Int(9)),
            ("kern_facing_pairs".to_owned(), Json::Int(4)),
            ("notes".to_owned(), Json::List(Vec::new())),
        ]);
        let Json::Object(fields) = pipeline_summary(chain, 30, 2, "r.otf", "b.otf") else {
            panic!("an object");
        };
        let keys: Vec<&str> = fields.iter().map(|(key, _)| key.as_str()).collect();
        assert_eq!(
            keys,
            [
                "configs",
                "total_glyphs",
                "gsub_rule_count",
                "kern_facing_pairs",
                "kern_rules",
                "notes",
                "font",
                "bold_font"
            ]
        );
        assert_eq!(fields[2].1, Json::Int(30));
        assert_eq!(fields[4].1, Json::Int(2));
        assert_eq!(fields[7].1, Json::str("b.otf"));
    }

    /// A file is written when it is missing or holds other bytes and kept when it holds the same, and a path that is no regular file is written as it is.
    #[test]
    fn an_output_is_kept_when_it_holds_the_same_bytes() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit/outputs");
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        let path = text(&directory.join("file.txt"));
        assert_eq!(write_output(&path, "one\n"), Ok(FileOutcome::Changed));
        assert_eq!(write_output(&path, "one\n"), Ok(FileOutcome::Kept));
        assert_eq!(write_output(&path, "two\n"), Ok(FileOutcome::Changed));
        assert_eq!(write_output(&path, "three\n"), Ok(FileOutcome::Changed));
        assert_eq!(std::fs::read_to_string(&path).expect("written"), "three\n");
        assert_eq!(
            write_output("/dev/null", "gone\n"),
            Ok(FileOutcome::Written)
        );
        let missing = text(&directory.join("no-such-directory/file.txt"));
        assert!(
            write_output(&missing, "x")
                .expect_err("unwritable")
                .starts_with(&missing)
        );
    }

    /// A stale order is removed only where the path itself names a regular file: a symbolic link to one stays, with its target, and a path under `/dev/` or `/proc/` is never touched.
    #[test]
    fn only_a_regular_file_the_path_names_is_removed_as_a_stale_order() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/after-tables-unit/stale");
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        let (file, link) = (directory.join("order.bin"), directory.join("link.bin"));
        std::fs::write(&file, "stale").expect("writable");
        std::os::unix::fs::symlink(&file, &link).expect("linkable");
        remove_stale_order(&text(&link)).expect("left");
        assert!(file.exists() && link.exists());
        assert!(!is_staged_order(&text(&link)) && is_staged_order(&text(&file)));
        assert!(names_a_descriptor("/dev/fd/0") && !names_a_descriptor("/dev/../order.bin"));
        remove_stale_order(&text(&directory)).expect("a directory is left");
        remove_stale_order(&text(&directory.join("absent"))).expect("nothing to remove");
        remove_stale_order("/dev/fd/0").expect("a descriptor is left");
        remove_stale_order("/dev/null").expect("a device is left");
        remove_stale_order(&text(&file)).expect("removed");
        assert!(!file.exists());
    }

    /// Without `--timings` only the warnings are written, one of them naming every kern record that decides nothing and none when each decides something; with it, each line in the console's format, a tail that is empty adding nothing.
    #[test]
    fn the_lines_are_the_console_s() {
        let mut quiet: Vec<u8> = Vec::new();
        let mut lines = Lines::new(&mut quiet, false);
        lines.phase("readback").expect("written");
        lines.timing("readback", 1.26, "commit=1").expect("written");
        lines.chain("[t] kern 0.1s\n").expect("written");
        lines.warn("a warning").expect("written");
        lines.undecided_kern(&[]).expect("nothing to write");
        lines
            .undecided_kern(&[
                "qsAh.yaml:kern[21]".to_owned(),
                "qsOy.yaml:kern[14]".to_owned(),
            ])
            .expect("written");
        assert_eq!(
            String::from_utf8(quiet).expect("UTF-8"),
            "[warn] the feature text: a warning\n[warn] another record decides every pair these kern records match, so they change nothing: qsAh.yaml:kern[21], qsOy.yaml:kern[14]\n"
        );
        let mut timed: Vec<u8> = Vec::new();
        let mut lines = Lines::new(&mut timed, true);
        lines.phase("readback").expect("written");
        lines.timing("readback", 1.26, "commit=1").expect("written");
        lines.timing("font_intent", 0.04, "").expect("written");
        assert_eq!(
            String::from_utf8(timed).expect("UTF-8"),
            "[phase] readback\n[t] readback 1.3s commit=1\n[t] font_intent 0.0s\n"
        );
        assert_eq!(rss_token(431_000_000), "rss_gb=0.43");
    }
}
