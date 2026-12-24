//! The accept's sweep with its record, in one process: `ams-sweep accept-sweep <request> [--threads=N] [--lifeline=<path>]`. `engine/review/accept_sweep.py`'s docstring says what the sweep is for, and its `ensure` runs this subcommand through `engine/review/snapshot_exec.py`; this module is the sweep's specification, step for step, and `engine/review/sweep_record.py` reads the record it writes. The table diff ([`crate::table_diff`]), each configuration's window diff ([`crate::window_diff`]) and the candidate scan ([`crate::review_scan`]) run inside this process, the window diffs one after another and the scan `--threads` wide, one thread when the flag is absent and never more than the machine's available parallelism: the scan is the process's only fan-out. Each window diff reads its two sides on threads of its own ([`crate::window_diff`]).
//!
//! **Request.** One JSON object, [`REQUEST_FORMAT`], with exactly these fields: `home`, the snapshots' home; `tables`, the build directory; `record`, where the sweep's record is (`sweep_record.RECORD_RELATIVE` beside the store); `run`, whether a sweep runs when no record answers for the inputs; `context`, the corpus build's letters of context (`sweep_record.SWEEP_CONTEXT`); and `spec`, the `ams-spec/1` dump `kernel_io.write_spec` writes, or null. Every path is written as Python's `str(Path)` writes it.
//!
//! **The sweep.** With no current snapshot under the home, or a `current` that names a snapshot that is gone, there is nothing to sweep against, and a `current` that names no snapshot directory is refused ([`crate::snapshot::current`]). The current one must read ([`crate::snapshot::load`]). The key (`sweep_record.key_for`) is its digest, the build's tables' stamp ([`crate::review_corpus::tables_stamp`]), the SHA-256 of the build's `Senior-Regular.otf`, the context, [`METHOD`] and `combinations`, whether both sides hold the table for every combination of the stylistic sets; with one of the first three missing there is nothing to sweep. A record at `record` whose key is this key answers ([`crate::review_corpus::SweepRecord::applicable`]), and so does none when `run` is false. Otherwise the sweep runs: the table diff of every settled configuration against the snapshot ([`crate::table_diff::answer_lines`]); under each changed configuration, its changed letters, the letters the corpus build finds units for, in the order its settlement entries first name them ([`changed_letters`]), each with its spelling and the certificates of its rules in either table, shortest first ([`scan_letters`]); for each configuration with a spelled letter, its window diff, and each spelled letter's witnesses: the texts the diff's witnesses of its rune's cell changes spell ([`crate::spelling::Spelling::witness`]) that the corpus build's input sweep does not make, shortest first ([`beyond_the_sweep`]); then one scan over the two fonts of every such configuration's letters with no extra texts and no join rows, with the glyphs whose outlines differ ([`crate::review_ink::Fonts::unlike`]); the merge of its answers ([`merge_finds`], [`merge_combined`]) and the cell changes no text shows ([`unwitnessed`]); and the record ([`record_document`]), written as `json.dumps(record, indent=1)` writes it and a newline, through `.<name>.partial` renamed into place. A table diff that needs the spec when the request names none answers `unspelled` before anything is said or written, and the caller asks again with the spec.
//!
//! **Combinations of stylistic sets.** Where the snapshot and the build both hold the table for every combination ([`crate::sweep_targeted::EVERY_SET`]) and the table diff finds a letter's rules changed in it, that table's windows are diffed after the settled configurations' ([`crate::window_diff::diff_combined`]). Where some combination has a witness for a cell change of the table, each one the corpus build scans is scanned as a configuration is, over the letters and texts the corpus build scans under it ([`crate::combined::letters_under`]) and its witnesses, and what a larger one's texts show of a smaller one's own goes to the smaller ([`crate::review_scan`]). The scan gives a combination only the changes that are its own, by the rule the corpus build's units follow ([`crate::combined`]), so a find under a combination is a change of its own that its witnesses show and its own candidates do not, whatever a settled configuration or another combination shows. The sweep does not find every such change: where a smaller set makes the same cell change in another text, with the same settled glyph to the left and the same letters to the right, the change can be missed, since the witnesses are a few of the change's windows and a window does not tell the two texts apart ([`crate::window_diff`]). Such a text shows as a unit where it is within the corpus build's context, or is a changed rule's certificate, and otherwise nothing says that it is there. A cell change of the table that no text at all shows is named as a configuration's is ([`unwitnessed`]). A letter's changed ink is not looked for under a combination, since a redrawn glyph is a unit whatever text shows it. Where the fonts differ and the combinations are not compared, because a side lacks the table or the snapshot's does not say how it names each letter ([`crate::combined::Compared`]), the record's `unchecked` is the line that says so, and null otherwise; the sweep says that line after its last, and says it again each time the record answers.
//!
//! **What it says.** Lines go to stderr as they happen, each its own line, and the caller prints them: no snapshot, nothing to sweep, the record that answers with what it found and each cell change no witness shows, and for a sweep that runs, what it diffs, what the diffs found, and what the sweep found and cost, its peaks among them.
//!
//! **Answer.** One JSON line, [`ANSWER_FORMAT`]: `{"format", "state": "unspelled"}`, or `{"format", "state": "answered", "swept", "record"}`, whether this run swept and wrote the record, and the record that answers for the inputs, or null.
//!
//! **The record's cost.** `configs`, `windows`, `letters`, `witnesses` and `texts` count the configurations diffed, their changed windows, the spelled letters scanned, their witnesses and the texts shaped, and `threads_asked` is the `--threads` width asked for; `diff_seconds` and `seconds` are times rounded to a tenth; `peak_diff_bytes` is this process's peak footprint once its window diffs ran, and `peak_scan_bytes` once its scan ran ([`crate::peak`]), each 0 where none ran. Both are the whole process's peak so far, its table diff, every window diff and, for the second, the scan included, so the second is never below the first. Nothing reads them back: they are for the person who reads the record.
//!
//! **What this refuses.** A record that applies but for a context written as a float or a boolean, which [`crate::review_corpus::SweepRecord::applicable`] refuses; a build windows head that is there and does not read, which `snapshot.tables_stamp` takes as no stamp; and what the table diff, the window diff and the scan refuse.

use std::path::{Path, PathBuf};
use std::time::Instant;

use ams_kernel::hash::{HashMap, HashSet};
use serde_json::{Map, Value};

use crate::combined::{Combination, Compared, letters_under};
use crate::pyform::{Json, sha256_hex};
use crate::reading::{record, string_of};
use crate::review_corpus::SweepRecord;
use crate::review_ink::Fonts;
use crate::review_scan::{self, ConfigAnswer};
use crate::review_units::{
    Bucket, ConfigDiff, SETTLED_CONFIGS, SpecView, Text, base_label, config_diff, text_order,
};
use crate::snapshot::{self, Snapshot};
use crate::spelling::Spelling;
use crate::sweep_targeted::EVERY_SET;
use crate::window_diff;

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-accept-sweep-request/1";

/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-accept-sweep/1";

/// The record's format, `sweep_record.RECORD_FORMAT`, and the sweep's method, `sweep_record.METHOD`, which a change to what the window diff or its witnesses find, or to which candidates count as showing a change already, bumps.
pub const RECORD_FORMAT: &str = "ams-review-accept-sweep/2";
pub const METHOD: &str = "window-diff/3";

const REQUEST_FIELDS: &[&str] = &[
    "format", "home", "tables", "record", "run", "context", "spec",
];

/// A record's key: each field's name and value, in the order the record writes them.
pub type Key<'k> = [(&'k str, Value); 6];

/// One parsed request.
#[derive(Debug, PartialEq, Eq)]
pub struct Request {
    pub home: PathBuf,
    pub tables: PathBuf,
    pub record: PathBuf,
    pub run: bool,
    pub context: usize,
    pub spec: Option<String>,
}

/// Parses one request, as the module docstring says.
pub fn parse_request(text: &str) -> Result<Request, String> {
    let value: Value = serde_json::from_str(text)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let fields = record(&value, "the request", REQUEST_FIELDS)?;
    if fields["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            fields["format"]
        ));
    }
    let path = |name: &str| -> Result<PathBuf, String> {
        let text = string_of(&fields[name], name)?;
        if text.is_empty() {
            return Err(format!("{name} is empty"));
        }
        Ok(PathBuf::from(text))
    };
    let spec = match &fields["spec"] {
        Value::Null => None,
        other => Some(string_of(other, "spec")?.to_owned()).filter(|spec| !spec.is_empty()),
    };
    if !fields["spec"].is_null() && spec.is_none() {
        return Err("spec is empty".to_owned());
    }
    Ok(Request {
        home: path("home")?,
        tables: path("tables")?,
        record: path("record")?,
        run: fields["run"].as_bool().ok_or("run is not a boolean")?,
        context: fields["context"]
            .as_u64()
            .and_then(|context| usize::try_from(context).ok())
            .ok_or("context is not a count")?,
        spec,
    })
}

/// What the sweep answers.
#[derive(Debug)]
pub enum Answer {
    /// A table diff needs the spec, and the request names none.
    Unspelled,
    /// The record that answers for the inputs, or none, and whether this run swept and wrote it.
    Answered {
        record: Option<Map<String, Value>>,
        swept: bool,
    },
}

impl Answer {
    pub fn line(&self) -> String {
        let format = ams_kernel::emit::json_string(ANSWER_FORMAT);
        match self {
            Self::Unspelled => format!("{{\"format\":{format},\"state\":\"unspelled\"}}\n"),
            Self::Answered { record, swept } => format!(
                "{{\"format\":{format},\"state\":\"answered\",\"swept\":{swept},\"record\":{}}}\n",
                record.as_ref().map_or_else(
                    || "null".to_owned(),
                    |record| serde_json::to_string(&Value::Object(record.clone()))
                        .expect("a record writes")
                )
            ),
        }
    }
}

// ---------------------------------------------------------------- the record's readers

/// A value as Python's `str` writes it in a line, for the record's fields a line names.
fn py_str(value: Option<&Value>) -> String {
    match value {
        None | Some(Value::Null) => "None".to_owned(),
        Some(Value::String(text)) => text.clone(),
        Some(Value::Bool(flag)) => crate::pystr::repr_bool(*flag).to_owned(),
        Some(other) => other.to_string(),
    }
}

/// The distinct changes a record names, in its order (`sweep_record.changes`).
fn changes(record: &Map<String, Value>) -> Vec<&str> {
    let mut found: Vec<&str> = Vec::new();
    for entry in record
        .get("changes")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or_default()
    {
        if let Some(change) = entry.get("change").and_then(Value::as_str)
            && !found.contains(&change)
        {
            found.push(change);
        }
    }
    found
}

/// The cell changes a record says no text shows, as it lists them (`sweep_record.unwitnessed`).
fn unwitnessed_entries(record: &Map<String, Value>) -> Vec<&Map<String, Value>> {
    record
        .get("unwitnessed")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or_default()
        .iter()
        .filter_map(Value::as_object)
        .collect()
}

fn plural(count: usize, one: &str, many: &str) -> String {
    format!("{count} {}", if count == 1 { one } else { many })
}

/// A count with commas between its thousands, as Python's `{:,}` writes it.
fn thousands(count: usize) -> String {
    let digits = count.to_string();
    let mut out = String::new();
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// What a record found, in a clause, as `accept_sweep.summary` writes it.
pub fn summary(record: &Map<String, Value>) -> String {
    let found = changes(record);
    let missing = unwitnessed_entries(record);
    let mut clause = if found.is_empty() {
        "nothing the corpus build's candidates do not show".to_owned()
    } else {
        let mut configs: Vec<String> = record
            .get("changes")
            .and_then(Value::as_array)
            .map(Vec::as_slice)
            .unwrap_or_default()
            .iter()
            .map(|entry| py_str(entry.get("config")))
            .collect();
        configs.sort();
        configs.dedup();
        format!(
            "{} the corpus build's candidates do not show, under {}",
            plural(found.len(), "change", "changes"),
            configs.join(", ")
        )
    };
    if !missing.is_empty() {
        clause.push_str(&format!(
            ", and {} no witness shows",
            plural(missing.len(), "cell change", "cell changes")
        ));
    }
    clause
}

/// The line that says the record's sweep compared no combination of the stylistic sets, or none where it did.
fn unchecked_line(record: &Map<String, Value>) -> Option<String> {
    let line = record.get("unchecked")?.as_str()?;
    Some(format!("accept sweep: {line}"))
}

/// One line for each cell change the record says no text shows, its configuration, the change and the window that makes it, which the sweep writes after its closing line.
pub fn unwitnessed_lines(record: &Map<String, Value>) -> Vec<String> {
    unwitnessed_entries(record)
        .into_iter()
        .map(|entry| {
            format!(
                "accept sweep: no text shows {} under {}, which the window {} makes",
                py_str(entry.get("change")),
                py_str(entry.get("config")),
                py_str(entry.get("window"))
            )
        })
        .collect()
}

// ---------------------------------------------------------------- the plan

/// A letter of a configuration as the scan reads it: its rune, its spelling or none, its rules' certificate texts, and its witnesses.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ScanLetter {
    pub rune: String,
    pub word: Option<Text>,
    pub certificates: Vec<Text>,
    pub witnesses: Vec<Text>,
}

/// One configuration of the scan: its name, the features it turns on, a combination's groups of letters and the configurations beneath it, and its letters.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ScanConfig {
    pub config: String,
    pub groups: Vec<Vec<u32>>,
    pub beneath: Vec<String>,
    pub letters: Vec<ScanLetter>,
}

/// The sweep's work: each configuration's part of the scan, each one's window diff, the table for every combination's last, the combinations, and the alphabet.
#[derive(Debug, Default)]
pub struct Plan {
    pub configs: Vec<ScanConfig>,
    pub diffs: Vec<window_diff::ConfigDiff>,
    pub combinations: Vec<Combination>,
    pub alphabet: Vec<u32>,
    /// Why no combination is compared, where the spec was read and none is.
    pub unchecked: Option<String>,
}

impl Plan {
    /// How many letters carry witnesses: one a configuration and spelled letter whose rules changed there.
    pub fn letters(&self) -> usize {
        self.configs
            .iter()
            .flat_map(|config| &config.letters)
            .filter(|letter| letter.word.is_some())
            .count()
    }

    /// How many witnesses the letters carry, a witness two letters carry counted for each.
    pub fn witnesses(&self) -> usize {
        self.configs
            .iter()
            .flat_map(|config| &config.letters)
            .map(|letter| letter.witnesses.len())
            .sum()
    }
}

/// What the sweep reads of the spec: how its labels spell, its letters, and its combinations of the stylistic sets.
type Read = (Spelling, SpecView, Compared);

/// The spec, read the first time it is needed.
struct LazySpec<'a> {
    path: Option<&'a str>,
    accepted: &'a Snapshot,
    tables: &'a Path,
    loaded: Option<Read>,
}

impl LazySpec<'_> {
    fn get(&mut self) -> Result<Option<&Read>, String> {
        let Some(path) = self.path else {
            return Ok(None);
        };
        if self.loaded.is_none() {
            let text = crate::read_input(path)?;
            let spec =
                ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{path}: {error}"))?;
            let (spelling, view) = (Spelling::of(&spec), SpecView::of(&spec));
            let compared = Compared::between(
                &self.accepted.directory,
                &self.accepted.configs(),
                self.tables,
                spec,
                &view,
            )?;
            self.loaded = Some((spelling, view, compared));
        }
        Ok(self.loaded.as_ref())
    }
}

/// The letters a configuration's settlement entries change, by rune in the order they first name it, provenance-only entries left out.
fn changed_letters(diff: &ConfigDiff) -> Vec<String> {
    let mut changed: Vec<String> = Vec::new();
    for entry in &diff.settlement {
        if entry.bucket == Bucket::ProvenanceOnly {
            continue;
        }
        let rune = base_label(&entry.key.input).to_owned();
        if !changed.contains(&rune) {
            changed.push(rune);
        }
    }
    changed
}

/// The scan's letters of `runes`: each rune, its spelling or none, and the certificate texts of its rules in either table, shortest first.
fn scan_letters(
    spec: &SpecView,
    runes: &[String],
    diff: &ConfigDiff,
) -> Result<Vec<ScanLetter>, String> {
    let mut certificates: HashMap<&str, Vec<Text>> = HashMap::default();
    for (label, values) in diff.old_certificates.iter().chain(&diff.new_certificates) {
        let rune = base_label(label);
        if let Some(text) = values.as_ref().filter(|values| !values.is_empty())
            && runes.iter().any(|known| known == rune)
        {
            let texts = certificates.entry(rune).or_default();
            if !texts.contains(text) {
                texts.push(text.clone());
            }
        }
    }
    let mut letters = Vec::with_capacity(runes.len());
    for rune in runes {
        let mut texts = certificates.remove(rune.as_str()).unwrap_or_default();
        texts.sort_by(|left, right| text_order(left, right));
        letters.push(ScanLetter {
            rune: rune.clone(),
            word: spec.spelled(rune)?,
            certificates: texts,
            witnesses: Vec::new(),
        });
    }
    Ok(letters)
}

/// Whether `word` occurs in `text` as a run of code points.
fn holds(text: &[u32], word: &[u32]) -> bool {
    word.is_empty() || text.windows(word.len()).any(|window| window == word)
}

/// The witnesses the corpus build's input sweep of `word` does not make, shortest first: those that do not hold the spelling, or hold it with more than `context` symbols around it.
fn beyond_the_sweep(witnesses: Vec<Text>, word: &[u32], context: usize) -> Vec<Text> {
    let mut kept: Vec<Text> = witnesses
        .into_iter()
        .filter(|text| !holds(text, word) || text.len().saturating_sub(word.len()) > context)
        .collect();
    kept.sort_by(|left, right| text_order(left, right));
    kept.dedup();
    kept
}

/// The texts a window diff's witnesses of its cell changes spell, by the rune of the cell change's letter.
fn witness_texts(
    spelling: &Spelling,
    cells: &[window_diff::CellFind],
) -> Result<HashMap<String, Vec<Text>>, String> {
    let mut witnesses: HashMap<String, Vec<Text>> = HashMap::default();
    for cell in cells {
        for labels in &cell.witnesses {
            if let Some(text) = spelling.witness(labels)?
                && !text.is_empty()
            {
                let texts = witnesses
                    .entry(base_label(&cell.input).to_owned())
                    .or_default();
                if !texts.contains(&text) {
                    texts.push(text);
                }
            }
        }
    }
    Ok(witnesses)
}

/// The scan's letters, each spelled one with its rune's witnesses that the corpus build's input sweep does not make.
fn with_witnesses(
    letters: Vec<ScanLetter>,
    mut witnesses: HashMap<String, Vec<Text>>,
    context: usize,
) -> Vec<ScanLetter> {
    letters
        .into_iter()
        .map(|letter| match &letter.word {
            None => letter,
            Some(word) => {
                let found = witnesses.remove(&letter.rune).unwrap_or_default();
                let kept = beyond_the_sweep(found, word, context);
                ScanLetter {
                    witnesses: kept,
                    ..letter
                }
            }
        })
        .collect()
}

/// The scan's part under each combination of the stylistic sets whose window diff has a witness.
fn plan_combined(
    spelling: &Spelling,
    view: &SpecView,
    combinations: &[Combination],
    diff: &ConfigDiff,
    found: &window_diff::CombinedDiff,
    context: usize,
) -> Result<Vec<ScanConfig>, String> {
    let mut own: HashMap<&str, HashMap<String, Vec<Text>>> = HashMap::default();
    for (config, cells) in &found.under {
        own.insert(config, witness_texts(spelling, cells)?);
    }
    if own.values().all(HashMap::is_empty) {
        return Ok(Vec::new());
    }
    let mut asked: HashMap<&str, Vec<crate::combined::Letter>> = HashMap::default();
    for combination in combinations {
        asked.insert(
            combination.config.as_str(),
            letters_under(view, diff, combination, &combination.changed_rules(diff)?)?,
        );
    }
    let mut configs = Vec::new();
    for combination in Combination::with_smaller(combinations, |known| {
        let config = known.config.as_str();
        !asked[config].is_empty() || own.contains_key(config)
    }) {
        let config = combination.config.as_str();
        let witnesses = own.remove(config).unwrap_or_default();
        let letters = asked
            .remove(config)
            .unwrap_or_default()
            .into_iter()
            .map(|letter| ScanLetter {
                rune: letter.rune,
                word: letter.word,
                certificates: letter.certificates,
                witnesses: Vec::new(),
            })
            .collect();
        configs.push(ScanConfig {
            config: config.to_owned(),
            groups: combination.groups.clone(),
            beneath: combination.beneath.clone(),
            letters: with_witnesses(
                letters,
                witnesses,
                review_scan::sweep_context(context, combination.groups.len()),
            ),
        });
    }
    Ok(configs)
}

/// Plans the sweep: the table diff, each changed configuration's letters, and for each configuration with a spelled letter its window diff and its letters' witnesses. None when the table diff needs the spec and the request names none.
fn plan(
    request: &Request,
    accepted: &Snapshot,
    spec: &mut LazySpec<'_>,
    say: &mut dyn FnMut(&str),
) -> Result<Option<Plan>, String> {
    let table_request =
        crate::table_diff::request_for(&accepted.directory, &accepted.configs(), &request.tables);
    let mut changed: Vec<(String, Vec<ScanLetter>)> = Vec::new();
    let mut combined: Option<ConfigDiff> = None;
    let mut unspelled = false;
    let diffed = crate::table_diff::answer_lines(&table_request, spec.path, |line| {
        let value: Value = serde_json::from_slice(line)
            .map_err(|error| format!("a table diff answer line is not JSON: {error}"))?;
        match value.get("state").and_then(Value::as_str) {
            Some("unspelled") => {
                unspelled = true;
                Ok(false)
            }
            Some("changed") => {
                let diff = config_diff(&value)?;
                let runes = changed_letters(&diff);
                if runes.is_empty() {
                    return Ok(true);
                }
                let Some((_, view, _)) = spec.get()? else {
                    unspelled = true;
                    return Ok(false);
                };
                if diff.config == EVERY_SET {
                    combined = Some(diff);
                    return Ok(true);
                }
                let letters = scan_letters(view, &runes, &diff)?;
                if letters.iter().any(|letter| letter.word.is_some()) {
                    changed.push((diff.config.clone(), letters));
                }
                Ok(true)
            }
            _ => Ok(true),
        }
    });
    diffed.map_err(|error| {
        crate::table_diff::remedied(
            error,
            Some(&accepted.directory.to_string_lossy()),
            &request.tables.to_string_lossy(),
        )
    })?;
    if unspelled {
        if spec.path.is_some() {
            return Err(
                "the table diff left a configuration unspelled with the spec in hand".to_owned(),
            );
        }
        return Ok(None);
    }
    if changed.is_empty() && combined.is_none() {
        return Ok(Some(Plan::default()));
    }
    say(&format!(
        "accept sweep: diffing the windows rows of {}{} against the snapshot's, one at a time in this process",
        plural(changed.len(), "configuration", "configurations"),
        if combined.is_some() {
            " and of the table for every combination of the stylistic sets"
        } else {
            ""
        }
    ));
    let mut diffs = Vec::with_capacity(changed.len());
    for (config, _) in &changed {
        diffs.push(
            window_diff::diff_config(&accepted.windows(), &request.tables, config).map_err(
                |error| format!("the window diff cannot read a windows output: {error}"),
            )?,
        );
    }
    let Some((spelling, view, compared)) = spec.get()? else {
        return Ok(None);
    };
    let combinations = compared.combinations();
    let mut configs = Vec::with_capacity(changed.len());
    for ((config, letters), diff) in changed.into_iter().zip(&diffs) {
        configs.push(ScanConfig {
            config,
            groups: Vec::new(),
            beneath: Vec::new(),
            letters: with_witnesses(
                letters,
                witness_texts(spelling, &diff.cells)?,
                request.context,
            ),
        });
    }
    let combined = combined.filter(|_| compared.unchecked().is_none());
    if let Some(diff) = &combined {
        let settled = diffs
            .iter()
            .flat_map(|diff| &diff.cells)
            .map(|cell| {
                (
                    base_label(&cell.input).to_owned(),
                    cell.old.clone(),
                    cell.new.clone(),
                )
            })
            .collect();
        let found = window_diff::diff_combined(
            &accepted.windows(),
            &request.tables,
            combinations,
            &settled,
        )
        .map_err(|error| format!("the window diff cannot read a windows output: {error}"))?;
        configs.extend(plan_combined(
            spelling,
            view,
            combinations,
            diff,
            &found,
            request.context,
        )?);
        diffs.push(found.table);
    }
    Ok(Some(Plan {
        configs,
        diffs,
        combinations: combinations.to_vec(),
        unchecked: compared.unchecked().map(str::to_owned),
        alphabet: view.alphabet()?,
    }))
}

// ---------------------------------------------------------------- the scan and the merge

/// A text as a JSON string; a code point that is no character, which no request can carry, is refused.
fn text_json(config: &str, text: &[u32]) -> Result<Json, String> {
    text.iter()
        .map(|point| char::from_u32(*point))
        .collect::<Option<String>>()
        .map(Json::Str)
        .ok_or_else(|| {
            let spelled: Vec<String> = text.iter().map(|point| format!("{point:04X}")).collect();
            format!(
                "{config}: the text {} holds a lone surrogate, which no review-scan request can carry",
                spelled.join(" ")
            )
        })
}

/// Runs the plan's scan in this process: its request, read by [`review_scan::parse_request`] as every request is, over the snapshot's font and the build's.
fn run_scan(
    work: &Plan,
    accepted: &Snapshot,
    tables: &Path,
    context: usize,
    workers: usize,
) -> Result<Vec<ConfigAnswer>, String> {
    let before = accepted.font();
    let after = tables.join(snapshot::FONT_NAME);
    let fonts = Fonts::open(&before, &after)?;
    let mut configs = Vec::with_capacity(work.configs.len());
    for config in &work.configs {
        let mut letters = Vec::with_capacity(config.letters.len());
        for letter in &config.letters {
            let texts = |texts: &[Text]| -> Result<Json, String> {
                texts
                    .iter()
                    .map(|text| text_json(&config.config, text))
                    .collect::<Result<Vec<Json>, String>>()
                    .map(Json::List)
            };
            letters.push(Json::Map(vec![
                ("rune".into(), Json::str(&letter.rune)),
                (
                    "word".into(),
                    match &letter.word {
                        Some(word) => text_json(&config.config, word)?,
                        None => Json::Null,
                    },
                ),
                ("certificates".into(), texts(&letter.certificates)?),
                ("witnesses".into(), texts(&letter.witnesses)?),
            ]));
        }
        configs.push(Json::Map(vec![
            ("config".into(), Json::str(&config.config)),
            (
                "features".into(),
                Json::strs(&crate::review_ink::features_for(&config.config)),
            ),
            (
                "groups".into(),
                Json::List(
                    config
                        .groups
                        .iter()
                        .map(|group| {
                            Json::List(
                                group
                                    .iter()
                                    .map(|point| Json::Int(i64::from(*point)))
                                    .collect(),
                            )
                        })
                        .collect(),
                ),
            ),
            (
                "beneath".into(),
                Json::List(
                    config
                        .beneath
                        .iter()
                        .map(|config| Json::strs(&crate::review_ink::features_for(config)))
                        .collect(),
                ),
            ),
            ("letters".into(), Json::List(letters)),
            ("extra_texts".into(), Json::List(Vec::new())),
            ("joins".into(), Json::List(Vec::new())),
        ]));
    }
    let request = Json::Map(vec![
        ("format".into(), Json::str(review_scan::REQUEST_FORMAT)),
        (
            "glyphs".into(),
            Json::List(vec![Json::strs(fonts.order(0)), Json::strs(fonts.order(1))]),
        ),
        ("unlike".into(), Json::strs(&fonts.unlike()?)),
        (
            "alphabet".into(),
            Json::List(
                work.alphabet
                    .iter()
                    .map(|point| Json::Int(i64::from(*point)))
                    .collect(),
            ),
        ),
        ("context".into(), Json::int(context)),
        ("configs".into(), Json::List(configs)),
    ]);
    drop(fonts);
    let request = review_scan::parse_request(&request.compact())
        .map_err(|error| format!("the accept sweep's scan failed: {error}"))?;
    review_scan::answers(&request, &before, &after, workers)
        .map_err(|error| format!("the accept sweep's scan failed: {error}"))
}

/// One change the sweep found that no candidate of the corpus build shows: its shortest text and what it is, as a row key names it, `settlement <rune>: <old> -> <new>` for a cell change and `quiet <rune>` for a letter the text draws with different ink and every glyph name alike.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct SweepFind {
    pub text: Text,
    pub change: String,
}

/// What the scan's answers show that the corpus build's candidates do not, by configuration in answer order, each configuration's finds shortest text first, then in code-point order, then by change.
pub fn merge_finds(answers: &[ConfigAnswer]) -> Vec<(String, Vec<SweepFind>)> {
    let mut merged = Vec::with_capacity(answers.len());
    for answer in answers {
        let seen: Vec<(&str, &str, &str)> = answer
            .substitutions
            .iter()
            .map(|cell| (cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
            .collect();
        let cells: Vec<(&str, &str, &str, &Text)> = answer
            .witness_cells
            .iter()
            .filter(|cell| {
                !seen.contains(&(cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
            })
            .map(|cell| {
                (
                    cell.rune.as_str(),
                    cell.old.as_str(),
                    cell.new.as_str(),
                    &cell.text,
                )
            })
            .collect();
        let moved: Vec<&str> = cells
            .iter()
            .flat_map(|(_, old, new, _)| [base_label(old), base_label(new)])
            .collect();
        let mut entries: Vec<SweepFind> = Vec::new();
        let mut add = |find: SweepFind| {
            if !entries.contains(&find) {
                entries.push(find);
            }
        };
        for (rune, old, new, text) in &cells {
            add(SweepFind {
                text: (*text).clone(),
                change: format!("settlement {rune}: {old} -> {new}"),
            });
        }
        for quiet in &answer.witness_quiet {
            let record = answer.quiet.iter().find(|record| record.rune == quiet.rune);
            let Some(record) = record else {
                continue;
            };
            if record.unattributed.is_some() || moved.contains(&quiet.rune.as_str()) {
                continue;
            }
            add(SweepFind {
                text: quiet.text.clone(),
                change: format!("quiet {}", quiet.rune),
            });
        }
        entries.sort_by(|left, right| {
            text_order(&left.text, &right.text).then_with(|| left.change.cmp(&right.change))
        });
        merged.push((answer.config.clone(), entries));
    }
    merged
}

/// What the combinations' witnesses show that their own candidates do not, as the module docstring's **Combinations of stylistic sets** paragraph says: each combination in answer order with its changes in [`merge_finds`]' order.
pub fn merge_combined(combined: &[ConfigAnswer]) -> Vec<(String, Vec<SweepFind>)> {
    combined
        .iter()
        .map(|answer| {
            let shown: HashSet<(&str, &str, &str)> = answer
                .substitutions
                .iter()
                .map(|cell| (cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
                .collect();
            let mut entries: Vec<SweepFind> = answer
                .witness_cells
                .iter()
                .filter(|cell| {
                    !shown.contains(&(cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
                })
                .map(|cell| SweepFind {
                    text: cell.text.clone(),
                    change: format!("settlement {}: {} -> {}", cell.rune, cell.old, cell.new),
                })
                .collect();
            entries.sort_by(|left, right| {
                text_order(&left.text, &right.text).then_with(|| left.change.cmp(&right.change))
            });
            (answer.config.clone(), entries)
        })
        .collect()
}

/// Each cell change a window diff found that the scan shows nowhere under its configuration, as its configuration, its change and its cheapest window. One of the table for every combination is shown by any answer, and is named under the first of `combinations` that picks its window's letters, or under the table where none does.
pub fn unwitnessed(
    diffs: &[window_diff::ConfigDiff],
    answers: &[ConfigAnswer],
    combinations: &[Combination],
) -> Vec<(String, String, String)> {
    let mut missing = Vec::new();
    for found in diffs {
        let every = found.config == EVERY_SET;
        let shown: Vec<(&str, &str, &str)> = answers
            .iter()
            .filter(|answer| every || answer.config == found.config)
            .flat_map(|answer| {
                answer
                    .substitutions
                    .iter()
                    .map(|cell| (cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
                    .chain(
                        answer
                            .witness_cells
                            .iter()
                            .map(|cell| (cell.rune.as_str(), cell.old.as_str(), cell.new.as_str())),
                    )
            })
            .collect();
        for cell in &found.cells {
            let rune = base_label(&cell.input);
            if !shown.contains(&(rune, cell.old.as_str(), cell.new.as_str())) {
                let under = combinations.iter().filter(|_| every).find(|combination| {
                    cell.example
                        .iter()
                        .enumerate()
                        .all(|(at, label)| at == 1 || combination.picks(label))
                });
                missing.push((
                    under.map_or(&found.config, |under| &under.config).clone(),
                    format!("settlement {rune}: {} -> {}", cell.old, cell.new),
                    cell.example.join(" "),
                ));
            }
        }
    }
    missing
}

// ---------------------------------------------------------------- the record

/// A text as its code points, colon-separated hexadecimal of at least four digits, as a unit's `codepoints` writes them.
pub fn encode(text: &[u32]) -> String {
    text.iter()
        .map(|point| format!("{point:04X}"))
        .collect::<Vec<String>>()
        .join(":")
}

/// What the record's `cost` counts.
pub struct Cost {
    pub configs: usize,
    pub windows: usize,
    pub diff_seconds: f64,
    pub peak_diff_bytes: u64,
    pub letters: usize,
    pub witnesses: usize,
    pub texts: usize,
    pub threads_asked: usize,
    pub seconds: f64,
    pub peak_scan_bytes: u64,
}

fn tenths(seconds: f64) -> Json {
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let tenths = (seconds.max(0.0) * 10.0).round() as u64;
    Json::Tenths(tenths)
}

fn bytes_json(bytes: u64) -> Json {
    Json::Int(i64::try_from(bytes).unwrap_or(i64::MAX))
}

/// The record for `key`, as a document: its format, its key, when it ran, its cost, every settled configuration's texts found (an empty list where none was), each change with its configuration and text, and each cell change no text shows with its window.
pub fn record_document(
    key: &Key<'_>,
    ran_at: &str,
    cost: &Cost,
    finds: &[(String, Vec<SweepFind>)],
    missing: &[(String, String, String)],
    unchecked: Option<&str>,
) -> Json {
    let mut listed: Vec<&str> = SETTLED_CONFIGS.to_vec();
    for (config, _) in finds {
        if !listed.contains(&config.as_str()) {
            listed.push(config);
        }
    }
    let finds_of = |config: &str| {
        finds
            .iter()
            .find(|(known, _)| known == config)
            .map_or(&[][..], |(_, entries)| entries.as_slice())
    };
    let key_json = Json::Map(
        key.iter()
            .map(|(name, value)| {
                let json = match value {
                    Value::String(text) => Json::str(text),
                    Value::Number(number) => Json::Int(number.as_i64().unwrap_or(0)),
                    Value::Bool(held) => Json::Bool(*held),
                    _ => Json::Null,
                };
                ((*name).to_owned(), json)
            })
            .collect(),
    );
    let configs = listed
        .iter()
        .map(|config| {
            let mut texts: Vec<String> = Vec::new();
            for find in finds_of(config) {
                let encoded = encode(&find.text);
                if !texts.contains(&encoded) {
                    texts.push(encoded);
                }
            }
            ((*config).to_owned(), Json::strs(&texts))
        })
        .collect();
    let changes = listed
        .iter()
        .flat_map(|config| {
            finds_of(config).iter().map(move |find| {
                Json::Map(vec![
                    ("config".into(), Json::str(*config)),
                    ("change".into(), Json::str(&find.change)),
                    ("text".into(), Json::Str(encode(&find.text))),
                ])
            })
        })
        .collect();
    Json::Map(vec![
        ("format".into(), Json::str(RECORD_FORMAT)),
        ("key".into(), key_json),
        ("ran_at".into(), Json::str(ran_at)),
        (
            "cost".into(),
            Json::Map(vec![
                ("configs".into(), Json::int(cost.configs)),
                ("windows".into(), Json::int(cost.windows)),
                ("diff_seconds".into(), tenths(cost.diff_seconds)),
                ("peak_diff_bytes".into(), bytes_json(cost.peak_diff_bytes)),
                ("letters".into(), Json::int(cost.letters)),
                ("witnesses".into(), Json::int(cost.witnesses)),
                ("texts".into(), Json::int(cost.texts)),
                ("threads_asked".into(), Json::int(cost.threads_asked)),
                ("seconds".into(), tenths(cost.seconds)),
                ("peak_scan_bytes".into(), bytes_json(cost.peak_scan_bytes)),
            ]),
        ),
        ("configs".into(), Json::Map(configs)),
        ("changes".into(), Json::List(changes)),
        (
            "unwitnessed".into(),
            Json::List(
                missing
                    .iter()
                    .map(|(config, change, window)| {
                        Json::Map(vec![
                            ("config".into(), Json::str(config)),
                            ("change".into(), Json::str(change)),
                            ("window".into(), Json::str(window)),
                        ])
                    })
                    .collect(),
            ),
        ),
        ("unchecked".into(), unchecked.map_or(Json::Null, Json::str)),
    ])
}

/// Writes `document` to `path` through `.<name>.partial` renamed into place, its directory made first.
fn write_record(path: &Path, document: &Json) -> Result<(), String> {
    if path.file_name().and_then(|name| name.to_str()).is_none() {
        return Err(format!("{} names no file", path.display()));
    }
    let mut text = String::new();
    document.indented(&mut text, 0);
    text.push('\n');
    crate::atomic::replace_bytes_committed(
        path,
        &crate::atomic::staging_path(path, ".", ".partial"),
        false,
        text.as_bytes(),
        |staging, path| {
            let held = crate::lifeline::hold();
            std::fs::rename(staging, path)?;
            crate::lifeline::committed(&held);
            Ok(())
        },
    )
}

fn format_gb(bytes: u64) -> String {
    #[allow(clippy::cast_precision_loss)]
    let gigabytes = bytes as f64 / 1e9;
    format!("{gigabytes:.2}")
}

// ---------------------------------------------------------------- the sweep

/// Finds the record for the request's inputs, running the sweep when none answers and `run` is set, as the module docstring says. `threads` is the scan's width asked for, and `workers` the width it runs at.
pub fn ensure(
    request: &Request,
    threads: usize,
    workers: usize,
    say: &mut dyn FnMut(&str),
) -> Result<Answer, String> {
    let nothing = Answer::Answered {
        record: None,
        swept: false,
    };
    let directory = match snapshot::current(&request.home)? {
        snapshot::Current::Snapshot(directory) => directory,
        snapshot::Current::Missing => {
            say(&format!(
                "accept sweep: no snapshot is current under {}, so there is nothing to sweep against",
                request.home.display()
            ));
            return Ok(nothing);
        }
        snapshot::Current::Dangling(name) => {
            say(&format!(
                "accept sweep: the current snapshot under {}, {name}, is gone, so there is nothing to sweep against",
                request.home.display()
            ));
            return Ok(nothing);
        }
    };
    let accepted = snapshot::load(&directory)?;
    let font_sha = std::fs::read(request.tables.join(snapshot::FONT_NAME))
        .ok()
        .map(|bytes| sha256_hex(&bytes));
    let stamp = crate::review_corpus::tables_stamp(&request.tables.to_string_lossy())?;
    let (Some(stamp), Some(font_sha)) = (stamp.filter(|stamp| !stamp.is_empty()), font_sha) else {
        say(&format!(
            "accept sweep: {} holds no font or no tables of one stamp, so there is nothing to sweep",
            request.tables.display()
        ));
        return Ok(nothing);
    };
    let holds = crate::table_diff::hold_combined(&accepted.configs(), &request.tables);
    let key: Key<'_> = [
        ("snapshot", Value::String(accepted.digest().to_owned())),
        ("tables", Value::String(stamp)),
        ("font", Value::String(font_sha)),
        ("ordinary_context", Value::from(request.context)),
        ("method", Value::String(METHOD.to_owned())),
        ("combinations", Value::Bool(holds == [true, true])),
    ];
    let path = request.record.to_string_lossy().into_owned();
    let found = SweepRecord::applicable(Some(&path), Some(key.clone()))?;
    if found.is_some() || !request.run {
        let record = found.map(|found| found.record);
        if let Some(record) = record.as_ref().filter(|_| request.run) {
            say(&format!(
                "accept sweep: {path} holds the sweep of these inputs, run at {}; it found {}",
                py_str(record.get("ran_at")),
                summary(record)
            ));
            for line in unwitnessed_lines(record)
                .into_iter()
                .chain(unchecked_line(record))
            {
                say(&line);
            }
        }
        return Ok(Answer::Answered {
            record,
            swept: false,
        });
    }
    let started = Instant::now();
    let mut spec = LazySpec {
        path: request.spec.as_deref(),
        accepted: &accepted,
        tables: &request.tables,
        loaded: None,
    };
    let Some(work) = plan(request, &accepted, &mut spec, say)? else {
        return Ok(Answer::Unspelled);
    };
    let diff_seconds = started.elapsed().as_secs_f64();
    let peak_diff_bytes = if work.diffs.is_empty() {
        0
    } else {
        crate::peak::footprint_bytes()
    };
    let windows: usize = work.diffs.iter().map(|found| found.windows).sum();
    let mut answers: Vec<ConfigAnswer> = Vec::new();
    let mut peak_scan_bytes = 0;
    let scanned = !work.configs.is_empty();
    if scanned {
        let cells: usize = work.diffs.iter().map(|found| found.cells.len()).sum();
        let witnesses = format!(
            "{} witness{}",
            thousands(work.witnesses()),
            if work.witnesses() == 1 { "" } else { "es" }
        );
        say(&format!(
            "accept sweep: the window diff found {} changed window{} in {} in {diff_seconds:.0}s; scanning the corpus build's candidates for {} under {} and {} beside them in this process",
            thousands(windows),
            if windows == 1 { "" } else { "s" },
            plural(cells, "cell change", "cell changes"),
            plural(work.letters(), "letter", "letters"),
            plural(work.configs.len(), "configuration", "configurations"),
            witnesses,
        ));
        answers = run_scan(&work, &accepted, &request.tables, request.context, workers)?;
        peak_scan_bytes = crate::peak::footprint_bytes();
    } else {
        say(
            "accept sweep: no letter's rules changed since the accepted snapshot, so there is nothing to sweep",
        );
    }
    let combined = answers
        .iter()
        .position(|answer| !SETTLED_CONFIGS.contains(&answer.config.as_str()))
        .unwrap_or(answers.len());
    let (settled, combined) = answers.split_at(combined);
    let mut merged = merge_finds(settled);
    merged.extend(merge_combined(combined));
    let missing = unwitnessed(&work.diffs, &answers, &work.combinations);
    let seconds = started.elapsed().as_secs_f64();
    let cost = Cost {
        configs: work.diffs.len(),
        windows,
        diff_seconds,
        peak_diff_bytes,
        letters: work.letters(),
        witnesses: work.witnesses(),
        texts: answers.iter().map(|answer| answer.texts).sum(),
        threads_asked: if scanned { threads } else { 0 },
        seconds,
        peak_scan_bytes,
    };
    let same_font = std::fs::read(accepted.directory.join(snapshot::FONT_NAME))
        .is_ok_and(|bytes| Some(sha256_hex(&bytes).as_str()) == key[2].1.as_str());
    let unchecked = crate::combined::unchecked(holds)
        .or(work.unchecked)
        .filter(|_| !same_font);
    let document = record_document(
        &key,
        &snapshot::utc_now(),
        &cost,
        &merged,
        &missing,
        unchecked.as_deref(),
    );
    write_record(&request.record, &document)?;
    let Value::Object(record) =
        serde_json::from_str::<Value>(&document.compact()).expect("a written record reads back")
    else {
        unreachable!("a record is an object")
    };
    say(&format!(
        "accept sweep: found {} in {seconds:.0}s{}; recorded in {path}",
        summary(&record),
        if peak_diff_bytes > 0 {
            format!(
                ", the process peaking at {} GB by the end of its window diffs{}",
                format_gb(peak_diff_bytes),
                if scanned && peak_scan_bytes > 0 {
                    format!(
                        " and at {} GB by the end of its scan, which asked for {threads} threads",
                        format_gb(peak_scan_bytes)
                    )
                } else {
                    String::new()
                }
            )
        } else {
            String::new()
        },
    ));
    for line in unwitnessed_lines(&record)
        .into_iter()
        .chain(unchecked_line(&record))
    {
        say(&line);
    }
    Ok(Answer::Answered {
        record: Some(record),
        swept: true,
    })
}

// ---------------------------------------------------------------- the command line

/// What `accept-sweep` was asked for: the request (`-` for standard input), the scan's width, and the lifeline to watch, if any.
#[derive(Debug, PartialEq, Eq)]
pub struct CommandPlan<'a> {
    pub request: &'a str,
    pub threads: Option<usize>,
    pub lifeline: Option<&'a str>,
}

/// Reads `accept-sweep`'s arguments, returning `None` on a usage error: one positional, at most one `--threads=` with a positive count written in ASCII digits, and at most one `--lifeline=` naming a path.
pub fn plan_command(rest: &[String]) -> Option<CommandPlan<'_>> {
    let plan = crate::review_corpus::plan(rest)?;
    Some(CommandPlan {
        request: plan.request,
        threads: plan.threads,
        lifeline: plan.lifeline,
    })
}

/// Runs the sweep the request asks for, its lines on stderr as they come, and writes the answer.
pub fn run(plan: &CommandPlan<'_>) -> Result<(), String> {
    if let Some(path) = plan.lifeline {
        crate::lifeline::watch(
            path,
            "accept-sweep",
            "stopping before the record is written",
            "stopping with the record written",
        )?;
    }
    let text = crate::read_input(plan.request)?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    let threads = plan.threads.unwrap_or(1);
    let workers = threads.min(ams_kernel::fanout::available_threads());
    let mut say = |line: &str| {
        use std::io::Write as _;
        let mut stderr = std::io::stderr().lock();
        let _ = writeln!(stderr, "{line}");
    };
    let answer = ensure(&request, threads, workers, &mut say)?;
    crate::write_out(&answer.line())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// JSON carries no lone surrogate, so a text holding one is refused before it reaches the scan's request, naming the configuration and the text's code points; any other text is a JSON string.
    #[test]
    fn a_text_holding_a_lone_surrogate_is_refused() {
        assert_eq!(
            text_json("ss05", &[0xD800, 0xE650]),
            Err("ss05: the text D800 E650 holds a lone surrogate, which no review-scan request can carry".to_owned())
        );
        assert!(
            matches!(text_json("ss05", &[0xE650, 0x20]), Ok(Json::Str(text)) if text == "\u{E650} ")
        );
    }
    use crate::review_scan::{CellAnswer, QuietAnswer, WitnessCellAnswer, WitnessQuietAnswer};

    fn text(text: &str) -> Text {
        text.chars().map(u32::from).collect()
    }

    fn cell(rune: &str, old: &str, new: &str) -> CellAnswer {
        CellAnswer {
            rune: rune.into(),
            old: old.into(),
            new: new.into(),
            length: 1,
            texts: vec![text("X")],
            lefts: vec![("#EDGE".into(), "#EDGE".into())],
        }
    }

    fn quiet(rune: &str, unattributed: Option<&str>) -> QuietAnswer {
        QuietAnswer {
            rune: rune.into(),
            unattributed: unattributed.map(text),
            quiet_certificate: None,
            quiet: None,
            certificate: None,
        }
    }

    fn witness_cell(rune: &str, old: &str, new: &str, shown: &str) -> WitnessCellAnswer {
        WitnessCellAnswer {
            rune: rune.into(),
            old: old.into(),
            new: new.into(),
            text: text(shown),
        }
    }

    fn answer(
        config: &str,
        substitutions: Vec<CellAnswer>,
        quiet: Vec<QuietAnswer>,
        witness_cells: Vec<WitnessCellAnswer>,
        witness_quiet: &[(&str, &str)],
    ) -> ConfigAnswer {
        ConfigAnswer {
            config: config.into(),
            texts: 10,
            substitutions,
            quiet,
            joins: Vec::new(),
            witness_cells,
            witness_quiet: witness_quiet
                .iter()
                .map(|(rune, shown)| WitnessQuietAnswer {
                    rune: (*rune).into(),
                    text: text(shown),
                })
                .collect(),
        }
    }

    fn finds(merged: &[(String, Vec<SweepFind>)], config: &str) -> Vec<(String, String)> {
        merged
            .iter()
            .find(|(known, _)| known == config)
            .expect("a merged configuration")
            .1
            .iter()
            .map(|find| {
                (
                    find.text
                        .iter()
                        .filter_map(|point| char::from_u32(*point))
                        .collect(),
                    find.change.clone(),
                )
            })
            .collect()
    }

    /// A witness cell stands where no candidate's substitution shows the change; a quiet witness stands only for a letter with a quiet record, which no candidate's substitution names, whose record holds no unattributed candidate, and that no standing cell change names.
    #[test]
    fn the_merge_keeps_what_no_candidate_shows_shortest_text_first() {
        let answers = vec![
            answer(
                "default",
                vec![cell("qsIt", "qsIt.c", "qsIt.d")],
                vec![quiet("qsTea", None), quiet("qsAh", None)],
                vec![
                    witness_cell("qsIt", "qsIt.c", "qsIt.d", "AAAA"),
                    witness_cell("qsIt", "qsIt.a", "qsIt.b", "abIT"),
                    witness_cell("qsTea", "qsTea.a", "qsTea.b", "aaaT"),
                ],
                &[("qsAh", "xAyz")],
            ),
            answer(
                "ss03",
                vec![],
                vec![quiet("qsAh", None)],
                vec![],
                &[("qsAh", "qAqq")],
            ),
            answer(
                "ss04",
                vec![],
                vec![quiet("qsAh", Some("A"))],
                vec![],
                &[("qsAh", "qAqq")],
            ),
            answer(
                "ss05",
                vec![cell("qsAh", "qsAh.x", "qsAh.y")],
                vec![],
                vec![],
                &[("qsAh", "qAqq")],
            ),
            answer(
                "ss07",
                vec![],
                vec![quiet("qsAh", None)],
                vec![witness_cell("qsAh", "qsAh.a", "qsAh.b", "AAAA")],
                &[("qsAh", "qA")],
            ),
        ];
        let merged = merge_finds(&answers);
        let owned = |pairs: &[(&str, &str)]| -> Vec<(String, String)> {
            pairs
                .iter()
                .map(|(text, change)| ((*text).to_owned(), (*change).to_owned()))
                .collect()
        };
        assert_eq!(
            finds(&merged, "default"),
            owned(&[
                ("aaaT", "settlement qsTea: qsTea.a -> qsTea.b"),
                ("abIT", "settlement qsIt: qsIt.a -> qsIt.b"),
                ("xAyz", "quiet qsAh"),
            ])
        );
        assert_eq!(finds(&merged, "ss03"), owned(&[("qAqq", "quiet qsAh")]));
        assert!(finds(&merged, "ss04").is_empty() && finds(&merged, "ss05").is_empty());
        assert_eq!(
            finds(&merged, "ss07"),
            owned(&[("AAAA", "settlement qsAh: qsAh.a -> qsAh.b")])
        );
        let unwitnessed_found = unwitnessed(
            &[window_diff::ConfigDiff {
                config: "default".into(),
                groups: 1,
                differing: 1,
                one_sided: 0,
                windows: 2,
                cells: vec![
                    window_diff::CellFind {
                        input: "qsTea.noentry".into(),
                        old: "qsTea.a".into(),
                        new: "qsTea.b".into(),
                        windows: 1,
                        example: vec!["qsTea".into(), "#EDGE".into()],
                        witnesses: vec![],
                    },
                    window_diff::CellFind {
                        input: "qsOy".into(),
                        old: "qsOy.a".into(),
                        new: "qsOy.b".into(),
                        windows: 1,
                        example: vec!["qsOy".into(), "qsPea.half".into()],
                        witnesses: vec![],
                    },
                ],
                seconds: 0.0,
            }],
            &answers,
            &[],
        );
        assert_eq!(
            unwitnessed_found,
            vec![(
                "default".to_owned(),
                "settlement qsOy: qsOy.a -> qsOy.b".to_owned(),
                "qsOy qsPea.half".to_owned()
            )]
        );
    }

    /// Under each combination a find is a cell change its witnesses show and its own candidates do not, whatever another combination's or a settled configuration's texts show, since each answer holds only what nothing beneath its combination shows in the same place of the same text; a letter's ink is not looked for. A cell change of the table for every combination that no answer shows is named under the first combination that picks its window, and under the table when none does.
    #[test]
    fn a_combinations_find_is_one_its_own_candidates_lack() {
        let combined = [
            answer(
                "ss03+ss04",
                vec![cell("qsIt", "qsIt.a", "qsIt.b")],
                vec![quiet("qsAh", None)],
                vec![
                    witness_cell("qsIt", "qsIt.a", "qsIt.b", "aaaaI"),
                    witness_cell("qsIt", "qsIt.g", "qsIt.h", "aaaaI"),
                ],
                &[("qsAh", "aaaaA")],
            ),
            answer(
                "ss03+ss04+ss05",
                vec![cell("qsIt", "qsIt.e", "qsIt.f")],
                vec![],
                vec![
                    witness_cell("qsIt", "qsIt.e", "qsIt.f", "aaI"),
                    witness_cell("qsIt", "qsIt.g", "qsIt.h", "aaI"),
                ],
                &[],
            ),
        ];
        let merged = merge_combined(&combined);
        let change = "settlement qsIt: qsIt.g -> qsIt.h".to_owned();
        assert_eq!(
            finds(&merged, "ss03+ss04"),
            [("aaaaI".to_owned(), change.clone())]
        );
        assert_eq!(
            finds(&merged, "ss03+ss04+ss05"),
            [("aaI".to_owned(), change)]
        );
        let missing = |new: &str, example: &[&str]| window_diff::CellFind {
            input: "qsIt@ss04".into(),
            old: "qsIt.e".into(),
            new: new.into(),
            windows: 1,
            example: example.iter().map(|label| (*label).to_owned()).collect(),
            witnesses: vec![],
        };
        let table = window_diff::ConfigDiff {
            config: EVERY_SET.into(),
            groups: 1,
            differing: 1,
            one_sided: 0,
            windows: 3,
            cells: vec![
                missing("qsIt.f", &["qsIt@ss04", "#EDGE"]),
                missing("qsIt.x", &["qsIt@ss04", "#EDGE", "qsTea@ss05"]),
                missing(
                    "qsIt.y",
                    &["qsIt@ss04", "#EDGE", "qsTea@ss03", "qsTea@ss05"],
                ),
            ],
            seconds: 0.0,
        };
        let (_, combinations) = crate::combined::tests::mini();
        let named: Vec<(String, String)> = unwitnessed(&[table], &combined, &combinations)
            .into_iter()
            .map(|(config, change, _)| (config, change))
            .collect();
        assert_eq!(
            named,
            [
                (
                    "ss04+ss05".to_owned(),
                    "settlement qsIt: qsIt.e -> qsIt.x".to_owned()
                ),
                (
                    EVERY_SET.to_owned(),
                    "settlement qsIt: qsIt.e -> qsIt.y".to_owned()
                ),
            ]
        );
    }

    /// A witness that holds the spelling with no more than the context's symbols around it is a text the corpus build's sweep makes, so it is left out; one longer, or one without the spelling, stays, shortest first.
    #[test]
    fn a_witness_the_corpus_builds_sweep_makes_is_no_witness() {
        let witnesses: Vec<Text> = ["T", "aT", "Tb", "aTb", "xyz", "abTcd"].map(text).to_vec();
        assert_eq!(
            beyond_the_sweep(witnesses.clone(), &text("T"), 1),
            ["aTb", "xyz", "abTcd"].map(text).to_vec()
        );
        assert_eq!(
            beyond_the_sweep(witnesses, &text("T"), 2),
            ["xyz", "abTcd"].map(text).to_vec()
        );
    }

    /// The record is written as `json.dumps(record, indent=1)` writes it: every settled configuration listed, texts as colon-separated code points, the times to a tenth.
    #[test]
    fn the_record_is_written_as_json_dumps_writes_it() {
        let key: Key<'_> = [
            ("snapshot", Value::from("s")),
            ("tables", Value::from("t")),
            ("font", Value::from("f")),
            ("ordinary_context", Value::from(2u64)),
            ("method", Value::from(METHOD)),
            ("combinations", Value::from(false)),
        ];
        let cost = Cost {
            configs: 1,
            windows: 3,
            diff_seconds: 12.34,
            peak_diff_bytes: 5,
            letters: 1,
            witnesses: 2,
            texts: 9,
            threads_asked: 4,
            seconds: 0.04,
            peak_scan_bytes: 6,
        };
        let finds = vec![(
            "ss03".to_owned(),
            vec![
                SweepFind {
                    text: text("\u{e652}a"),
                    change: "quiet qsTea".into(),
                },
                SweepFind {
                    text: text("\u{e652}a"),
                    change: "settlement qsTea: a -> b".into(),
                },
            ],
        )];
        let missing = vec![(
            "ss03".to_owned(),
            "settlement qsIt: c -> d".to_owned(),
            "qsIt #EDGE".to_owned(),
        )];
        let mut written = String::new();
        record_document(
            &key,
            "2026-12-13T05:00:00Z",
            &cost,
            &finds,
            &missing,
            Some("NOT CHECKED: why"),
        )
        .indented(&mut written, 0);
        let expected = "{\n \"format\": \"ams-review-accept-sweep/2\",\n \"key\": {\n  \"snapshot\": \"s\",\n  \"tables\": \"t\",\n  \"font\": \"f\",\n  \"ordinary_context\": 2,\n  \"method\": \"window-diff/3\",\n  \"combinations\": false\n },\n \"ran_at\": \"2026-12-13T05:00:00Z\",\n \"cost\": {\n  \"configs\": 1,\n  \"windows\": 3,\n  \"diff_seconds\": 12.3,\n  \"peak_diff_bytes\": 5,\n  \"letters\": 1,\n  \"witnesses\": 2,\n  \"texts\": 9,\n  \"threads_asked\": 4,\n  \"seconds\": 0.0,\n  \"peak_scan_bytes\": 6\n },\n \"configs\": {\n  \"default\": [],\n  \"ss03\": [\n   \"E652:0061\"\n  ],\n  \"ss04\": [],\n  \"ss05\": [],\n  \"ss03+ss05\": [],\n  \"ss07\": []\n },\n \"changes\": [\n  {\n   \"config\": \"ss03\",\n   \"change\": \"quiet qsTea\",\n   \"text\": \"E652:0061\"\n  },\n  {\n   \"config\": \"ss03\",\n   \"change\": \"settlement qsTea: a -> b\",\n   \"text\": \"E652:0061\"\n  }\n ],\n \"unwitnessed\": [\n  {\n   \"config\": \"ss03\",\n   \"change\": \"settlement qsIt: c -> d\",\n   \"window\": \"qsIt #EDGE\"\n  }\n ],\n \"unchecked\": \"NOT CHECKED: why\"\n}";
        assert_eq!(written, expected);
        let Value::Object(record) = serde_json::from_str::<Value>(&written).expect("JSON") else {
            panic!("an object")
        };
        assert_eq!(
            summary(&record),
            "2 changes the corpus build's candidates do not show, under ss03, and 1 cell change no witness shows"
        );
        assert_eq!(
            unwitnessed_lines(&record),
            vec!["accept sweep: no text shows settlement qsIt: c -> d under ss03, which the window qsIt #EDGE makes".to_owned()]
        );
        assert_eq!(
            unchecked_line(&record).as_deref(),
            Some("accept sweep: NOT CHECKED: why")
        );
        assert_eq!(encode(&text("\u{e652}a\u{1f600}")), "E652:0061:1F600");
        assert_eq!(thousands(907_476), "907,476");
        assert_eq!(thousands(12), "12");
        assert_eq!(thousands(1000), "1,000");
    }

    /// A refused file of either side gets what mends it, the longer directory first, and a message that names its mend or neither side is left alone.
    #[test]
    fn a_refusal_names_what_mends_it() {
        let remedied = |message: &str| {
            crate::table_diff::remedied(message.to_owned(), Some("home/abc"), "home")
        };
        assert_eq!(
            remedied("home/abc/joins-ss03.tsv.gz: bad"),
            "home/abc/joins-ss03.tsv.gz: bad; take the snapshot again"
        );
        assert_eq!(
            remedied("home/joins-ss03.tsv: bad"),
            "home/joins-ss03.tsv: bad; rebuild it with `uv run python -m engine.pipeline.run_build`"
        );
        assert_eq!(remedied("elsewhere: bad"), "elsewhere: bad");
        let mended = "x; run `uv run python -m engine.pipeline.run_build`";
        assert_eq!(remedied(mended), mended);
    }

    fn fixture(name: &str) -> String {
        std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("tests/fixtures/review-units")
                .join(name),
        )
        .expect("a fixture of make_review_units.py")
    }

    /// The letters the sweep scans for a changed configuration are its changed letters in the order its entries first name them, provenance-only ones left out, each with its spelling and its rules' certificates in either table, shortest first: over the table diff's answer line and the mini spec's dump `tests/fixtures/make_review_units.py` writes, the letters of its `letters.json`, which [`crate::review_units`]' test holds the corpus build's finder to as well.
    #[test]
    fn the_scan_letters_are_the_ones_the_finder_queues() {
        let spec = ams_kernel::parse::parse_spec(&fixture("spec.json")).expect("a spec");
        let view = SpecView::of(&spec);
        let diff =
            config_diff(&serde_json::from_str(&fixture("changed-config.json")).expect("JSON"))
                .expect("an answer line");
        let runes = changed_letters(&diff);
        let letters = scan_letters(&view, &runes, &diff).expect("letters that spell");
        let expected: Vec<Value> = serde_json::from_str(&fixture("letters.json")).expect("JSON");
        let found: Vec<Value> = letters
            .iter()
            .map(|letter| {
                serde_json::json!({
                    "rune": letter.rune,
                    "spelling": letter.word,
                    "certificates": letter.certificates,
                })
            })
            .collect();
        assert_eq!(found, expected);
    }

    /// A witness spells its boundaries as their tokens' code points, a ligature as its components', a locked or `.noentry` input as its letter, and nothing for a label that names no rune.
    #[test]
    fn a_witness_spells_boundaries_ligatures_and_locked_inputs() {
        let spec = ams_kernel::parse::parse_spec(&fixture("spec.json")).expect("a spec");
        let spelling = Spelling::of(&spec);
        let labels = |labels: &[&str]| {
            labels
                .iter()
                .map(|label| (*label).to_owned())
                .collect::<Vec<_>>()
        };
        assert_eq!(
            spelling
                .witness(&labels(&[
                    "uni200C",
                    "qsTea.noentry",
                    "qsDay_qsUtter",
                    "space",
                    "periodcentered"
                ]))
                .expect("a spelling"),
            Some(vec![0x200C, 0xE652, 0xE653, 0xE67A, 0x20, 0xB7])
        );
        assert_eq!(
            spelling
                .witness(&labels(&["qsTea", "qsNowhere"]))
                .expect("no spelling"),
            None
        );
    }

    /// A request holds exactly its fields, each of its type.
    #[test]
    fn a_request_is_read_strictly() {
        let good = r#"{"format":"ams-accept-sweep-request/1","home":"h","tables":"t","record":"r","run":true,"context":2,"spec":null}"#;
        let request = parse_request(good).expect("a whole request");
        assert_eq!(
            request,
            Request {
                home: PathBuf::from("h"),
                tables: PathBuf::from("t"),
                record: PathBuf::from("r"),
                run: true,
                context: 2,
                spec: None,
            }
        );
        for wrong in [
            good.replace("\"run\":true", "\"run\":1"),
            good.replace("\"context\":2", "\"context\":2.0"),
            good.replace("\"context\":2", "\"context\":-1"),
            good.replace("\"spec\":null", "\"spec\":\"\""),
            good.replace("\"home\":\"h\"", "\"home\":\"\""),
            good.replace("/1", "/2"),
            good.replace(",\"spec\":null", ""),
            good.replace("}", ",\"extra\":0}"),
        ] {
            assert!(parse_request(&wrong).is_err(), "{wrong}");
        }
    }
}
