//! `ams-build glyph-chain`: the build's glyph chain, over a build directory's tables: glyph minting ([`crate::mint`]), the kern stage ([`crate::kern_stage`]), the defect gates ([`crate::defects`]) and the glyph-facts sidecar ([`crate::glyph_facts`]), and, when the request asks for them, the emission after them ([`crate::emit`]) and the compile of Senior Regular and Bold from what the chain minted and the emission wrote ([`crate::compile`]). Each module's docs specify its stage. [`stages`] runs every stage over a parsed request and writes nothing, and [`run`] writes and answers what they came to. `ams-build after-tables`, which a build and a `--kern-only` pass run, runs the same stages with the emission and the compile, and goes on to read-back and the kern inventory in the same process ([`crate::after_tables`]), which this module does not reach. This subcommand runs without either for a `--gates-only` pass, for the defect gates (`run_build_gates.run_gates_only`), through `engine/pipeline/glyph_chain_exec.py`, which writes its request and decodes its answer, and with them for the tests that compile a font of their own (`fixtures.emission`) and the crate's own.
//!
//! # The request
//!
//! One JSON object, [`REQUEST_FORMAT`], holding exactly these fields, and `emit` and `compile` beside them or not:
//!
//! - `inputs`: the stamp every configuration's windows head must carry (`run_build.tables_inputs`).
//! - `tables`: one `{"config", "head", "head_file", "joins"}` for each settlement configuration, in the build's order, naming its windows head, head file and join table ([`crate::tables`]); a configuration is listed once.
//! - `kern`: the kern records, exactly the kern request's `kern` (`kernel_io.kern_payload`): whether the spec is narrowed, each rune's kern block, each kern glyph with its drawing and its records, and each kern group, read by the kernel's own reader ([`ams_kernel::kern_input`]).
//! - `cosmetic`: each modeled rune's `cosmetic:` records (`model.Rune.cosmetic`), `{rune: [{"feature", "stance", "bitmap", "y_offset"}, …]}`, a rune with none left out.
//! - `variation_sequences`: the registry's variation sequences (`model.ScriptRegistry.variation_sequences`), each `{"selector": code point, "fonts": [font, …], "runes": {rune: stance}}`, a selector listed once.
//! - `namer_dots`: the namer dot's two drawings, the `.prop` records of `periodcentered` and `periodcentered.lowered` in `glyph_data/punctuation.yaml`, in that order, each `{"name", "bitmap", "y_offset"}`.
//! - `allow`: the signatures `engine/contact-allow.yaml` blesses (`defects.read_allow`), strictly ascending.
//! - `outputs`: `{"kern_tsv", "kern_classes", "glyph_facts", "summary"}`, each the path to write that file at, or null to write none; no two name one path.
//! - `answered`: the files whose text the answer carries instead, a list of `kern_tsv`, `kern_classes` and `glyph_facts` in that order, each at most once and none an output names a path for. A `--gates-only` pass asks for none and writes none of them. The after-tables run refuses a request that asks for one ([`crate::after_tables`]) and writes each itself. The tests ask for them, to compare their texts.
//!
//! - `emit`: the emission's own request, or null; the emission's module docs specify it ([`crate::emit`]). A request without the field, as a `--gates-only` pass writes it, emits nothing.
//! - `compile`: null, or, beside an `emit` that is not null, `{"glyph_files", "glyph_names", "outputs", "fea"}`: Senior is compiled whole ([`crate::compile::compile_from`]) from the glyphs the chain mints and the rune feature text the emission writes, in memory, with the glyph files `glyph_files` names (a list, in the order they merge, or null for a font of the runes alone) and the glyph-name map `glyph_names`, as a compile request names them, and written to `outputs`, `{"regular": <path>, "bold": <path> or null}`, with the feature file at `fea` (a path, or null for none). Its glyphs are the groups the answer's `glyphs` lists but `realized`, in that order, a later group's glyph replacing an earlier one's under the same cell in that cell's place, and its variation sequences the answer's `variation_sequences`. The glyph files and the map are read before any stage runs, so a glyph file the compile refuses stops the run before anything is written; an `emit` whose `midword` is null takes the mid-word glyphs those glyph files give. No path of `compile` names a path another output of the request names, and no two of its own name one.
//!
//! `kern`, `cosmetic` and `variation_sequences` are fields of the spec `spec_load` loads that its dump (`kernel_io.spec_json`) leaves out (`model.KERNEL_FIELD`); `namer_dots` and `allow` are read from their YAML files, outside the spec. `engine/pipeline/glyph_chain_exec.py` writes all five from the spec and the two files. Every object holds exactly its fields, and no object holds a key twice; a boolean is no integer, a bitmap is a list of strings and a `y_offset` an integer.
//!
//! # What it writes
//!
//! Every stage runs before any file is written, so a run whose stage fails writes nothing. Then each output the request names is written, in the order above, unless the file there already holds the same bytes, which leaves it in place (`output_sink.write_output(…, keep_if_equal=True)`); a path that is no regular file, such as the `/dev/fd/<number>` of a pipe the caller hands the binary, is written as it is:
//!
//! - `kern_tsv`, `kern.tsv`, and `kern_classes`, `kern-classes.json` ([`crate::kern_stage`]);
//! - `glyph_facts`, `Senior.glyph-facts.json` ([`crate::glyph_facts`]), whose check against the compiled font's glyph order is the compile's;
//! - `summary`, the fields of `pipeline_summary.json` the chain's first half decides, in that file's key order, indented by two spaces with a trailing newline as `run_build` writes the file: `configs`, `rules_per_config` (each configuration's rule count), `every_set_rules` (the rule count of the table `every-set`, which is no configuration, only when the request lists it), `settled_cell_glyphs`, `total_glyphs` (every minted glyph, distinct by cell: the settled cells, the raw glyphs and copies, the cosmetic copies, the variation glyphs and the namer dot's), `kern_facing_pairs`, the defect fields (`defect_errors`, `defect_flags`, `unused_records`, `waiting_on_absent_family`, `unmatched_allows`, `notes`) and `variation_sequences`. The file's other fields (`gsub_rule_count`, `kern_rules`, `font`, `bold_font`) come from emission and the compile;
//! - with an emission the request asks for that does not refuse, each emitted text the emission's `outputs` names a path for, in [`crate::emit::EMITTED`]'s order;
//! - with a compile the request asks for that does not refuse, Regular, Bold and the feature file, as [`crate::compile::write_files`] writes a compile's files, replacing every one of them or none.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-glyph-chain/1", …}` ([`ANSWER_FORMAT`]), holding after the format either:
//!
//! - `glyphs`: every minted glyph as `{"cells", "bare", "copies", "cosmetic", "variation", "dots", "realized"}`, each a list of `{"cell": [rune, stance, entry, exit, [adjustments]], "record": {…}}` in minting order. A record holds `ams_kernel::kern_input::GlyphRecord`'s fields in order, as the kern request carries a cell's glyph (`kernel_io._cell_glyph`): `name`, `bitmap` (rows top first), `y_offset`, `entry`, `exit` and `entry_curs_only` (each `[x, y]` or null), `advance_width` and `exit_ink_y` (an integer or null), `convention_exempt` (sides) and `safety_checks` (`[side, height]` pairs), and `provenance`. The font's glyphs are the groups in the order listed less `realized`, a later group's glyph replacing an earlier one's under the same cell: `realized` holds the overlay source cells the kern stage realized, which only the kern stage and the defect gates read.
//! - `ss10_copies` (`{rune: copy}`, in the spec's rune order) and `ss10_sources` (`{copy: cell}`, each copy's source cell, the letter's isolated cell, in that order); `cosmetic_substitutions` (`{feature: {glyph: copy}}`, in the copies' name order) and `cosmetic_sources` (`{copy: cell}`, each cosmetic copy's settled cell, in the settled cells' order); `variation_sequences` (`[[selector, [[code point, glyph], …]], …]`, selectors ascending). A copy kerns as its source cell (`kern.KernResolution.glyph_sides`).
//! - `summary` (the object the `summary` output holds), `defects` (`{"errors", "flags", "blessed"}`, each finding `[code, signature, message]` in report order, and `{"unused_records", "waiting_on_absent_family"}` in report order), `texts` (`{file: text}` for each file `answered` names, in its order), and `resolution`, the kern stage's resolution exactly as `resolve-kern` answers it (`kern_pairs::answer`) over the cells `glyphs` lists in order `cells`, `realized`, then the kern glyphs.
//! - and, when the request asks for the emission, `emission` after `resolution`, as the emission's module docs specify it ([`crate::emit`]); and when it asks for the compile, `compile` after `emission`: null when the emission refused, so nothing was compiled; `{"refused": message}` when the compile refused, with the compile's one-line message ([`crate::compile`]'s errors) and none of its files written; or `{"fonts", "warnings"}`, each font written as a compile's answer lists it (`{"style", "path", "glyphs", "bytes", "tables"}`, Regular first) and the feature compiler's warnings, each one line;
//! - or `kern_issues`, the kern stage's authoring errors `[[code, message], …]` (`kern.KernError`), or `kern_internal`, the message of an invariant it rests on that fails (`kern.KernInternalError`); with either, nothing is written and the exit status is 0.
//!
//! With `--timings`, one `[t] <stage> <secs>s` line for each stage that ran goes to stderr after the answer, in the format `engine/tools/console.py` defines: `glyph_chain_read` (the spec, the request, the glyph files the compile names and the tables), `glyph_minting`, `kern`, `defect_gates`, `glyph_facts`, `emission` when the request asks for it, `compile_font` when it asks for the compile and the emission did not refuse, and `glyph_chain_total`; a refused kern stage ends them after `glyph_minting`.
//!
//! # Errors
//!
//! A request, a spec or a table that is not what these docs describe, a file that cannot be read or written, a kern request the kernel's collection refuses, and a stage's own error (a cell that cannot be resolved or drawn, a label past 63 bytes, a raw glyph naming no rune, a coverage-only entry at a height the registry does not declare, a late-formation verdict the guard cannot give) exit 1 with `ams-build: ` and a one-line message on stderr, and nothing on stdout.

use std::fmt::Write as _;
use std::time::Instant;

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_input::{GlyphRecord, KernPayload};
use serde_json::{Map, Value};

use crate::assembly::{RuneGlyph, Variant};
use crate::compile::{self, FeatureFiles, LayoutSource, Quikscript};
use crate::defects::{self, Inputs, Report};
use crate::emit::{self, Emission, EmitRequest};
use crate::font_data::{self, FontSources, GlyphNames};
use crate::glyph_facts;
use crate::junior;
use crate::kern_stage::{self, Stage};
use crate::markers::EVERY_SET;
use crate::mint::{self, CosmeticRecord, Drawing, Extras, Minted, VariationSelector};
use crate::pyjson::{Json, indented, push_compact, push_string};
use crate::tables::{self, Labels, Shipping, Table, TablePaths};
use crate::view::{Cell, View};

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-glyph-chain-request/1";
/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-glyph-chain/1";
/// The namer dot's two glyphs, in the order the request lists them.
pub const NAMER_DOTS: [&str; 2] = ["periodcentered", "periodcentered.lowered"];

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "inputs",
    "tables",
    "kern",
    "cosmetic",
    "variation_sequences",
    "namer_dots",
    "allow",
    "outputs",
    "answered",
];
const TABLE_FIELDS: &[&str] = &["config", "head", "head_file", "joins"];
const COSMETIC_FIELDS: &[&str] = &["feature", "stance", "bitmap", "y_offset"];
const SELECTOR_FIELDS: &[&str] = &["selector", "fonts", "runes"];
const DRAWING_FIELDS: &[&str] = &["name", "bitmap", "y_offset"];
const OUTPUT_FIELDS: &[&str] = &["kern_tsv", "kern_classes", "glyph_facts", "summary"];
const COMPILE_FIELDS: &[&str] = &["glyph_files", "glyph_names", "outputs", "fea"];
const COMPILE_OUTPUT_FIELDS: &[&str] = &["regular", "bold"];
/// The files whose text the answer can carry, in the order `answered` lists them.
pub const ANSWERABLE: [&str; 3] = ["kern_tsv", "kern_classes", "glyph_facts"];

/// Where each file is written, or `None` for a file not written.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Outputs {
    pub kern_tsv: Option<String>,
    pub kern_classes: Option<String>,
    pub glyph_facts: Option<String>,
    pub summary: Option<String>,
}

/// The request's `compile`: the glyph files and glyph-name map Senior is compiled with, and the paths its fonts and feature file are written at.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CompileField {
    pub glyph_files: Option<Vec<String>>,
    pub glyph_names: String,
    pub regular: String,
    pub bold: Option<String>,
    pub fea: Option<String>,
}

/// One parsed request.
#[derive(Clone, Debug)]
pub struct Request {
    pub inputs: String,
    pub tables: Vec<TablePaths>,
    pub kern: KernPayload,
    pub extras: Extras,
    pub allow: HashSet<String>,
    pub outputs: Outputs,
    /// The files of [`ANSWERABLE`] whose text the answer carries, in that order.
    pub answered: Vec<String>,
    /// The emission the request asks for, if any ([`crate::emit`]).
    pub emit: Option<EmitRequest>,
    /// The compile the request asks for, if any.
    pub compile: Option<CompileField>,
}

pub(crate) fn shape(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "a list",
        Value::Object(_) => "an object",
    }
}

pub(crate) fn object<'v>(
    value: &'v Value,
    what: &str,
    fields: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    let mut held: Vec<&str> = map.keys().map(String::as_str).collect();
    held.sort_unstable();
    let mut wanted = fields.to_vec();
    wanted.sort_unstable();
    if held != wanted {
        return Err(format!(
            "{what} holds the fields {held:?}, where it holds exactly {wanted:?}"
        ));
    }
    Ok(map)
}

pub(crate) fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

pub(crate) fn name(value: &Value, what: &str) -> Result<String, String> {
    let found = text(value, what)?;
    if found.is_empty() {
        return Err(format!("{what} is empty"));
    }
    Ok(found.to_owned())
}

pub(crate) fn integer(value: &Value, what: &str) -> Result<i64, String> {
    match value {
        Value::Number(number) => number
            .as_i64()
            .ok_or_else(|| format!("{what} is {number}, not an integer within 64 bits")),
        other => Err(format!("{what} is {}, not an integer", shape(other))),
    }
}

pub(crate) fn list<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    match value {
        Value::Array(items) => Ok(items),
        other => Err(format!("{what} is {}, not a list", shape(other))),
    }
}

pub(crate) fn strings(value: &Value, what: &str) -> Result<Vec<String>, String> {
    list(value, what)?
        .iter()
        .enumerate()
        .map(|(at, item)| text(item, &format!("{what}[{at}]")).map(str::to_owned))
        .collect()
}

pub(crate) fn mapping<'v>(value: &'v Value, what: &str) -> Result<&'v Map<String, Value>, String> {
    match value {
        Value::Object(map) => Ok(map),
        other => Err(format!("{what} is {}, not an object", shape(other))),
    }
}

/// Reads the request's `kern` with the kernel's kern request reader, as the payload of a request with no cell, table or copy.
fn kern_payload(value: &Value) -> Result<KernPayload, String> {
    let mut wrapped = String::from("{\"format\":");
    push_string(&mut wrapped, ams_kernel::kern_input::KERN_REQUEST_FORMAT);
    wrapped.push_str(",\"kern\":");
    wrapped.push_str(&serde_json::to_string(value).map_err(|error| format!("kern: {error}"))?);
    wrapped.push_str(",\"cells\":[],\"realized\":[],\"tables\":[],\"ss10\":[],\"inventory\":null}");
    ams_kernel::kern_input::parse_request(&wrapped)
        .map(|request| request.kern)
        .map_err(|error| format!("kern: {error}"))
}

fn drawing_rows(value: &Value, what: &str) -> Result<Vec<String>, String> {
    strings(value, what)
}

/// Parses one request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<Request, String> {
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
    let fields: Vec<&str> = REQUEST_FIELDS
        .iter()
        .copied()
        .chain(
            ["emit", "compile"]
                .into_iter()
                .filter(|field| matches!(&value, Value::Object(top) if top.contains_key(*field))),
        )
        .collect();
    let fields = fields.as_slice();
    let top = object(&value, "the request", fields)?;
    let inputs = name(&top["inputs"], "inputs")?;
    let mut tables = Vec::new();
    for (at, item) in list(&top["tables"], "tables")?.iter().enumerate() {
        let what = format!("tables[{at}]");
        let entry = object(item, &what, TABLE_FIELDS)?;
        let paths = TablePaths {
            config: name(&entry["config"], &format!("{what}.config"))?,
            head: name(&entry["head"], &format!("{what}.head"))?,
            head_file: name(&entry["head_file"], &format!("{what}.head_file"))?,
            joins: name(&entry["joins"], &format!("{what}.joins"))?,
        };
        if tables
            .iter()
            .any(|held: &TablePaths| held.config == paths.config)
        {
            return Err(format!(
                "{what} lists the configuration {} a second time",
                paths.config
            ));
        }
        tables.push(paths);
    }
    let kern = kern_payload(&top["kern"])?;
    let mut cosmetic = Vec::new();
    for (rune, records) in mapping(&top["cosmetic"], "cosmetic")? {
        let mut read = Vec::new();
        for (at, item) in list(records, &format!("cosmetic.{rune}"))?
            .iter()
            .enumerate()
        {
            let what = format!("cosmetic.{rune}[{at}]");
            let record = object(item, &what, COSMETIC_FIELDS)?;
            read.push(CosmeticRecord {
                feature: name(&record["feature"], &format!("{what}.feature"))?,
                stance: name(&record["stance"], &format!("{what}.stance"))?,
                bitmap: drawing_rows(&record["bitmap"], &format!("{what}.bitmap"))?,
                y_offset: integer(&record["y_offset"], &format!("{what}.y_offset"))?,
            });
        }
        if read.is_empty() {
            return Err(format!(
                "cosmetic.{rune} lists no record, where a rune with none is left out"
            ));
        }
        cosmetic.push((rune.clone(), read));
    }
    let mut variation_sequences: Vec<VariationSelector> = Vec::new();
    for (at, item) in list(&top["variation_sequences"], "variation_sequences")?
        .iter()
        .enumerate()
    {
        let what = format!("variation_sequences[{at}]");
        let entry = object(item, &what, SELECTOR_FIELDS)?;
        let selector = integer(&entry["selector"], &format!("{what}.selector"))?;
        if !(0..=0x10_FFFF).contains(&selector) {
            return Err(format!("{what}.selector {selector} is no code point"));
        }
        if variation_sequences
            .iter()
            .any(|held| held.selector == selector)
        {
            return Err(format!(
                "{what} lists the selector {selector} a second time"
            ));
        }
        let mut runes = Vec::new();
        for (rune, stance) in mapping(&entry["runes"], &format!("{what}.runes"))? {
            runes.push((rune.clone(), name(stance, &format!("{what}.runes.{rune}"))?));
        }
        variation_sequences.push(VariationSelector {
            selector,
            fonts: strings(&entry["fonts"], &format!("{what}.fonts"))?,
            runes,
        });
    }
    let mut namer_dots = Vec::new();
    let dots = list(&top["namer_dots"], "namer_dots")?;
    if dots.len() != NAMER_DOTS.len() {
        return Err(format!(
            "namer_dots lists {} drawings, where it lists the two of {NAMER_DOTS:?}",
            dots.len()
        ));
    }
    for (at, (item, expected)) in dots.iter().zip(NAMER_DOTS).enumerate() {
        let what = format!("namer_dots[{at}]");
        let drawing = object(item, &what, DRAWING_FIELDS)?;
        let found = name(&drawing["name"], &format!("{what}.name"))?;
        if found != expected {
            return Err(format!("{what} is {found}, where it is {expected}"));
        }
        namer_dots.push(Drawing {
            name: found,
            bitmap: drawing_rows(&drawing["bitmap"], &format!("{what}.bitmap"))?,
            y_offset: integer(&drawing["y_offset"], &format!("{what}.y_offset"))?,
        });
    }
    let signatures = strings(&top["allow"], "allow")?;
    if let Some(at) = signatures.windows(2).position(|pair| pair[0] >= pair[1]) {
        return Err(format!(
            "allow[{}] is not after allow[{at}], where the signatures strictly ascend",
            at + 1
        ));
    }
    let outputs = object(&top["outputs"], "outputs", OUTPUT_FIELDS)?;
    let path = |field: &str| -> Result<Option<String>, String> {
        match &outputs[field] {
            Value::Null => Ok(None),
            other => name(other, &format!("outputs.{field}")).map(Some),
        }
    };
    let outputs = Outputs {
        kern_tsv: path("kern_tsv")?,
        kern_classes: path("kern_classes")?,
        glyph_facts: path("glyph_facts")?,
        summary: path("summary")?,
    };
    let named = [
        ("kern_tsv", &outputs.kern_tsv),
        ("kern_classes", &outputs.kern_classes),
        ("glyph_facts", &outputs.glyph_facts),
        ("summary", &outputs.summary),
    ];
    for (at, (field, path)) in named.iter().enumerate() {
        if let Some(path) = path
            && let Some((earlier, _)) = named[..at]
                .iter()
                .find(|(_, held)| held.as_deref() == Some(path.as_str()))
        {
            return Err(format!(
                "outputs.{field} names the path outputs.{earlier} names, {path}"
            ));
        }
    }
    let answered = strings(&top["answered"], "answered")?;
    let mut order = ANSWERABLE.iter();
    for (at, file) in answered.iter().enumerate() {
        if !order.any(|known| known == file) {
            return Err(format!(
                "answered[{at}] is {file:?}, where answered lists {ANSWERABLE:?} in that order, each at most once"
            ));
        }
        if named
            .iter()
            .any(|(field, path)| field == file && path.is_some())
        {
            return Err(format!(
                "answered[{at}] asks for {file} in the answer, and outputs.{file} names a path for it"
            ));
        }
    }
    let taken: Vec<(&str, Option<&str>)> = named
        .iter()
        .map(|(field, path)| (*field, path.as_deref()))
        .collect();
    let emit = match top.get("emit") {
        Some(value) => emit::parse_request(value, &taken)?,
        None => None,
    };
    let compile = match top.get("compile") {
        None | Some(Value::Null) => None,
        Some(value) => {
            let Some(emitting) = &emit else {
                return Err(
                    "compile is not null, and the request asks for no emission, whose rune feature text it compiles".to_owned(),
                );
            };
            let mut named: Vec<(String, String)> = taken
                .iter()
                .filter_map(|(field, path)| {
                    path.map(|path| (format!("outputs.{field}"), path.to_owned()))
                })
                .chain(emitting.outputs.iter().filter_map(|(field, path)| {
                    path.clone()
                        .map(|path| (format!("emit.outputs.{field}"), path))
                }))
                .collect();
            Some(compile_field(value, &mut named)?)
        }
    };
    if let Some(emitting) = &emit
        && emitting.midword.is_none()
        && compile
            .as_ref()
            .is_none_or(|field| field.glyph_files.is_none())
    {
        return Err(
            "emit.midword is null, which takes the mid-word glyphs from the glyph files compile names, and compile names none".to_owned(),
        );
    }
    Ok(Request {
        inputs,
        tables,
        kern,
        extras: Extras {
            cosmetic,
            variation_sequences,
            namer_dots,
        },
        allow: signatures.into_iter().collect(),
        outputs,
        answered,
        emit,
        compile,
    })
}

/// Reads the request's `compile` that is not null, refusing a path that names one `named` holds (each with the field that names it) and adding its own to them.
fn compile_field(value: &Value, named: &mut Vec<(String, String)>) -> Result<CompileField, String> {
    let fields = object(value, "compile", COMPILE_FIELDS)?;
    let glyph_files = match &fields["glyph_files"] {
        Value::Null => None,
        files => Some(strings(files, "compile.glyph_files")?),
    };
    let outputs = object(&fields["outputs"], "compile.outputs", COMPILE_OUTPUT_FIELDS)?;
    let optional = |value: &Value, what: &str| match value {
        Value::Null => Ok(None),
        other => name(other, what).map(Some),
    };
    let field = CompileField {
        glyph_files,
        glyph_names: name(&fields["glyph_names"], "compile.glyph_names")?,
        regular: name(&outputs["regular"], "compile.outputs.regular")?,
        bold: optional(&outputs["bold"], "compile.outputs.bold")?,
        fea: optional(&fields["fea"], "compile.fea")?,
    };
    for (what, path) in [
        ("compile.outputs.regular", Some(&field.regular)),
        ("compile.outputs.bold", field.bold.as_ref()),
        ("compile.fea", field.fea.as_ref()),
    ] {
        let Some(path) = path else { continue };
        if let Some((earlier, _)) = named.iter().find(|(_, held)| held == path) {
            return Err(format!("{what} names the path {earlier} names, {path}"));
        }
        named.push((what.to_owned(), path.clone()));
    }
    Ok(field)
}

/// A JSON document read only to refuse an object that holds a key twice, which `serde_json::Value` would take the last of. The kern inventory reads its request through it too ([`crate::kern_inventory`]).
pub(crate) mod unique {
    use std::fmt;

    use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};

    use ams_kernel::hash::HashSet;

    /// Any JSON value, each object in it holding every key once.
    pub struct Unique;

    impl<'de> Deserialize<'de> for Unique {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            deserializer.deserialize_any(Unique)
        }
    }

    impl<'de> Visitor<'de> for Unique {
        type Value = Unique;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a JSON value")
        }

        fn visit_bool<E: de::Error>(self, _: bool) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_i64<E: de::Error>(self, _: i64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_u64<E: de::Error>(self, _: u64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_f64<E: de::Error>(self, _: f64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_str<E: de::Error>(self, _: &str) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_unit<E: de::Error>(self) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Unique, A::Error> {
            while seq.next_element::<Unique>()?.is_some() {}
            Ok(Unique)
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
            let mut keys: HashSet<String> = HashSet::default();
            while let Some(key) = map.next_key::<String>()? {
                if !keys.insert(key.clone()) {
                    return Err(de::Error::custom(format!("an object holds {key:?} twice")));
                }
                map.next_value::<Unique>()?;
            }
            Ok(Unique)
        }
    }
}

/// What a run comes to: the answer line, the files to write, in order, and the compile's files, which [`crate::compile::write_files`] writes after them, or the kern stage's refusal.
pub struct Outcome {
    pub answer: String,
    pub files: Vec<(String, String)>,
    pub compiled: Vec<(String, Vec<u8>)>,
}

/// What the compile a request asks for came to.
pub enum ChainCompiled {
    /// The emission refused, so nothing was compiled.
    Skipped,
    /// The compile's one-line refusal.
    Refused(String),
    /// The fonts written, as a compile's answer lists them, and the feature compiler's warnings.
    Written { fonts: Value, warnings: Vec<String> },
}

/// What the chain's stages come to over one request, before anything is written or answered: the kern stage's refusal, or every stage's result ([`Ran`]).
pub enum Chained {
    /// The kern stage's authoring errors, `(code, message)` (`kern.KernError`).
    KernIssues(Vec<(String, String)>),
    /// The message of an invariant the kern stage rests on that fails (`kern.KernInternalError`).
    KernInternal(String),
    Ran(Box<Ran>),
}

/// Every stage's result: the minted glyphs, the kern stage's resolution, the defect gates' report, the glyph-facts sidecar's text, the `summary` object, the emission and the compile the request asked for with the compile's files, each its path and bytes, and, for a caller that asked [`stages`] to keep them, each configuration's tables and join tables in table order (`None` otherwise).
pub struct Ran {
    pub minted: Minted,
    pub resolved: Box<kern_stage::Resolved>,
    pub report: Report,
    pub facts: String,
    pub summary: Json,
    pub emission: Option<Emission>,
    pub compiled: Option<ChainCompiled>,
    pub compiled_files: Vec<(String, Vec<u8>)>,
    pub tables: Option<(Vec<Table>, Vec<JoinTable>)>,
}

/// `held` when `keep` asks for it, and otherwise nothing, `held` dropped before this returns: the value is moved in, so a caller cannot go on holding what it did not ask to keep.
fn kept_if<T>(keep: bool, held: T) -> Option<T> {
    keep.then_some(held)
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

    /// Records `glyph_chain_total`, the time since the run `started`.
    pub fn total(&mut self, started: Instant) {
        self.record("glyph_chain_total", started);
    }

    /// The `[t] <stage> <secs>s` lines.
    pub fn text(&self) -> String {
        let mut out = String::new();
        for (label, seconds) in &self.lines {
            let _ = writeln!(out, "[t] {label} {seconds:.1}s");
        }
        out
    }
}

fn cell_json(cell: &Cell) -> Json {
    Json::List(vec![
        Json::str(&cell.rune),
        Json::str(&cell.stance),
        Json::optional_str(cell.entry.as_deref()),
        Json::optional_str(cell.exit.as_deref()),
        Json::strs(cell.adjustments.iter().map(String::as_str)),
    ])
}

fn pair(value: Option<(i64, i64)>) -> Json {
    value.map_or(Json::Null, |(x, y)| {
        Json::List(vec![Json::Int(x), Json::Int(y)])
    })
}

/// A glyph record as `kernel_io._encode` writes a `model.GlyphRecord`.
pub fn record_json(record: &GlyphRecord) -> Json {
    Json::Object(vec![
        ("name".to_owned(), Json::str(&record.name)),
        (
            "bitmap".to_owned(),
            Json::strs(record.bitmap.iter().map(String::as_str)),
        ),
        ("y_offset".to_owned(), Json::Int(record.y_offset)),
        ("entry".to_owned(), pair(record.entry)),
        ("exit".to_owned(), pair(record.exit)),
        ("entry_curs_only".to_owned(), pair(record.entry_curs_only)),
        (
            "advance_width".to_owned(),
            record.advance_width.map_or(Json::Null, Json::Int),
        ),
        (
            "exit_ink_y".to_owned(),
            record.exit_ink_y.map_or(Json::Null, Json::Int),
        ),
        (
            "convention_exempt".to_owned(),
            Json::strs(record.convention_exempt.iter().map(String::as_str)),
        ),
        (
            "safety_checks".to_owned(),
            Json::List(
                record
                    .safety_checks
                    .iter()
                    .map(|(side, height)| Json::strs([side.as_str(), height.as_str()]))
                    .collect(),
            ),
        ),
        ("provenance".to_owned(), Json::str(&record.provenance)),
    ])
}

fn records_json(records: &[(Cell, GlyphRecord)]) -> Json {
    Json::List(
        records
            .iter()
            .map(|(cell, record)| {
                Json::Object(vec![
                    ("cell".to_owned(), cell_json(cell)),
                    ("record".to_owned(), record_json(record)),
                ])
            })
            .collect(),
    )
}

fn defect_json(defect: &defects::Defect) -> Json {
    Json::strs([
        defect.code,
        defect.signature.as_str(),
        defect.message.as_str(),
    ])
}

/// The `summary` object, as the module docstring says.
fn summary_json(tables: &[Table], minted: &Minted, facing_pairs: usize, report: &Report) -> Json {
    let mut every: HashSet<&Cell> = HashSet::default();
    for records in [
        &minted.cells,
        &minted.bare,
        &minted.copies,
        &minted.cosmetic,
        &minted.variation,
        &minted.dots,
    ] {
        every.extend(records.iter().map(|(cell, _)| cell));
    }
    let [errors, flags, unused, waiting, unmatched, notes] = defects::summary_lines(report);
    let lines = |lines: Vec<String>| Json::List(lines.into_iter().map(Json::Str).collect());
    let configs = || tables.iter().filter(|table| table.config != EVERY_SET);
    let mut fields = vec![
        (
            "configs".to_owned(),
            Json::strs(configs().map(|table| table.config.as_str())),
        ),
        (
            "rules_per_config".to_owned(),
            Json::Object(
                configs()
                    .map(|table| (table.config.clone(), Json::count(table.rules)))
                    .collect(),
            ),
        ),
    ];
    if let Some(table) = tables.iter().find(|table| table.config == EVERY_SET) {
        fields.push(("every_set_rules".to_owned(), Json::count(table.rules)));
    }
    fields.extend([
        (
            "settled_cell_glyphs".to_owned(),
            Json::count(minted.cells.len()),
        ),
        ("total_glyphs".to_owned(), Json::count(every.len())),
        ("kern_facing_pairs".to_owned(), Json::count(facing_pairs)),
        ("defect_errors".to_owned(), lines(errors)),
        ("defect_flags".to_owned(), lines(flags)),
        ("unused_records".to_owned(), lines(unused)),
        ("waiting_on_absent_family".to_owned(), lines(waiting)),
        ("unmatched_allows".to_owned(), lines(unmatched)),
        ("notes".to_owned(), lines(notes)),
        (
            "variation_sequences".to_owned(),
            Json::List(
                minted
                    .report
                    .iter()
                    .map(|entry| {
                        Json::Object(vec![
                            (
                                "selector".to_owned(),
                                Json::Str(format!("U+{:04X}", entry.selector)),
                            ),
                            ("rune".to_owned(), Json::str(&entry.rune)),
                            ("stance".to_owned(), Json::str(&entry.stance)),
                            ("glyph".to_owned(), Json::str(&entry.glyph)),
                            ("drawn".to_owned(), Json::str(entry.drawn)),
                        ])
                    })
                    .collect(),
            ),
        ),
    ]);
    Json::Object(fields)
}

fn refusal(key: &str, value: &Json) -> String {
    let mut answer = String::from("{\"format\":");
    push_string(&mut answer, ANSWER_FORMAT);
    answer.push(',');
    push_string(&mut answer, key);
    answer.push(':');
    push_compact(&mut answer, value);
    answer.push_str("}\n");
    answer
}

/// Reads and indexes the spec dump at `spec`.
pub fn read_spec(spec: &str) -> Result<SpecIndex, String> {
    let dump = std::fs::read_to_string(spec).map_err(|error| format!("{spec}: {error}"))?;
    index_spec(spec, &dump)
}

/// Indexes the spec dump `dump`, which was read at `spec`.
pub fn index_spec(spec: &str, dump: &str) -> Result<SpecIndex, String> {
    let parsed = ams_kernel::parse::parse_spec(dump).map_err(|error| format!("{spec}: {error}"))?;
    Ok(SpecIndex::new(parsed))
}

/// Runs the chain over the spec at `spec` and the request at `request`, as the module docstring says, returning the answer and the files to write, and recording each stage's time in `timings`.
pub fn run(spec: &str, request: &str, timings: &mut Timings) -> Result<Outcome, String> {
    let started = Instant::now();
    let index = read_spec(spec)?;
    let text = std::fs::read_to_string(request).map_err(|error| format!("{request}: {error}"))?;
    let request_value = parse_request(&text).map_err(|error| format!("{request}: {error}"))?;
    drop(text);
    let ran = match stages(
        &index,
        request,
        &request_value,
        &Keeping::default(),
        timings,
        started,
    )? {
        Chained::KernIssues(issues) => {
            let value = Json::List(
                issues
                    .iter()
                    .map(|(code, message)| Json::strs([code.as_str(), message.as_str()]))
                    .collect(),
            );
            return Ok(Outcome {
                answer: refusal("kern_issues", &value),
                files: Vec::new(),
                compiled: Vec::new(),
            });
        }
        Chained::KernInternal(message) => {
            return Ok(Outcome {
                answer: refusal("kern_internal", &Json::Str(message)),
                files: Vec::new(),
                compiled: Vec::new(),
            });
        }
        Chained::Ran(ran) => ran,
    };
    let outcome = outcome(&request_value, *ran);
    timings.total(started);
    Ok(outcome)
}

/// What a caller of [`stages`] has a say in beside the request.
#[derive(Clone, Copy, Default)]
pub struct Keeping<'a> {
    /// Whether the tables and join tables are returned with the rest; if not, they are dropped before the compile, which then runs without them.
    pub tables: bool,
    /// Called with each configuration before its tables are read, for a caller whose tables are still being committed: it returns once they are there, or with why they will not be.
    pub ready: Option<Ready<'a>>,
}

/// [`Keeping::ready`].
pub type Ready<'a> = &'a dyn Fn(&str) -> Result<(), String>;

/// Runs every stage of the chain over the spec `index` holds and `request`, the request read from `request_name`, which names it in an error, and writes nothing: the glyph files the compile names and the tables are read, then the minting, the kern stage, the defect gates, the glyph-facts sidecar, the emission and the compile the request asks for, each stage's time recorded in `timings`, `glyph_chain_read` from `reading`, when the caller began reading the spec. `keeping` says when each configuration's tables may be read, and whether they are returned.
pub fn stages(
    index: &SpecIndex,
    request_name: &str,
    request_value: &Request,
    keeping: &Keeping<'_>,
    timings: &mut Timings,
    reading: Instant,
) -> Result<Chained, String> {
    let view = View::new(index);
    for (rune, _) in &request_value.extras.cosmetic {
        if view.rune(rune).is_none() {
            return Err(format!(
                "{request_name}: cosmetic.{rune} names a rune the spec does not model"
            ));
        }
    }
    let font_data: Option<(GlyphNames, Option<FontSources>)> = match &request_value.compile {
        Some(field) => {
            let names = font_data::read_glyph_names(&field.glyph_names)?;
            let sources = field
                .glyph_files
                .as_ref()
                .map(|files| font_data::read_sources(files, &names))
                .transpose()?;
            Some((names, sources))
        }
        None => None,
    };
    let midword: Vec<String> = match (&request_value.emit, &font_data) {
        (
            Some(EmitRequest {
                midword: Some(listed),
                ..
            }),
            _,
        ) => listed.clone(),
        (Some(_), Some((names, Some(sources)))) => junior::midword_glyphs(sources, names),
        _ => Vec::new(),
    };
    let mut tables: Vec<Table> = Vec::with_capacity(request_value.tables.len());
    let mut joins: Vec<JoinTable> = Vec::with_capacity(request_value.tables.len());
    let mut labels = request_value.emit.as_ref().map(|_| Labels::default());
    let mut shipping: Vec<(String, Shipping)> = Vec::new();
    let one_ships = request_value
        .emit
        .as_ref()
        .is_some_and(|emit| emit.every_set);
    for paths in &request_value.tables {
        if let Some(ready) = keeping.ready {
            ready(&paths.config)?;
        }
        let inputs = &request_value.inputs;
        // The one table's rules ship in place of the others', whose own are not kept.
        let (table, join, kept) = if one_ships && paths.config != EVERY_SET {
            let (table, join, context) = tables::read_context_table(paths, inputs)?;
            (table, join, Some(context))
        } else {
            tables::read_table(paths, inputs, labels.as_mut())?
        };
        if let Some(kept) = kept {
            shipping.push((table.config.clone(), kept));
        }
        tables.push(table);
        joins.push(join);
    }
    timings.record("glyph_chain_read", reading);

    let minting = Instant::now();
    let minted = mint::mint(
        view,
        &request_value.extras,
        tables.iter().flat_map(|table| table.cells.iter()),
    )?;
    timings.record("glyph_minting", minting);

    let kerning = Instant::now();
    let stage = kern_stage::run(
        view,
        index,
        &request_value.kern,
        &minted,
        &request_value.tables,
        &tables,
        &joins,
    )?;
    let resolved = match stage {
        Stage::Issues(issues) => return Ok(Chained::KernIssues(issues)),
        Stage::Internal(message) => return Ok(Chained::KernInternal(message)),
        Stage::Resolved(resolved) => resolved,
    };
    timings.record("kern", kerning);

    let gating = Instant::now();
    let mut extra_records = resolved.realized.clone();
    let glyph_cells = resolved.cells.len() - request_value.kern.kern_glyphs.len();
    for ((_, glyph), cell) in request_value
        .kern
        .kern_glyphs
        .iter()
        .zip(&resolved.cells[glyph_cells..])
    {
        extra_records.push((cell.clone(), glyph.record.clone()));
    }
    let copies: HashMap<&str, &GlyphRecord> = minted
        .cosmetic
        .iter()
        .map(|(_, record)| (record.name.as_str(), record))
        .collect();
    let cosmetic: Vec<(&Cell, &GlyphRecord)> = minted
        .cosmetic_sources
        .iter()
        .map(|(copy, source)| (source, copies[copy.as_str()]))
        .collect();
    let report = defects::run_gates(
        view,
        &Inputs {
            tables: &tables,
            joins: &joins,
            glyphs: &minted.cells,
            allow: &request_value.allow,
            kern_cells: &resolved.cells,
            member_values: &resolved.member_values,
            extra_records: &extra_records,
            cosmetic: &cosmetic,
        },
    )?;
    timings.record("defect_gates", gating);

    let facting = Instant::now();
    let facts = glyph_facts::document(view, &minted)?;
    timings.record("glyph_facts", facting);

    let emission = match (&request_value.emit, labels.as_mut()) {
        (Some(request), Some(labels)) => {
            let emitting = Instant::now();
            let emitted = emit::run(
                view,
                index,
                labels,
                request,
                &emit::Inputs {
                    tables: &shipping,
                    minted: &minted,
                    sides: &resolved.sides,
                    midword: &midword,
                    keep_rune: request_value.compile.is_some(),
                },
            )?;
            timings.record("emission", emitting);
            Some(emitted)
        }
        _ => None,
    };
    drop(shipping);
    drop(labels);

    let summary = summary_json(&tables, &minted, resolved.facing_pairs, &report);
    // The tables and join tables are moved here, so a run that does not keep them holds neither through the compile.
    let tables = kept_if(keeping.tables, (tables, joins));
    let mut emission = emission;
    let mut compiled_files = Vec::new();
    let compiled = match (&request_value.compile, emission.as_mut()) {
        (None, _) => None,
        (Some(field), Some(Emission::Emitted(emitted))) => {
            let compiling = Instant::now();
            let rune = emitted.rune.take().expect("kept for the compile");
            let quikscript = Quikscript::Rune {
                substitution: rune.substitution,
                cursive: rune.cursive,
                kern: rune.kern,
            };
            let (names, sources) = font_data.as_ref().expect("read with the request");
            let result = compile_request(field, &minted).and_then(|request| {
                compile::compile_from(
                    &request,
                    names,
                    sources.as_ref(),
                    &quikscript,
                    &mut compile::Timings::default(),
                    compiling,
                )
            });
            drop(quikscript);
            timings.record("compile_font", compiling);
            Some(match result {
                Err(message) => ChainCompiled::Refused(message),
                Ok(made) => {
                    let fonts = compile::font_entries(&made.fonts);
                    for font in made.fonts {
                        compiled_files.push((font.path, font.bytes));
                    }
                    if let Some((path, text)) = made.fea {
                        compiled_files.push((path, text.into_bytes()));
                    }
                    ChainCompiled::Written {
                        fonts,
                        warnings: made.warnings,
                    }
                }
            })
        }
        (Some(_), _) => Some(ChainCompiled::Skipped),
    };
    drop(font_data);
    Ok(Chained::Ran(Box::new(Ran {
        minted,
        resolved,
        report,
        facts,
        summary,
        emission,
        compiled,
        compiled_files,
        tables,
    })))
}

/// What a run over `request_value` whose stages came to `ran` writes and answers.
fn outcome(request_value: &Request, ran: Ran) -> Outcome {
    let Ran {
        minted,
        resolved,
        report,
        facts,
        summary,
        mut emission,
        compiled,
        compiled_files,
        ..
    } = ran;
    let mut files = Vec::new();
    let outputs = &request_value.outputs;
    for (path, contents) in [
        (&outputs.kern_tsv, resolved.tsv.clone()),
        (&outputs.kern_classes, resolved.classes.clone()),
        (&outputs.glyph_facts, facts.clone()),
        (&outputs.summary, format!("{}\n", indented(&summary, 2))),
    ] {
        if let Some(path) = path {
            files.push((path.clone(), contents));
        }
    }
    if let Some(Emission::Emitted(emitted)) = emission.as_mut() {
        files.append(&mut emitted.files);
    }
    let texts: Vec<(String, String)> = request_value
        .answered
        .iter()
        .map(|file| {
            let text = match file.as_str() {
                "kern_tsv" => resolved.tsv.clone(),
                "kern_classes" => resolved.classes.clone(),
                _ => facts.clone(),
            };
            (file.clone(), text)
        })
        .collect();
    let answer = answer_line(
        &minted,
        &resolved,
        &summary,
        &report,
        &texts,
        emission.as_ref(),
        compiled.as_ref(),
    );
    Outcome {
        answer,
        files,
        compiled: compiled_files,
    }
}

/// The compile request the chain's `compile` stands for: Senior, from the minted glyphs (the groups but `realized`, a later group's glyph replacing an earlier one's under the same cell in that cell's place) and the minted variation sequences, its layout compiled from the rune feature text the emission hands over in memory.
fn compile_request(field: &CompileField, minted: &Minted) -> Result<compile::Request, String> {
    let mut glyphs: Vec<RuneGlyph> = Vec::new();
    let mut at: ams_kernel::hash::HashMap<&Cell, usize> = ams_kernel::hash::HashMap::default();
    for (cell, record) in minted
        .cells
        .iter()
        .chain(&minted.bare)
        .chain(&minted.copies)
        .chain(&minted.cosmetic)
        .chain(&minted.variation)
        .chain(&minted.dots)
    {
        let glyph = RuneGlyph {
            name: record.name.clone(),
            bitmap: record.bitmap.clone(),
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
    let point = |value: i64| {
        u32::try_from(value).map_err(|_| format!("the minted code point {value} is no code point"))
    };
    let mut variation_sequences = Vec::with_capacity(minted.sequences.len());
    for (selector, mapped) in &minted.sequences {
        let mut sequences = Vec::with_capacity(mapped.len());
        for (codepoint, glyph) in mapped {
            sequences.push((point(*codepoint)?, glyph.clone()));
        }
        variation_sequences.push((point(*selector)?, sequences));
    }
    Ok(compile::Request {
        variant: Variant::Senior,
        glyphs,
        variation_sequences,
        glyph_files: field.glyph_files.clone(),
        glyph_names: field.glyph_names.clone(),
        layout: LayoutSource::Compile {
            features: FeatureFiles::None,
            fea: field.fea.clone(),
        },
        regular: field.regular.clone(),
        bold: field.bold.clone(),
    })
}

fn sources_json(sources: &[(String, Cell)]) -> Json {
    Json::Object(
        sources
            .iter()
            .map(|(copy, cell)| (copy.clone(), cell_json(cell)))
            .collect(),
    )
}

fn answer_line(
    minted: &Minted,
    resolved: &kern_stage::Resolved,
    summary: &Json,
    report: &Report,
    texts: &[(String, String)],
    emission: Option<&Emission>,
    compiled: Option<&ChainCompiled>,
) -> String {
    let glyphs = Json::Object(vec![
        ("cells".to_owned(), records_json(&minted.cells)),
        ("bare".to_owned(), records_json(&minted.bare)),
        ("copies".to_owned(), records_json(&minted.copies)),
        ("cosmetic".to_owned(), records_json(&minted.cosmetic)),
        ("variation".to_owned(), records_json(&minted.variation)),
        ("dots".to_owned(), records_json(&minted.dots)),
        ("realized".to_owned(), records_json(&resolved.realized)),
    ]);
    let ss10 = Json::Object(
        minted
            .ss10_copies
            .iter()
            .map(|(rune, copy)| (rune.clone(), Json::str(copy)))
            .collect(),
    );
    let substitutions = Json::Object(
        minted
            .cosmetic_substitutions
            .iter()
            .map(|(feature, pairs)| {
                (
                    feature.clone(),
                    Json::Object(
                        pairs
                            .iter()
                            .map(|(glyph, copy)| (glyph.clone(), Json::str(copy)))
                            .collect(),
                    ),
                )
            })
            .collect(),
    );
    let sequences = Json::List(
        minted
            .sequences
            .iter()
            .map(|(selector, mapped)| {
                Json::List(vec![
                    Json::Int(*selector),
                    Json::List(
                        mapped
                            .iter()
                            .map(|(codepoint, glyph)| {
                                Json::List(vec![Json::Int(*codepoint), Json::str(glyph)])
                            })
                            .collect(),
                    ),
                ])
            })
            .collect(),
    );
    let findings =
        |defects: &[defects::Defect]| Json::List(defects.iter().map(defect_json).collect());
    let defects = Json::Object(vec![
        ("errors".to_owned(), findings(&report.errors)),
        ("flags".to_owned(), findings(&report.flags)),
        ("blessed".to_owned(), findings(&report.blessed)),
        (
            "unused_records".to_owned(),
            Json::strs(report.unused_records.iter().map(String::as_str)),
        ),
        (
            "waiting_on_absent_family".to_owned(),
            Json::strs(report.waiting_on_absent_family.iter().map(String::as_str)),
        ),
    ]);
    let mut answer = String::with_capacity(1 << 20);
    answer.push_str("{\"format\":");
    push_string(&mut answer, ANSWER_FORMAT);
    let texts = Json::Object(
        texts
            .iter()
            .map(|(file, text)| (file.clone(), Json::str(text)))
            .collect(),
    );
    for (key, value) in [
        ("glyphs", &glyphs),
        ("ss10_copies", &ss10),
        ("ss10_sources", &sources_json(&resolved.ss10_sources)),
        ("cosmetic_substitutions", &substitutions),
        ("cosmetic_sources", &sources_json(&minted.cosmetic_sources)),
        ("variation_sequences", &sequences),
        ("summary", summary),
        ("defects", &defects),
        ("texts", &texts),
    ] {
        answer.push(',');
        push_string(&mut answer, key);
        answer.push(':');
        push_compact(&mut answer, value);
    }
    answer.push_str(",\"resolution\":");
    answer.push_str(&resolved.answer);
    if let Some(emission) = emission {
        answer.push_str(",\"emission\":");
        emit::push_answer(&mut answer, emission);
    }
    if let Some(compiled) = compiled {
        let value = match compiled {
            ChainCompiled::Skipped => Value::Null,
            ChainCompiled::Refused(message) => serde_json::json!({"refused": message}),
            ChainCompiled::Written { fonts, warnings } => {
                serde_json::json!({"fonts": fonts, "warnings": warnings})
            }
        };
        answer.push_str(",\"compile\":");
        answer.push_str(&value.to_string());
    }
    answer.push_str("}\n");
    answer
}

/// Writes `contents` at `path` unless the file there already holds those bytes, `output_sink.write_output(…, keep_if_equal=True)`.
pub fn write_output(path: &str, contents: &str) -> Result<(), String> {
    if std::fs::metadata(path).is_ok_and(|meta| meta.is_file())
        && std::fs::read(path).is_ok_and(|held| held == contents.as_bytes())
    {
        return Ok(());
    }
    std::fs::write(path, contents).map_err(|error| format!("{path}: {error}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> Value {
        serde_json::json!({
            "format": REQUEST_FORMAT,
            "inputs": "stamp",
            "tables": [{"config": "default", "head": "h", "head_file": "f", "joins": "j"}],
            "kern": {"narrowed": false, "runes": {}, "kern_glyphs": {}, "kern_groups": {}},
            "cosmetic": {"qsIt": [{"feature": "ss06", "stance": "sole", "bitmap": ["#"], "y_offset": 0}]},
            "variation_sequences": [{"selector": 65024, "fonts": ["senior"], "runes": {"qsTea": "half"}}],
            "namer_dots": [
                {"name": "periodcentered", "bitmap": ["#"], "y_offset": 3},
                {"name": "periodcentered.lowered", "bitmap": ["#"], "y_offset": 2},
            ],
            "allow": ["a", "b"],
            "outputs": {"kern_tsv": "k", "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": ["kern_classes", "glyph_facts"],
        })
    }

    fn parsed(value: &Value) -> Result<Request, String> {
        parse_request(&value.to_string())
    }

    #[test]
    fn a_request_reads_every_field() {
        let read = parsed(&request()).expect("reads");
        assert_eq!(read.inputs, "stamp");
        assert_eq!(read.tables[0].joins, "j");
        assert_eq!(read.extras.cosmetic[0].1[0].feature, "ss06");
        assert_eq!(
            read.extras.variation_sequences[0].runes,
            [("qsTea".to_owned(), "half".to_owned())]
        );
        assert_eq!(read.extras.namer_dots[1].y_offset, 2);
        assert!(read.allow.contains("b"));
        assert_eq!(read.outputs.kern_tsv.as_deref(), Some("k"));
        assert_eq!(read.outputs.summary, None);
    }

    /// A value a run does not keep is dropped by the time `kept_if` returns, and one it keeps is handed back: the tables and join tables of a `glyph-chain` run are gone before its compile starts.
    #[test]
    fn what_a_run_does_not_keep_is_dropped_at_once() {
        use std::cell::Cell as Flag;
        use std::rc::Rc;

        struct Held(Rc<Flag<bool>>);
        impl Drop for Held {
            fn drop(&mut self) {
                self.0.set(true);
            }
        }
        let dropped = Rc::new(Flag::new(false));
        let gone = kept_if(false, (Held(Rc::clone(&dropped)), vec![1u8; 8]));
        assert!(gone.is_none() && dropped.get());
        let dropped = Rc::new(Flag::new(false));
        let held = kept_if(true, Held(Rc::clone(&dropped)));
        assert!(held.is_some() && !dropped.get());
        drop(held);
        assert!(dropped.get());
    }

    /// Each departure from the request's shape is refused by name.
    #[test]
    fn a_request_the_writer_never_writes_is_refused() {
        let cases: [(&str, Value, &str); 9] = [
            (
                "format",
                serde_json::json!("ams-glyph-chain-request/0"),
                "its format is \"ams-glyph-chain-request/0\"",
            ),
            ("inputs", serde_json::json!(""), "inputs is empty"),
            (
                "tables",
                serde_json::json!([{"config": "a", "head": "h", "head_file": "f", "joins": "j"}, {"config": "a", "head": "h", "head_file": "f", "joins": "j"}]),
                "tables[1] lists the configuration a a second time",
            ),
            (
                "kern",
                serde_json::json!({"narrowed": 1, "runes": {}, "kern_glyphs": {}, "kern_groups": {}}),
                "kern: ",
            ),
            (
                "cosmetic",
                serde_json::json!({"qsIt": []}),
                "cosmetic.qsIt lists no record",
            ),
            (
                "variation_sequences",
                serde_json::json!([{"selector": true, "fonts": [], "runes": {}}]),
                "variation_sequences[0].selector is a boolean, not an integer",
            ),
            (
                "namer_dots",
                serde_json::json!([{"name": "periodcentered.lowered", "bitmap": [], "y_offset": 0}, {"name": "periodcentered", "bitmap": [], "y_offset": 0}]),
                "namer_dots[0] is periodcentered.lowered, where it is periodcentered",
            ),
            (
                "allow",
                serde_json::json!(["a", "a"]),
                "allow[1] is not after allow[0]",
            ),
            (
                "outputs",
                serde_json::json!({"kern_tsv": null}),
                "outputs holds the fields",
            ),
        ];
        for (field, value, expected) in cases {
            let mut request = request();
            request[field] = value;
            let refusal = parsed(&request).expect_err(field);
            assert!(refusal.contains(expected), "{field}: {refusal}");
        }
        let mut extra = request();
        extra["extra"] = serde_json::json!(null);
        assert!(
            parsed(&extra)
                .expect_err("refused")
                .starts_with("the request holds the fields")
        );
    }
}
