//! The review corpus's candidate scan. For each configuration of a table diff it shapes every candidate text in both fonts and reduces the two runs to the cell changes they show, the changed letters' quiet records, and the prefixes and pairs the changed join rows are looked for in, then searches each changed join row's text; for the accept's sweep it also shapes each letter's witnesses. The corpus build runs the scan in its own process ([`crate::review_units::Finder::scan`] writes a request, reads it with [`parse_request`] and runs it with [`run`]) and folds the answer into units. The accept's sweep runs it in its own process too ([`crate::accept_sweep`], through [`answers`]), over a request whose configurations hold no extra texts and no join rows, and merges the answer into what the corpus does not show. This doc is the scan's specification.
//!
//! **Request.** One JSON object ([`parse_request`]) with exactly these keys:
//!
//! - `format`: [`REQUEST_FORMAT`].
//! - `glyphs`: `[before, after]`, each font's glyph order, so a glyph id names the glyph at its index in the order rather than by HarfBuzz's own name, which is cut at 63 bytes.
//! - `unlike`: the glyph names both orders hold whose outline or origin differs in the two fonts ([`crate::review_ink::Fonts::unlike`]), and nothing else. Every other name draws alike. It is not the glyphs [`crate::review_ink::Fonts::glyph_changes`] lists, which also counts a moved advance, sidebearing or cursive anchor: a glyph whose anchors alone move draws alike, and a text that holds it is quiet wherever its two runs' placements are equal.
//! - `alphabet`: the alphabet's code points (`labels.spec_alphabet`), in the order the bounded pair search tries them.
//! - `context`: how many symbols of context the input sweep puts around a changed letter (`sweep_record.SWEEP_CONTEXT`), one more for each group of a configuration past its first ([`sweep_context`]).
//! - `configs`: one object a configuration, in the order the corpus build visits them, each with exactly `config`, its name; `features`, the features it turns on ([`crate::review_ink::features_for`]); `groups`, empty for a settled configuration and for a combination of the stylistic sets the code points of each of its groups of letters ([`crate::combined::Combination`]), of each of which every text of its input sweep holds one; `beneath`, empty for a settled configuration and for a combination the features of each configuration beneath it, one list each ([`crate::combined::Combination::beneath`]); `letters`, the letters whose rows changed in the order the settlement entries first name them ([`crate::review_units::Finder::add_config`], and the accept's sweep's own reading of its table diff), each `{"rune", "word", "certificates", "witnesses"}`: the rune, its spelling ([`crate::review_units::SpecView::spelling`]) or null, the certificate texts of its rules in either table, and the witnesses the accept's sweep shapes for it, which the corpus build's request leaves empty; `extra_texts`, the texts the accept's sweep found under it (`engine/review/sweep_record.py`), which the accept's sweep's own request leaves empty; and `joins`, its changed join rows in diff order, which the accept's sweep's request leaves empty, each `{"left", "right", "old", "new", "left_word", "right_word", "inventory"}`: the row's two cells, whether the old and the new table hold the row, each cell's spelling or null, and the kerning inventory's shortest text whose run holds the pair in the new font or null.
//!
//! A text is a JSON string, read as its code points. JSON can carry no lone surrogate, so a text holding one cannot be written as a request, and each writer of a request ([`crate::review_units::Finder::add_config`], and the accept's sweep's) refuses it, naming the configuration and the text.
//!
//! A writer owes two things the parser checks: a row's `inventory` is null unless the new table holds the row, since the inventory's texts are runs of the new font; and a configuration's extra texts and each letter's witnesses are distinct and none is empty, since an empty text shapes to no glyphs.
//!
//! The parser refuses a field missing or unknown, a value of the wrong type, an empty name, spelling, extra text, witness or inventory text, an empty certificate, a glyph named twice in one order, an `unlike` name either order lacks or given twice, an alphabet symbol, configuration, feature, letter, certificate or witness of one letter, extra text, or join pair given twice in its list, a group that is empty or of more than 32, a join row that neither table holds, and an inventory text for a row the new table does not hold. [`Scan::new`] refuses a feature HarfBuzz cannot read and a sweep too large to index; [`answer`] refuses a font whose glyph count is not the length of its order.
//!
//! **Candidates.** A configuration's candidates are its extra texts, its letters' certificates, and for each letter with a spelling every text that holds the spelling with at most [`sweep_context`] alphabet symbols around it ([`sweep_texts`]) and a code point of each of the configuration's groups, the symbols and the spelling counted alike, each once, in (length, code points) order, the order a `(len(text), text)` key gives Python's `str`. "First" below means least in that order.
//!
//! **Shaping.** A text is shaped in each font through [`hb::Shaper`] at HarfBuzz's default cluster level ([`hb::ClusterLevel::MonotoneGraphemes`]), with the configuration's features on and `kern` off. A run is its glyph names, its clusters and each glyph's (x offset, y offset, x advance). A glyph id outside its font's order, a nonzero y advance and a cluster below the one before it are errors ([`glyph_fault`]). A text's two runs draw alike when their glyph names are equal, their placements are equal, and every glyph draws alike; its ink differs with every glyph name alike when the names are equal and the runs do not draw alike.
//!
//! **The main scan.** Each candidate's two runs give:
//!
//! - Its substitutions ([`substitutions`]), where the two runs' glyph names differ: each code point position that starts a cluster in both runs, the first glyph of each cluster and the code points each covers ([`cluster_starts`]), where the two glyphs differ or cover different spans. The cell change is the rune (the base label of the after glyph, or of the before glyph where the before cluster covers more), the old glyph and the new. Each change keeps its shortest candidates and every (before, after) left glyph pair it is seen after, `#EDGE` at a run's start, and its old and new glyphs' base labels are substituted.
//! - Where the two runs draw alike, a letter's `quiet_certificate` is the first such candidate among its certificates, and its `quiet` the first such candidate that holds its spelling; where its ink differs with every glyph name alike, a letter's `unattributed` is the first such candidate that holds its spelling.
//! - Each glyph of either run that is the left cell of a join row the run's table holds (the old table's for the before run, the new table's for the after run) gives a prefix, the candidate up to the end of that glyph's cluster; a cell keeps its least prefix by (length, code points), a side apiece.
//! - Each join row's pair, as two adjacent glyph names, is seen in the first candidate whose runs hold it: the before run for a row only the old table holds, the after run for one only the new table holds, and both runs for one both tables hold.
//!
//! Every reduction is a least candidate, a least prefix, or a union, so the candidates can be cut into runs of [`CHUNK_TEXTS`] and their reductions merged in candidate order ([`Finds::absorb`]) to the same result.
//!
//! **Combinations.** Under a configuration with others beneath it, a text's cell changes and join rows count only where they are its own ([`crate::combined`]): the text is shaped under each configuration beneath that can still take a change from it, in the request's order, the fewest sets first, and a cell change or a row that one of them shows at the same code point position is not the combination's. It goes to the smaller combination that shows it, where that one is in the request and nothing beneath it shows the change there ([`owned`]), and its answer takes the text as it does its own candidates' ([`receive`]), since a combination with more groups is asked for longer texts. A change that a settled configuration shows, with only larger sets beneath the combination showing it too, is dropped. A row is shown at a position where its left glyph's cluster starts there and its right glyph is next, in the before run for a row the old table alone holds, in the after run for one the new table alone holds, and in both runs, at one position, for one both hold ([`row_places`]). This goes for the candidates, the witnesses and the join search alike. The prefixes and the letters' quiet records are not asked of a combination's smaller ones: a prefix is a run's own, and a combination makes no quiet unit.
//!
//! **Witnesses.** A configuration's witnesses are its letters' witnesses, each once, in candidate order, whichever letters list them. Each is shaped as a candidate is. Its substitutions, found as the main scan finds them, give each cell change its first witness, and where its ink differs with every glyph name alike it is the `quiet` witness of each letter that lists it, the letter's first such. Nothing else is kept of a witness: it gives no letter a quiet record, no join row a prefix or a pair, and a cell change it shows is a witness cell whether or not a candidate shows the change too, which the answer's `substitutions` tell. Each reduction is a first witness, so the witnesses can be cut into runs as the candidates are ([`WitnessFinds::absorb`]).
//!
//! **The join search.** Each changed join row then takes the text the main scan saw it in (source `candidate`, which a row with no text keeps too). A text holds the row when its before run has the pair adjacent if the old table holds the row and its after run does if the new one does. The kerning inventory's text (`inventory`), then the extended texts (`extended`: each of the left cell's prefixes on the sides whose table holds the row, followed by the right cell's spelling and nothing or one alphabet symbol, each once, in candidate order), are tried in turn, each list until one holds the row or one is no less than the text found, and the first that holds is taken. Last, the bounded search (`search`): the two cells' spellings together, then with each alphabet symbol before, then after, then each pair of symbols around, in alphabet order, until one holds the row, which is taken, or one is no shorter than the text found. A row whose cells lack a spelling takes no extended or bounded texts.
//!
//! **Counts.** A configuration's `texts` counts what it shaped: its candidates, its witnesses, and each distinct text the join search shaped, which counts once however many of its rows try it.
//!
//! **Answer.** One [`ConfigAnswer`] a configuration in request order ([`answers`]), with its `config`, `texts`, `substitutions`, `quiet`, `joins`, `witness_cells` and `witness_quiet`. `substitutions` lists the cell changes in the order the scan first meets them (by first candidate, then by position within it), each the change, the length of its shortest candidates, those candidates in candidate order, and its left glyph pairs sorted ([`CellAnswer`]). `quiet` lists, in request order, the letters no substitution of the configuration names, each with its `unattributed`, `quiet_certificate`, `quiet` and least `certificate`, each a text or none ([`QuietAnswer`]). `joins` lists, in request order, each row's text, none where none was found, and its [`Source`]. `witness_cells` lists the cell changes the witnesses show, in the order the witnesses first show them, each with its first witness; `witness_quiet` lists, in request order, each letter with a quiet witness and the witness.
//!
//! **Fan-out.** The main scan's items are each configuration's candidates in runs of [`CHUNK_TEXTS`], in configuration and candidate order. The witnesses' items, after them, are each configuration's witnesses in runs of the same length, in the same order. The join search's, after those, are each configuration's rows grouped by their two cells' spellings ([`row_groups`]), in configuration order and the order of each group's first row; a group searches its rows in order and shapes a text its rows try once, since rows of one spelling try the same bounded texts. Up to `workers` threads claim each list's items in order ([`claim`]), each with a shaper per font of its own, opened at its first item. A failure stops further claims and the earliest-listed failure is reported, before which every item has run, so the answer, and the failure where there is one, are the same at any width.
//!
//! **Failures.** Where texts fail to shape, the scan names the first of them in this order: every configuration's candidates, in configuration order and candidate order; then every configuration's witnesses, in the same order; then each configuration's row groups, in the order above, each group's rows in order, and each row's texts in the order its search tries them, skipping a text its group has already shaped. A text is shaped in the before font, then the after.

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

use ams_kernel::error::IngestError;
use ams_kernel::hash::{HashMap, HashSet};
use serde_json::{Map, Value};

use crate::hb::{self, ClusterLevel, Glyph};

/// The value of every scan request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-review-scan-request/3";

/// How many candidates, or witnesses, of one configuration make one item of the main scan or of the witnesses' scan. A configuration's candidates (which `ConfigAnswer::texts` counts with its witnesses and the join search's texts) are many times this, so every worker stays busy to the end of the list while an item's reductions stay small beside its shaping.
pub const CHUNK_TEXTS: usize = 2048;

/// The left glyph a substitution at a run's start is seen after.
pub const EDGE: &str = "#EDGE";

/// The authority for the request's fields, which no dataclass declares.
const WRITER: &str = "its writer writes";

const REQUEST_FIELDS: &[&str] = &[
    "format", "glyphs", "unlike", "alphabet", "context", "configs",
];
const CONFIG_FIELDS: &[&str] = &[
    "config",
    "features",
    "groups",
    "beneath",
    "letters",
    "extra_texts",
    "joins",
];
const LETTER_FIELDS: &[&str] = &["rune", "word", "certificates", "witnesses"];
const JOIN_FIELDS: &[&str] = &[
    "left",
    "right",
    "old",
    "new",
    "left_word",
    "right_word",
    "inventory",
];

/// One parsed request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub glyphs: [Vec<String>; 2],
    pub unlike: Vec<String>,
    pub alphabet: Vec<u32>,
    pub context: usize,
    pub configs: Vec<ConfigRequest>,
}

/// One configuration of a request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfigRequest {
    pub config: String,
    pub features: Vec<String>,
    pub groups: Vec<Vec<u32>>,
    pub beneath: Vec<Vec<String>>,
    pub letters: Vec<Letter>,
    pub extra_texts: Vec<Vec<u32>>,
    pub joins: Vec<JoinRow>,
}

/// One letter whose rows changed: its rune, its spelling where it has one, its rules' certificates, and the witnesses the accept's sweep shapes for it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Letter {
    pub rune: String,
    pub word: Option<Vec<u32>>,
    pub certificates: Vec<Vec<u32>>,
    pub witnesses: Vec<Vec<u32>>,
}

/// One changed join row: its two cells, which tables hold it, its cells' spellings, and the kerning inventory's text for its pair.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JoinRow {
    pub left: String,
    pub right: String,
    pub old: bool,
    pub new: bool,
    pub left_word: Option<Vec<u32>>,
    pub right_word: Option<Vec<u32>>,
    pub inventory: Option<Vec<u32>>,
}

fn shape_of(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "an array",
        Value::Object(_) => "an object",
    }
}

/// One object of the request, already checked to carry exactly its fields.
struct Record<'a> {
    fields: &'a Map<String, Value>,
}

impl<'a> Record<'a> {
    fn open(value: &'a Value, name: &str, declared: &[&str]) -> Result<Self, IngestError> {
        let Value::Object(fields) = value else {
            return Err(IngestError::new(format!(
                "a {name} is a JSON object, not {}",
                shape_of(value)
            )));
        };
        let missing: Vec<&str> = declared
            .iter()
            .copied()
            .filter(|field| !fields.contains_key(*field))
            .collect();
        let unknown: Vec<&str> = fields
            .keys()
            .map(String::as_str)
            .filter(|key| !declared.contains(key))
            .collect();
        if !missing.is_empty() || !unknown.is_empty() {
            return Err(IngestError::new(format!(
                "a {name} carries exactly the fields {WRITER}: missing {missing:?}, unknown {unknown:?}"
            )));
        }
        Ok(Self { fields })
    }

    fn take<T>(
        &self,
        field: &'static str,
        read: impl FnOnce(&'a Value) -> Result<T, IngestError>,
    ) -> Result<T, IngestError> {
        read(&self.fields[field]).map_err(|error| error.at(field))
    }
}

fn list<T>(
    value: &Value,
    read: impl Fn(&Value) -> Result<T, IngestError>,
) -> Result<Vec<T>, IngestError> {
    let Value::Array(items) = value else {
        return Err(IngestError::new(format!(
            "expected an array, got {}",
            shape_of(value)
        )));
    };
    items
        .iter()
        .enumerate()
        .map(|(position, item)| read(item).map_err(|error| error.at(position.to_string())))
        .collect()
}

fn string(value: &Value) -> Result<&str, IngestError> {
    match value {
        Value::String(found) => Ok(found),
        other => Err(IngestError::new(format!(
            "expected a string, got {}",
            shape_of(other)
        ))),
    }
}

fn name(value: &Value) -> Result<String, IngestError> {
    let found = string(value)?;
    if found.is_empty() {
        return Err(IngestError::new("expected a name, got the empty string"));
    }
    Ok(found.to_owned())
}

fn text(value: &Value) -> Result<Vec<u32>, IngestError> {
    Ok(string(value)?.chars().map(u32::from).collect())
}

fn nonempty_text(value: &Value) -> Result<Vec<u32>, IngestError> {
    let found = text(value)?;
    if found.is_empty() {
        return Err(IngestError::new("expected a text, got the empty string"));
    }
    Ok(found)
}

fn optional<T>(
    value: &Value,
    read: impl FnOnce(&Value) -> Result<T, IngestError>,
) -> Result<Option<T>, IngestError> {
    if value.is_null() {
        Ok(None)
    } else {
        read(value).map(Some)
    }
}

fn boolean(value: &Value) -> Result<bool, IngestError> {
    match value {
        Value::Bool(found) => Ok(*found),
        other => Err(IngestError::new(format!(
            "expected a boolean, got {}",
            shape_of(other)
        ))),
    }
}

fn count(value: &Value) -> Result<usize, IngestError> {
    match value {
        Value::Number(found) => found
            .as_u64()
            .and_then(|count| usize::try_from(count).ok())
            .ok_or_else(|| IngestError::new(format!("expected a count, got the number {found}"))),
        other => Err(IngestError::new(format!(
            "expected a count, got {}",
            shape_of(other)
        ))),
    }
}

fn codepoint(value: &Value) -> Result<u32, IngestError> {
    let Value::Number(found) = value else {
        return Err(IngestError::new(format!(
            "expected a code point, got {}",
            shape_of(value)
        )));
    };
    found
        .as_u64()
        .and_then(|point| u32::try_from(point).ok())
        .filter(|point| char::from_u32(*point).is_some())
        .ok_or_else(|| IngestError::new(format!("expected a code point, got the number {found}")))
}

/// The code points of a text as the error messages and the answer spell them, uppercase hexadecimal separated by spaces.
fn spelled(text: &[u32]) -> String {
    let parts: Vec<String> = text.iter().map(|point| format!("{point:04X}")).collect();
    if parts.is_empty() {
        "the empty text".to_owned()
    } else {
        parts.join(" ")
    }
}

/// Refuses a list that names one item twice, naming the first repeat and its position.
fn unique<T: std::hash::Hash + Eq>(
    items: &[T],
    describe: impl Fn(&T) -> String,
) -> Result<(), IngestError> {
    let mut seen: HashSet<&T> = HashSet::default();
    for (position, item) in items.iter().enumerate() {
        if !seen.insert(item) {
            return Err(
                IngestError::new(format!("{} is listed twice", describe(item)))
                    .at(position.to_string()),
            );
        }
    }
    Ok(())
}

fn letter(value: &Value) -> Result<Letter, IngestError> {
    let record = Record::open(value, "letter", LETTER_FIELDS)?;
    let certificates = record.take("certificates", |value| list(value, nonempty_text))?;
    unique(&certificates, |text| {
        format!("the certificate {}", spelled(text))
    })
    .map_err(|error| error.at("certificates"))?;
    let witnesses = record.take("witnesses", |value| list(value, nonempty_text))?;
    unique(&witnesses, |text| format!("the witness {}", spelled(text)))
        .map_err(|error| error.at("witnesses"))?;
    Ok(Letter {
        rune: record.take("rune", name)?,
        word: record.take("word", |value| optional(value, nonempty_text))?,
        certificates,
        witnesses,
    })
}

fn join_row(value: &Value) -> Result<JoinRow, IngestError> {
    let record = Record::open(value, "join row", JOIN_FIELDS)?;
    let row = JoinRow {
        left: record.take("left", name)?,
        right: record.take("right", name)?,
        old: record.take("old", boolean)?,
        new: record.take("new", boolean)?,
        left_word: record.take("left_word", |value| optional(value, nonempty_text))?,
        right_word: record.take("right_word", |value| optional(value, nonempty_text))?,
        inventory: record.take("inventory", |value| optional(value, nonempty_text))?,
    };
    if !row.old && !row.new {
        return Err(IngestError::new(format!(
            "the join row {} + {} is in neither table",
            row.left, row.right
        )));
    }
    if !row.new && row.inventory.is_some() {
        return Err(IngestError::new(format!(
            "the join row {} + {} has an inventory text but the new table does not hold it",
            row.left, row.right
        ))
        .at("inventory"));
    }
    Ok(row)
}

fn config_request(value: &Value) -> Result<ConfigRequest, IngestError> {
    let record = Record::open(value, "configuration", CONFIG_FIELDS)?;
    let features = record.take("features", |value| list(value, name))?;
    unique(&features, |feature| format!("the feature {feature}"))
        .map_err(|error| error.at("features"))?;
    let groups = record.take("groups", |value| {
        list(value, |group| list(group, codepoint))
    })?;
    if groups.len() > MOST_GROUPS || groups.iter().any(Vec::is_empty) {
        return Err(IngestError::new(format!(
            "expected at most {MOST_GROUPS} groups of code points, none empty"
        ))
        .at("groups"));
    }
    let beneath = record.take("beneath", |value| {
        list(value, |features| list(features, name))
    })?;
    unique(&beneath, |features| {
        format!("the features {}", features.join("+"))
    })
    .map_err(|error| error.at("beneath"))?;
    if beneath.len() > MOST_BENEATH {
        return Err(
            IngestError::new(format!("expected at most {MOST_BENEATH} lists of features"))
                .at("beneath"),
        );
    }
    let letters = record.take("letters", |value| list(value, letter))?;
    let runes: Vec<&str> = letters.iter().map(|letter| letter.rune.as_str()).collect();
    unique(&runes, |rune| format!("the letter {rune}")).map_err(|error| error.at("letters"))?;
    let extra_texts = record.take("extra_texts", |value| list(value, nonempty_text))?;
    unique(&extra_texts, |text| format!("the text {}", spelled(text)))
        .map_err(|error| error.at("extra_texts"))?;
    let joins = record.take("joins", |value| list(value, join_row))?;
    let pairs: Vec<(&str, &str)> = joins
        .iter()
        .map(|row| (row.left.as_str(), row.right.as_str()))
        .collect();
    unique(&pairs, |(left, right)| {
        format!("the join row {left} + {right}")
    })
    .map_err(|error| error.at("joins"))?;
    Ok(ConfigRequest {
        config: record.take("config", name)?,
        features,
        groups,
        beneath,
        letters,
        extra_texts,
        joins,
    })
}

/// Parses one request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<Request, IngestError> {
    let value: Value = serde_json::from_str(input)
        .map_err(|error| IngestError::new(format!("not an {REQUEST_FORMAT} request: {error}")))?;
    match value.get("format") {
        Some(Value::String(marker)) if marker == REQUEST_FORMAT => {}
        Some(Value::String(marker)) => {
            return Err(IngestError::new(format!(
                "not an {REQUEST_FORMAT} request: format marker is {marker:?}"
            )));
        }
        Some(other) => {
            return Err(IngestError::new(format!(
                "not an {REQUEST_FORMAT} request: format marker is {}",
                shape_of(other)
            )));
        }
        None => {
            return Err(IngestError::new(format!(
                "not an {REQUEST_FORMAT} request: format marker is absent"
            )));
        }
    }
    let record = Record::open(&value, "review-scan request", REQUEST_FIELDS)?;
    let orders = record.take("glyphs", |value| list(value, |order| list(order, name)))?;
    let Ok(glyphs) = <[Vec<String>; 2]>::try_from(orders) else {
        return Err(
            IngestError::new("expected the two fonts' glyph orders, before and after").at("glyphs"),
        );
    };
    for (side, order) in glyphs.iter().enumerate() {
        unique(order, |glyph| format!("the glyph {glyph}"))
            .map_err(|error| error.at(side.to_string()).at("glyphs"))?;
    }
    let unlike = record.take("unlike", |value| list(value, name))?;
    unique(&unlike, |glyph| format!("the glyph {glyph}")).map_err(|error| error.at("unlike"))?;
    let held: [HashSet<&str>; 2] =
        [0, 1].map(|side| glyphs[side].iter().map(String::as_str).collect());
    if let Some((position, glyph)) = unlike
        .iter()
        .enumerate()
        .find(|(_, glyph)| !held.iter().all(|order| order.contains(glyph.as_str())))
    {
        return Err(IngestError::new(format!(
            "the glyph {glyph} is not in both fonts' glyph orders"
        ))
        .at(position.to_string())
        .at("unlike"));
    }
    let alphabet = record.take("alphabet", |value| list(value, codepoint))?;
    unique(&alphabet, |point| format!("the symbol U+{point:04X}"))
        .map_err(|error| error.at("alphabet"))?;
    let configs = record.take("configs", |value| list(value, config_request))?;
    let names: Vec<&str> = configs
        .iter()
        .map(|config| config.config.as_str())
        .collect();
    unique(&names, |config| format!("the configuration {config}"))
        .map_err(|error| error.at("configs"))?;
    Ok(Request {
        glyphs,
        unlike,
        alphabet,
        context: record.take("context", count)?,
        configs,
    })
}

/// Glyph names, their base labels (the name up to its first dot) and the request's cell names, interned once before the scan and read by every worker.
#[derive(Debug, Default)]
struct Names {
    ids: HashMap<String, u32>,
    names: Vec<String>,
    base: Vec<u32>,
}

impl Names {
    fn intern(&mut self, name: &str) -> u32 {
        if let Some(id) = self.ids.get(name) {
            return *id;
        }
        let id = u32::try_from(self.names.len()).expect("fewer than 2^32 names");
        self.ids.insert(name.to_owned(), id);
        self.names.push(name.to_owned());
        id
    }

    /// Gives every name its base label's id, interning the base labels, whose own base label is themselves.
    fn finish(&mut self) {
        let mut at = self.base.len();
        while at < self.names.len() {
            let name = self.names[at].clone();
            let base = name.split_once('.').map_or(name.as_str(), |(head, _)| head);
            let id = self.intern(base);
            self.base.push(id);
            at += 1;
        }
    }

    fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }
}

/// A configuration's candidates, or its witnesses, in (length, code points) order, each once, held in one buffer.
#[derive(Debug, Default)]
struct Texts {
    points: Vec<u32>,
    starts: Vec<usize>,
}

impl Texts {
    fn from_sorted(texts: &[Vec<u32>]) -> Self {
        let mut points = Vec::with_capacity(texts.iter().map(Vec::len).sum());
        let mut starts = Vec::with_capacity(texts.len() + 1);
        starts.push(0);
        for text in texts {
            points.extend_from_slice(text);
            starts.push(points.len());
        }
        Self { points, starts }
    }

    fn len(&self) -> usize {
        self.starts.len() - 1
    }

    fn get(&self, index: u32) -> &[u32] {
        let index = index as usize;
        &self.points[self.starts[index]..self.starts[index + 1]]
    }

    /// The index of `text` among the texts, or None.
    fn index_of(&self, text: &[u32]) -> Option<u32> {
        let (mut low, mut high) = (0, self.len());
        while low < high {
            let middle = usize::midpoint(low, high);
            let index = u32::try_from(middle).expect("fewer than 2^32 candidates");
            match text_order(self.get(index), text) {
                std::cmp::Ordering::Less => low = middle + 1,
                std::cmp::Ordering::Greater => high = middle,
                std::cmp::Ordering::Equal => return Some(index),
            }
        }
        None
    }
}

/// The `(len(text), text)` order over two texts: shorter first, then by code points.
fn text_order(left: &[u32], right: &[u32]) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

/// Whether `text` holds `word` as a run of code points.
fn holds_word(text: &[u32], word: &[u32]) -> bool {
    text.windows(word.len()).any(|window| window == word)
}

/// The most groups a configuration names: a text's groups are bits of a `u32`.
const MOST_GROUPS: usize = 32;

/// How many configurations a request's configuration may have beneath it, a bit each beside its own ([`Beneath`]).
const MOST_BENEATH: usize = 31;

/// How many symbols the input sweep puts around a letter under a configuration of `groups` groups: `context`, and one more for each group past the first, since a text of the configuration's own spends a symbol on each.
pub fn sweep_context(context: usize, groups: usize) -> usize {
    context.saturating_add(groups.saturating_sub(1))
}

/// Which of `groups` the code point `point` is in, a bit a group.
fn groups_of(groups: &[Vec<u32>], point: u32) -> u32 {
    groups
        .iter()
        .enumerate()
        .filter(|(_, group)| group.contains(&point))
        .fold(0, |bits, (at, _)| bits | 1 << at)
}

/// How many texts the input sweep makes of one spelling with no group to hold: `total + 1` placements of each of the `symbols ** total` contexts of each size up to `context`, or None past `usize`.
fn sweep_size(symbols: usize, context: usize) -> Option<usize> {
    let mut size: usize = 0;
    let mut contexts: usize = 1;
    for total in 0..=context {
        size = size.checked_add(contexts.checked_mul(total + 1)?)?;
        if total < context {
            contexts = contexts.checked_mul(symbols)?;
        }
    }
    Some(size)
}

/// Appends to `out` every text that holds `word` with at most `context` symbols of `alphabet` around it and a code point of each of `groups`, in no particular order. The symbols are chosen one after another, and a choice that leaves fewer places than groups no symbol yet is in is not followed, two groups that share a code point being taken as one place, so the work is in proportion to the texts made.
fn grouped_sweep_texts(
    alphabet: &[u32],
    word: &[u32],
    context: usize,
    groups: &[Vec<u32>],
    out: &mut Vec<Vec<u32>>,
) {
    struct Sweep<'a> {
        symbols: Vec<(u32, u32)>,
        word: &'a [u32],
        apart: bool,
        out: &'a mut Vec<Vec<u32>>,
    }
    impl Sweep<'_> {
        fn choose(&mut self, around: &mut Vec<u32>, places: usize, wanted: u32) {
            let needed = if self.apart {
                wanted.count_ones() as usize
            } else {
                usize::from(wanted != 0)
            };
            if needed > places {
                return;
            }
            if places == 0 {
                for left in 0..=around.len() {
                    let mut text = Vec::with_capacity(around.len() + self.word.len());
                    text.extend_from_slice(&around[..left]);
                    text.extend_from_slice(self.word);
                    text.extend_from_slice(&around[left..]);
                    self.out.push(text);
                }
                return;
            }
            for at in 0..self.symbols.len() {
                let (symbol, held) = self.symbols[at];
                around.push(symbol);
                self.choose(around, places - 1, wanted & !held);
                around.pop();
            }
        }
    }
    let every = (0..groups.len()).fold(0u32, |bits, at| bits | 1 << at);
    let wanted = word
        .iter()
        .fold(every, |bits, point| bits & !groups_of(groups, *point));
    let mut sweep = Sweep {
        symbols: alphabet
            .iter()
            .map(|point| (*point, groups_of(groups, *point)))
            .collect(),
        word,
        apart: groups
            .iter()
            .flatten()
            .all(|point| groups_of(groups, *point).count_ones() == 1),
        out,
    };
    for total in 0..=context {
        sweep.choose(&mut Vec::with_capacity(total), total, wanted);
    }
}

/// Appends to `out` every text that holds `word` with at most `context` symbols of `alphabet` around it, in no particular order.
fn sweep_texts(alphabet: &[u32], word: &[u32], context: usize, out: &mut Vec<Vec<u32>>) {
    let mut around: Vec<usize> = Vec::with_capacity(context);
    for total in 0..=context {
        if total > 0 && alphabet.is_empty() {
            break;
        }
        around.clear();
        around.resize(total, 0);
        loop {
            for left in 0..=total {
                let mut text = Vec::with_capacity(total + word.len());
                text.extend(around[..left].iter().map(|&at| alphabet[at]));
                text.extend_from_slice(word);
                text.extend(around[left..].iter().map(|&at| alphabet[at]));
                out.push(text);
            }
            let Some(slot) = (0..total)
                .rev()
                .find(|&slot| around[slot] + 1 < alphabet.len())
            else {
                break;
            };
            around[slot] += 1;
            for later in &mut around[slot + 1..] {
                *later = 0;
            }
        }
    }
}

/// Which tables hold a join row, and so which run its pair is looked for in.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Held {
    Old,
    New,
    Both,
}

/// One letter of a prepared configuration.
#[derive(Debug)]
struct LetterScan {
    rune: u32,
    word: Option<Vec<u32>>,
    certificate: Option<Vec<u32>>,
}

/// One join row of a prepared configuration.
#[derive(Debug)]
struct RowScan {
    left: u32,
    right: u32,
    held: Held,
    left_word: Option<Vec<u32>>,
    right_word: Option<Vec<u32>>,
    inventory: Option<Vec<u32>>,
}

impl RowScan {
    fn in_old(&self) -> bool {
        self.held != Held::New
    }

    fn in_new(&self) -> bool {
        self.held != Held::Old
    }
}

/// One configuration beneath a combination, prepared: its features; where it is in the request, for one that has others beneath it too; and what it takes a change from when it shows it, one bit for each configuration that has it beneath, bit 0 for the combination itself and bit `at + 1` for the one at `at` in the combination's list.
struct Beneath {
    features: hb::Features,
    config: Option<usize>,
    takes: u32,
}

/// One configuration, prepared: its features, those beneath it, its candidates, its letters and the candidates each owns as a certificate, its witnesses and the letters that list each, and its join rows, by pair and by the left cell each side's prefixes are kept for.
struct ConfigScan {
    name: String,
    features: hb::Features,
    beneath: Vec<Beneath>,
    texts: Texts,
    letters: Vec<LetterScan>,
    owners: HashMap<u32, Vec<usize>>,
    witnesses: Texts,
    witness_owners: HashMap<u32, Vec<usize>>,
    rows: Vec<RowScan>,
    row_of: HashMap<(u32, u32), usize>,
    lefts: [HashSet<u32>; 2],
}

/// A request prepared for the scan: the interned names, each font's glyph ids as name ids, which names draw alike, the alphabet and each configuration.
pub struct Scan {
    names: Names,
    gid_names: [Vec<u32>; 2],
    alike: Vec<bool>,
    edge: u32,
    alphabet: Vec<u32>,
    configs: Vec<ConfigScan>,
}

impl Scan {
    /// Prepares `request`: interns its names and makes each configuration's candidates. A feature HarfBuzz cannot read, and a configuration with more candidates than a `u32` indexes, are errors.
    pub fn new(request: &Request) -> Result<Self, String> {
        let mut names = Names::default();
        let gid_names = [0, 1].map(|side| {
            request.glyphs[side]
                .iter()
                .map(|glyph| names.intern(glyph))
                .collect::<Vec<u32>>()
        });
        let edge = names.intern(EDGE);
        let mut configs = Vec::with_capacity(request.configs.len());
        for config in &request.configs {
            configs.push(Self::config(&mut names, request, config)?);
        }
        names.finish();
        let mut alike = vec![true; names.names.len()];
        for glyph in &request.unlike {
            alike[names.ids[glyph.as_str()] as usize] = false;
        }
        Ok(Self {
            names,
            gid_names,
            alike,
            edge,
            alphabet: request.alphabet.clone(),
            configs,
        })
    }

    fn config(
        names: &mut Names,
        request: &Request,
        config: &ConfigRequest,
    ) -> Result<ConfigScan, String> {
        let features = |on: &[String]| {
            let on: Vec<&str> = on.iter().map(String::as_str).collect();
            hb::Features::new(&on, &["kern"]).map_err(|error| format!("{}: {error}", config.config))
        };
        let within = |some: &[String], all: &[String]| {
            some.len() < all.len() && some.iter().all(|feature| all.contains(feature))
        };
        let beneath = config
            .beneath
            .iter()
            .map(|on| {
                let above = config.beneath.iter().enumerate();
                let takes = above
                    .filter(|(_, other)| within(on, other))
                    .fold(1, |bits, (at, _)| bits | 2 << at);
                Ok(Beneath {
                    features: features(on)?,
                    config: request
                        .configs
                        .iter()
                        .position(|other| other.features == *on && !other.beneath.is_empty()),
                    takes,
                })
            })
            .collect::<Result<Vec<_>, String>>()?;
        let features = features(&config.features)?;
        let context = sweep_context(request.context, config.groups.len());
        let sweep = sweep_size(request.alphabet.len(), context);
        let mut candidates: Vec<Vec<u32>> = config.extra_texts.clone();
        for letter in &config.letters {
            candidates.extend(letter.certificates.iter().cloned());
            if let Some(word) = &letter.word {
                if sweep.is_none_or(|size| size > u32::MAX as usize) {
                    return Err(format!(
                        "{}: the sweep of {} symbols of context over {} symbols is too large to index",
                        config.config,
                        context,
                        request.alphabet.len()
                    ));
                }
                if config.groups.is_empty() {
                    sweep_texts(&request.alphabet, word, context, &mut candidates);
                } else {
                    grouped_sweep_texts(
                        &request.alphabet,
                        word,
                        context,
                        &config.groups,
                        &mut candidates,
                    );
                }
            }
        }
        candidates.sort_unstable_by(|left, right| text_order(left, right));
        candidates.dedup();
        if u32::try_from(candidates.len()).is_err() {
            return Err(format!(
                "{}: {} candidates are too many to index",
                config.config,
                candidates.len()
            ));
        }
        let texts = Texts::from_sorted(&candidates);
        drop(candidates);
        let mut witnessed: Vec<Vec<u32>> = config
            .letters
            .iter()
            .flat_map(|letter| letter.witnesses.iter().cloned())
            .collect();
        witnessed.sort_unstable_by(|left, right| text_order(left, right));
        witnessed.dedup();
        if u32::try_from(witnessed.len()).is_err() {
            return Err(format!(
                "{}: {} witnesses are too many to index",
                config.config,
                witnessed.len()
            ));
        }
        let witnesses = Texts::from_sorted(&witnessed);
        drop(witnessed);
        let mut owners: HashMap<u32, Vec<usize>> = HashMap::default();
        let mut witness_owners: HashMap<u32, Vec<usize>> = HashMap::default();
        let mut letters = Vec::with_capacity(config.letters.len());
        for (at, letter) in config.letters.iter().enumerate() {
            for certificate in &letter.certificates {
                let index = texts
                    .index_of(certificate)
                    .expect("every certificate is a candidate");
                owners.entry(index).or_default().push(at);
            }
            for witness in &letter.witnesses {
                let index = witnesses
                    .index_of(witness)
                    .expect("every letter's witness is a witness");
                witness_owners.entry(index).or_default().push(at);
            }
            letters.push(LetterScan {
                rune: names.intern(&letter.rune),
                word: letter.word.clone(),
                certificate: letter
                    .certificates
                    .iter()
                    .min_by(|left, right| text_order(left, right))
                    .cloned(),
            });
        }
        let mut rows = Vec::with_capacity(config.joins.len());
        let mut row_of: HashMap<(u32, u32), usize> = HashMap::default();
        let mut lefts: [HashSet<u32>; 2] = Default::default();
        for (at, row) in config.joins.iter().enumerate() {
            let held = match (row.old, row.new) {
                (true, true) => Held::Both,
                (true, false) => Held::Old,
                _ => Held::New,
            };
            let scanned = RowScan {
                left: names.intern(&row.left),
                right: names.intern(&row.right),
                held,
                left_word: row.left_word.clone(),
                right_word: row.right_word.clone(),
                inventory: row.inventory.clone(),
            };
            if scanned.in_old() {
                lefts[0].insert(scanned.left);
            }
            if scanned.in_new() {
                lefts[1].insert(scanned.left);
            }
            row_of.insert((scanned.left, scanned.right), at);
            rows.push(scanned);
        }
        Ok(ConfigScan {
            name: config.config.clone(),
            features,
            beneath,
            texts,
            letters,
            owners,
            witnesses,
            witness_owners,
            rows,
            row_of,
            lefts,
        })
    }
}

/// What shapes a text in one font under one configuration's features, leaving its slots in `out`: a pair of [`hb::Shaper`]s in the binary, a stand-in in the tests.
pub trait Shape {
    fn shape(
        &mut self,
        side: usize,
        features: &hb::Features,
        text: &[u32],
        out: &mut Vec<Glyph>,
    ) -> Result<(), String>;
}

/// The two fonts' shapers one worker opens, here and in the corpus build's scan (`review_units.rs`).
pub(crate) struct FontPair {
    shapers: [hb::Shaper; 2],
}

impl FontPair {
    /// Opens a shaper over each font at HarfBuzz's default cluster level.
    pub(crate) fn open(before: &Path, after: &Path) -> Result<Self, String> {
        Ok(Self {
            shapers: [
                hb::Shaper::open(before, ClusterLevel::MonotoneGraphemes)?,
                hb::Shaper::open(after, ClusterLevel::MonotoneGraphemes)?,
            ],
        })
    }
}

impl Shape for FontPair {
    fn shape(
        &mut self,
        side: usize,
        features: &hb::Features,
        text: &[u32],
        out: &mut Vec<Glyph>,
    ) -> Result<(), String> {
        self.shapers[side].shape(text, features, out)
    }
}

/// What a shaped glyph is refused for, here and in the corpus build's runs (`review_ink.rs`): a nonzero y advance, a cluster below `last`, the one before it, and a glyph id outside an order of `glyphs` names.
pub(crate) fn glyph_fault(glyph: &Glyph, last: Option<u32>, glyphs: usize) -> Option<String> {
    if glyph.y_advance != 0 {
        Some(format!("glyph id {} has a nonzero y advance", glyph.id))
    } else if last.is_some_and(|last| glyph.cluster < last) {
        Some(format!("cluster {} follows a greater one", glyph.cluster))
    } else if glyph.id as usize >= glyphs {
        Some(format!(
            "glyph id {} is outside the font's glyph order",
            glyph.id
        ))
    } else {
        None
    }
}

/// One shaped run: its glyphs' name ids, their clusters, and each glyph's (x offset, y offset, x advance).
#[derive(Debug, Default)]
struct Run {
    names: Vec<u32>,
    clusters: Vec<u32>,
    positions: Vec<(i32, i32, i32)>,
}

impl Run {
    /// The code point position just past the cluster of the glyph at `index`: the next greater cluster, or the text's length.
    fn cluster_end(&self, index: usize, length: usize) -> usize {
        let cluster = self.clusters[index];
        self.clusters[index + 1..]
            .iter()
            .find(|&&value| value != cluster)
            .map_or(length, |&value| value as usize)
    }
}

/// One worker's shaper and scratch buffers.
struct Worker<S> {
    shaper: S,
    glyphs: Vec<Glyph>,
    runs: [Run; 2],
}

const SIDE_NAMES: [&str; 2] = ["before", "after"];

impl<S: Shape> Worker<S> {
    fn new(shaper: S) -> Self {
        Self {
            shaper,
            glyphs: Vec::new(),
            runs: Default::default(),
        }
    }

    /// Shapes `text` in both fonts under the configuration's features, refusing a glyph [`glyph_fault`] faults.
    fn shape(&mut self, scan: &Scan, config: &ConfigScan, text: &[u32]) -> Result<(), String> {
        self.shape_under(scan, config, &config.features, text)
    }

    /// [`Worker::shape`] under `features`, the configuration's own or those of one beneath it.
    fn shape_under(
        &mut self,
        scan: &Scan,
        config: &ConfigScan,
        features: &hb::Features,
        text: &[u32],
    ) -> Result<(), String> {
        for side in 0..2 {
            self.shaper
                .shape(side, features, text, &mut self.glyphs)
                .map_err(|error| {
                    format!(
                        "{}: shaping {} in the {} font: {error}",
                        config.name,
                        spelled(text),
                        SIDE_NAMES[side]
                    )
                })?;
            let run = &mut self.runs[side];
            run.names.clear();
            run.clusters.clear();
            run.positions.clear();
            let order = &scan.gid_names[side];
            for glyph in &self.glyphs {
                if let Some(fault) = glyph_fault(glyph, run.clusters.last().copied(), order.len()) {
                    return Err(format!(
                        "{}: shaping {} in the {} font: {fault}",
                        config.name,
                        spelled(text),
                        SIDE_NAMES[side]
                    ));
                }
                run.names.push(order[glyph.id as usize]);
                run.clusters.push(glyph.cluster);
                run.positions
                    .push((glyph.x_offset, glyph.y_offset, glyph.x_advance));
            }
        }
        Ok(())
    }
}

/// Each code point position that starts a cluster of `clusters`, with the cluster's first glyph and how many code points it covers, in position order; the clusters never decrease.
fn cluster_starts(clusters: &[u32], length: usize, out: &mut Vec<(u32, usize, usize)>) {
    out.clear();
    let mut index = 0;
    while index < clusters.len() {
        let cluster = clusters[index];
        let mut next = index + 1;
        while next < clusters.len() && clusters[next] == cluster {
            next += 1;
        }
        let following = clusters.get(next).map_or(length, |&value| value as usize);
        out.push((cluster, index, following.saturating_sub(cluster as usize)));
        index = next;
    }
}

/// A cell change: its rune's base label, and the old and the new glyph.
#[derive(Clone, Copy, Debug, Hash, PartialEq, Eq)]
struct Cell {
    rune: u32,
    old: u32,
    new: u32,
}

/// One cell change's finds: the length of its shortest candidates, those candidates' indices in candidate order, and the left glyph pairs it was seen after.
#[derive(Debug)]
struct CellFinds {
    cell: Cell,
    length: usize,
    texts: Vec<u32>,
    lefts: HashSet<(u32, u32)>,
}

/// Cell changes in the order first met, each with its shortest candidates and the left glyphs it is seen after.
#[derive(Debug, Default)]
struct CellTable {
    cells: Vec<CellFinds>,
    at: HashMap<Cell, usize>,
}

impl CellTable {
    fn offer(&mut self, cell: Cell, index: u32, length: usize, lefts: (u32, u32)) {
        let at = *self.at.entry(cell).or_insert_with(|| {
            self.cells.push(CellFinds {
                cell,
                length,
                texts: Vec::new(),
                lefts: HashSet::default(),
            });
            self.cells.len() - 1
        });
        let finds = &mut self.cells[at];
        if length < finds.length {
            finds.length = length;
            finds.texts.clear();
        }
        if length == finds.length && finds.texts.last() != Some(&index) {
            finds.texts.push(index);
        }
        finds.lefts.insert(lefts);
    }

    /// Merges the finds of a later run of the same candidates into these, as one scan over both runs in order would have found them.
    fn absorb(&mut self, later: Self) {
        for finds in later.cells {
            match self.at.get(&finds.cell) {
                Some(&at) => {
                    let known = &mut self.cells[at];
                    if finds.length < known.length {
                        known.length = finds.length;
                        known.texts = finds.texts;
                    } else if finds.length == known.length {
                        known.texts.extend(finds.texts);
                    }
                    known.lefts.extend(finds.lefts);
                }
                None => {
                    self.at.insert(finds.cell, self.cells.len());
                    self.cells.push(finds);
                }
            }
        }
    }
}

/// What a combination's candidates show that is a smaller combination's own, for that one's answer: its cell changes, and the first candidate for each of its join rows, a row by its place in the combination's own list.
#[derive(Debug, Default)]
struct Given {
    cells: CellTable,
    rows: BTreeMap<usize, u32>,
}

/// What the main scan keeps of a run of one configuration's candidates, or of all of them once merged ([`Finds::absorb`]): the cell changes in the order first met, the substituted base labels, each letter's first quiet certificate, first quiet text and first unattributed text, each side's least prefix by left cell, each join row's first candidate, and what goes to smaller combinations, by their place in the request.
#[derive(Debug)]
struct Finds {
    cells: CellTable,
    substituted: HashSet<u32>,
    quiet_certificate: Vec<Option<u32>>,
    quiet: Vec<Option<u32>>,
    unattributed: Vec<Option<u32>>,
    prefixes: [HashMap<u32, Vec<u32>>; 2],
    seen: Vec<Option<u32>>,
    given: BTreeMap<usize, Given>,
}

impl Finds {
    fn new(config: &ConfigScan) -> Self {
        Self {
            cells: CellTable::default(),
            substituted: HashSet::default(),
            quiet_certificate: vec![None; config.letters.len()],
            quiet: vec![None; config.letters.len()],
            unattributed: vec![None; config.letters.len()],
            prefixes: Default::default(),
            seen: vec![None; config.rows.len()],
            given: BTreeMap::new(),
        }
    }

    fn offer_prefix(&mut self, side: usize, left: u32, prefix: &[u32]) {
        match self.prefixes[side].get_mut(&left) {
            Some(known) => {
                if text_order(prefix, known).is_lt() {
                    known.clear();
                    known.extend_from_slice(prefix);
                }
            }
            None => {
                self.prefixes[side].insert(left, prefix.to_vec());
            }
        }
    }

    /// Merges the finds of a later run of the same configuration's candidates into these, as one scan over both runs in order would have found them.
    fn absorb(&mut self, later: Self) {
        self.cells.absorb(later.cells);
        for (config, given) in later.given {
            let known = self.given.entry(config).or_default();
            known.cells.absorb(given.cells);
            for (row, index) in given.rows {
                known.rows.entry(row).or_insert(index);
            }
        }
        self.substituted.extend(later.substituted);
        for (mine, theirs) in [
            (&mut self.quiet_certificate, later.quiet_certificate),
            (&mut self.quiet, later.quiet),
            (&mut self.unattributed, later.unattributed),
            (&mut self.seen, later.seen),
        ] {
            for (slot, found) in mine.iter_mut().zip(theirs) {
                if slot.is_none() {
                    *slot = found;
                }
            }
        }
        for (side, prefixes) in later.prefixes.into_iter().enumerate() {
            for (left, prefix) in prefixes {
                self.offer_prefix(side, left, &prefix);
            }
        }
    }
}

/// Calls `found` with each substitution of a text's two runs, whose glyph names differ, in position order: each code point position that starts a cluster in both runs where the two clusters' first glyphs differ or cover different spans, as the position, its cell change and the (before, after) left glyph pair it is seen after. `starts` is scratch.
fn substitutions(
    scan: &Scan,
    runs: &[Run; 2],
    length: usize,
    starts: &mut [Vec<(u32, usize, usize)>; 2],
    mut found: impl FnMut(u32, Cell, (u32, u32)),
) {
    let [before, after] = runs;
    cluster_starts(&before.clusters, length, &mut starts[0]);
    cluster_starts(&after.clusters, length, &mut starts[1]);
    let (mut at_before, mut at_after) = (0, 0);
    while at_before < starts[0].len() && at_after < starts[1].len() {
        let (position_before, glyph_before, span_before) = starts[0][at_before];
        let (position_after, glyph_after, span_after) = starts[1][at_after];
        if position_before < position_after {
            at_before += 1;
            continue;
        }
        if position_after < position_before {
            at_after += 1;
            continue;
        }
        at_before += 1;
        at_after += 1;
        let old = before.names[glyph_before];
        let new = after.names[glyph_after];
        if old == new && span_before == span_after {
            continue;
        }
        let rune = scan.names.base[if span_after >= span_before { new } else { old } as usize];
        let left_before = glyph_before
            .checked_sub(1)
            .map_or(scan.edge, |left| before.names[left]);
        let left_after = glyph_after
            .checked_sub(1)
            .map_or(scan.edge, |left| after.names[left]);
        found(
            position_before,
            Cell { rune, old, new },
            (left_before, left_after),
        );
    }
}

/// Whether two runs with equal glyph names draw alike: their placements are equal and every glyph draws alike.
fn draws_alike(scan: &Scan, runs: &[Run; 2]) -> bool {
    let [before, after] = runs;
    before.positions == after.positions
        && before.names.iter().all(|&name| scan.alike[name as usize])
}

/// The code point positions where a run has `pair` as two adjacent glyphs, each its left glyph's cluster.
fn pair_places<'r>(
    names: &'r [u32],
    clusters: &'r [u32],
    pair: (u32, u32),
) -> impl Iterator<Item = u32> + 'r {
    names
        .windows(2)
        .zip(clusters)
        .filter(move |(adjacent, _)| (adjacent[0], adjacent[1]) == pair)
        .map(|(_, cluster)| *cluster)
}

/// The places where a text's two runs show a join row: where the before run has its pair for a row only the old table holds, the after run for one only the new table holds, and both runs for one both hold.
fn row_places(row: &RowScan, runs: [(&[u32], &[u32]); 2]) -> Vec<u32> {
    let pair = (row.left, row.right);
    let [before, after] = runs;
    match row.held {
        Held::Old => pair_places(before.0, before.1, pair).collect(),
        Held::New => pair_places(after.0, after.1, pair).collect(),
        Held::Both => pair_places(before.0, before.1, pair)
            .filter(|place| pair_places(after.0, after.1, pair).any(|other| other == *place))
            .collect(),
    }
}

/// What a combination's text shows, each at its place: its cell changes, with the left glyph pair each is seen after, and its join rows. Each has the configurations it can still be the own change of, in [`Beneath`]'s bits.
#[derive(Debug, Default)]
struct Shown {
    cells: Vec<(u32, Cell, (u32, u32), u32)>,
    rows: Vec<(u32, usize, u32)>,
}

/// Leaves of `shown`, what `text` shows under a combination, what is the combination's own or that of a combination beneath it, with the bits of those it is the own change of, as the module doc's **Combinations** paragraph says. The worker's runs are those of the last configuration shaped.
fn owned<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    text: &[u32],
    worker: &mut Worker<S>,
    starts: &mut [Vec<(u32, usize, usize)>; 2],
    shown: &mut Shown,
) -> Result<(), String> {
    let receivers = config
        .beneath
        .iter()
        .enumerate()
        .filter(|(_, beneath)| beneath.config.is_some())
        .fold(1, |bits, (at, _)| bits | 2u32 << at);
    let bits = shown
        .cells
        .iter_mut()
        .map(|(.., bits)| bits)
        .chain(shown.rows.iter_mut().map(|(.., bits)| bits));
    for bits in bits {
        *bits = receivers;
    }
    for (at, beneath) in config.beneath.iter().enumerate() {
        let own = 2u32 << at;
        let asked = own | beneath.takes;
        if !shown.cells.iter().any(|(.., bits)| bits & asked != 0)
            && !shown.rows.iter().any(|(.., bits)| bits & asked != 0)
        {
            continue;
        }
        worker.shape_under(scan, config, &beneath.features, text)?;
        let [before, after] = &worker.runs;
        let mut cells: Vec<(u32, Cell)> = Vec::new();
        if !shown.cells.is_empty() && before.names != after.names {
            substitutions(scan, &worker.runs, text.len(), starts, |place, cell, _| {
                cells.push((place, cell));
            });
        }
        let left = |bits: &mut u32, too: bool| {
            *bits &= if too { !beneath.takes } else { !own };
            *bits != 0
        };
        shown
            .cells
            .retain_mut(|(place, cell, _, bits)| left(bits, cells.contains(&(*place, *cell))));
        let runs = [before, after].map(|run| (run.names.as_slice(), run.clusters.as_slice()));
        shown.rows.retain_mut(|(place, row, bits)| {
            left(bits, row_places(&config.rows[*row], runs).contains(place))
        });
    }
    Ok(())
}

/// The places in the request of the combinations beneath a configuration that `bits` names ([`Beneath`]).
fn receivers(config: &ConfigScan, bits: u32) -> impl Iterator<Item = usize> {
    config
        .beneath
        .iter()
        .enumerate()
        .filter(move |(at, _)| bits & 2 << at != 0)
        .filter_map(|(_, beneath)| beneath.config)
}

/// The main scan over the candidates `start..end` of one configuration.
fn scan_texts<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    start: u32,
    end: u32,
    worker: &mut Worker<S>,
) -> Result<Finds, String> {
    let mut finds = Finds::new(config);
    let mut starts: [Vec<(u32, usize, usize)>; 2] = Default::default();
    let mut touched: Vec<(usize, bool, bool)> = Vec::new();
    for index in start..end {
        let text = config.texts.get(index);
        worker.shape(scan, config, text)?;
        if !config.beneath.is_empty() {
            scan_combined(scan, config, index, worker, &mut starts, &mut finds)?;
            continue;
        }
        let [before, after] = &worker.runs;
        if before.names != after.names {
            substitutions(
                scan,
                &worker.runs,
                text.len(),
                &mut starts,
                |_, cell, lefts| {
                    finds.cells.offer(cell, index, text.len(), lefts);
                    finds.substituted.insert(scan.names.base[cell.old as usize]);
                    finds.substituted.insert(scan.names.base[cell.new as usize]);
                },
            );
        } else if draws_alike(scan, &worker.runs) {
            for &letter in config.owners.get(&index).map_or(&[][..], Vec::as_slice) {
                finds.quiet_certificate[letter].get_or_insert(index);
            }
            for (letter, scanned) in config.letters.iter().enumerate() {
                if let Some(word) = &scanned.word
                    && finds.quiet[letter].is_none()
                    && holds_word(text, word)
                {
                    finds.quiet[letter] = Some(index);
                }
            }
        } else {
            for (letter, scanned) in config.letters.iter().enumerate() {
                if let Some(word) = &scanned.word
                    && finds.unattributed[letter].is_none()
                    && holds_word(text, word)
                {
                    finds.unattributed[letter] = Some(index);
                }
            }
        }
        if config.rows.is_empty() {
            continue;
        }
        for (side, run) in worker.runs.iter().enumerate() {
            for (at, name) in run.names.iter().enumerate() {
                if config.lefts[side].contains(name) {
                    let end = run.cluster_end(at, text.len());
                    finds.offer_prefix(side, *name, &text[..end]);
                }
            }
        }
        touched.clear();
        for (side, run) in worker.runs.iter().enumerate() {
            for adjacent in run.names.windows(2) {
                let Some(&row) = config.row_of.get(&(adjacent[0], adjacent[1])) else {
                    continue;
                };
                let at = match touched.iter().position(|(known, _, _)| *known == row) {
                    Some(at) => at,
                    None => {
                        touched.push((row, false, false));
                        touched.len() - 1
                    }
                };
                if side == 0 {
                    touched[at].1 = true;
                } else {
                    touched[at].2 = true;
                }
            }
        }
        for &(row, in_before, in_after) in &touched {
            let seen = match config.rows[row].held {
                Held::Old => in_before,
                Held::New => in_after,
                Held::Both => in_before && in_after,
            };
            if seen {
                finds.seen[row].get_or_insert(index);
            }
        }
    }
    Ok(finds)
}

/// The main scan of one candidate of a combination, whose runs the worker holds.
fn scan_combined<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    index: u32,
    worker: &mut Worker<S>,
    starts: &mut [Vec<(u32, usize, usize)>; 2],
    finds: &mut Finds,
) -> Result<(), String> {
    let text = config.texts.get(index);
    let mut shown = Shown::default();
    if worker.runs[0].names != worker.runs[1].names {
        substitutions(
            scan,
            &worker.runs,
            text.len(),
            starts,
            |place, cell, lefts| shown.cells.push((place, cell, lefts, 0)),
        );
    }
    if !config.rows.is_empty() {
        for (side, run) in worker.runs.iter().enumerate() {
            for (at, name) in run.names.iter().enumerate() {
                if config.lefts[side].contains(name) {
                    let end = run.cluster_end(at, text.len());
                    finds.offer_prefix(side, *name, &text[..end]);
                }
            }
        }
        let runs = [0, 1].map(|side| {
            let run = &worker.runs[side];
            (run.names.as_slice(), run.clusters.as_slice())
        });
        let mut touched: Vec<usize> = runs
            .iter()
            .flat_map(|(names, _)| names.windows(2))
            .filter_map(|adjacent| config.row_of.get(&(adjacent[0], adjacent[1])).copied())
            .collect();
        touched.sort_unstable();
        touched.dedup();
        for row in touched {
            shown.rows.extend(
                row_places(&config.rows[row], runs)
                    .into_iter()
                    .map(|place| (place, row, 0)),
            );
        }
    }
    owned(scan, config, text, worker, starts, &mut shown)?;
    for (_, cell, lefts, bits) in shown.cells {
        if bits & 1 != 0 {
            finds.cells.offer(cell, index, text.len(), lefts);
            finds.substituted.insert(scan.names.base[cell.old as usize]);
            finds.substituted.insert(scan.names.base[cell.new as usize]);
        }
        for smaller in receivers(config, bits) {
            let given = finds.given.entry(smaller).or_default();
            given.cells.offer(cell, index, text.len(), lefts);
        }
    }
    for (_, row, bits) in shown.rows {
        if bits & 1 != 0 {
            finds.seen[row].get_or_insert(index);
        }
        for smaller in receivers(config, bits) {
            let given = finds.given.entry(smaller).or_default();
            given.rows.entry(row).or_insert(index);
        }
    }
    Ok(())
}

/// Cell changes, each once with its first witness, in the order first met.
type FirstWitnesses = Vec<(Cell, u32)>;

/// What the witnesses' scan keeps of a run of one configuration's witnesses, or of all of them once merged ([`WitnessFinds::absorb`]): each cell change a witness shows with its first witness, in the order first met, each letter's first quiet witness, and the cell changes that are smaller combinations' own, by their place in the request.
#[derive(Debug)]
struct WitnessFinds {
    cells: FirstWitnesses,
    met: HashSet<Cell>,
    quiet: Vec<Option<u32>>,
    given: BTreeMap<usize, FirstWitnesses>,
}

impl WitnessFinds {
    fn new(config: &ConfigScan) -> Self {
        Self {
            cells: Vec::new(),
            met: HashSet::default(),
            quiet: vec![None; config.letters.len()],
            given: BTreeMap::new(),
        }
    }

    fn offer(&mut self, cell: Cell, index: u32) {
        if self.met.insert(cell) {
            self.cells.push((cell, index));
        }
    }

    fn give(&mut self, config: usize, cell: Cell, index: u32) {
        let given = self.given.entry(config).or_default();
        if given.iter().all(|(known, _)| *known != cell) {
            given.push((cell, index));
        }
    }

    /// Merges the finds of a later run of the same configuration's witnesses into these, as one scan over both runs in order would have found them.
    fn absorb(&mut self, later: Self) {
        for (cell, index) in later.cells {
            self.offer(cell, index);
        }
        for (config, given) in later.given {
            for (cell, index) in given {
                self.give(config, cell, index);
            }
        }
        for (slot, found) in self.quiet.iter_mut().zip(later.quiet) {
            if slot.is_none() {
                *slot = found;
            }
        }
    }
}

/// The witnesses' scan over the witnesses `start..end` of one configuration.
fn scan_witnesses<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    start: u32,
    end: u32,
    worker: &mut Worker<S>,
) -> Result<WitnessFinds, String> {
    let mut finds = WitnessFinds::new(config);
    let mut starts: [Vec<(u32, usize, usize)>; 2] = Default::default();
    for index in start..end {
        let text = config.witnesses.get(index);
        worker.shape(scan, config, text)?;
        let [before, after] = &worker.runs;
        if before.names != after.names {
            let mut shown = Shown::default();
            substitutions(
                scan,
                &worker.runs,
                text.len(),
                &mut starts,
                |place, cell, lefts| shown.cells.push((place, cell, lefts, 0)),
            );
            owned(scan, config, text, worker, &mut starts, &mut shown)?;
            for (_, cell, _, bits) in shown.cells {
                if bits & 1 != 0 {
                    finds.offer(cell, index);
                }
                for smaller in receivers(config, bits) {
                    finds.give(smaller, cell, index);
                }
            }
        } else if !draws_alike(scan, &worker.runs) {
            for &letter in config
                .witness_owners
                .get(&index)
                .map_or(&[][..], Vec::as_slice)
            {
                finds.quiet[letter].get_or_insert(index);
            }
        }
    }
    Ok(finds)
}

/// Where a join row's text came from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Source {
    Candidate,
    Inventory,
    Extended,
    Search,
}

/// What the join search found for one row: its text, or none, and where it came from.
type RowFound = (Option<Vec<u32>>, Source);

/// What the join search found for one group of rows: each row's text and where it came from, in the group's order, and every text it shaped to test whether a row holds it, each once.
#[derive(Debug)]
struct GroupFinds {
    rows: Vec<RowFound>,
    shaped: Vec<Vec<u32>>,
}

/// A run's glyph names and their clusters.
type Named = (Vec<u32>, Vec<u32>);

/// The runs of each text a group's search shaped, before and after, under the configuration and then under each one beneath it that a row has needed, so a text two rows of the group try is shaped once.
type Shaped = HashMap<Vec<u32>, Vec<[Named; 2]>>;

/// Whether `text`'s runs hold the row's pair where its tables hold the row, and under a combination in a place where no configuration beneath it shows the row, shaping the text the first time the group tries it.
fn row_holds<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    row: &RowScan,
    text: &[u32],
    worker: &mut Worker<S>,
    shaped: &mut Shaped,
) -> Result<bool, String> {
    let named = |worker: &Worker<S>| {
        [0, 1].map(|side| {
            let run = &worker.runs[side];
            (run.names.clone(), run.clusters.clone())
        })
    };
    if !shaped.contains_key(text) {
        worker.shape(scan, config, text)?;
        shaped.insert(text.to_vec(), vec![named(worker)]);
    }
    let known = shaped.get_mut(text).expect("a text just shaped");
    let places = |runs: &[Named; 2]| {
        let [before, after] = runs;
        row_places(row, [(&before.0, &before.1), (&after.0, &after.1)])
    };
    if config.beneath.is_empty() {
        let [before, after] = &known[0];
        let pair = [row.left, row.right];
        let holds = |run: &Named| run.0.windows(2).any(|adjacent| adjacent == pair);
        return Ok((!row.in_old() || holds(before)) && (!row.in_new() || holds(after)));
    }
    let mut own = places(&known[0]);
    for (at, beneath) in config.beneath.iter().enumerate() {
        if own.is_empty() {
            break;
        }
        if known.len() == at + 1 {
            worker.shape_under(scan, config, &beneath.features, text)?;
            known.push(named(worker));
        }
        let shown = places(&known[at + 1]);
        own.retain(|place| !shown.contains(place));
    }
    Ok(!own.is_empty())
}

/// The extended texts of a row: each of its left cell's prefixes on the sides whose table holds it, followed by its right cell's spelling and nothing or one alphabet symbol, each once, in candidate order.
fn extended_texts(scan: &Scan, row: &RowScan, finds: &Finds) -> Vec<Vec<u32>> {
    let Some(right) = &row.right_word else {
        return Vec::new();
    };
    let mut starts: Vec<&[u32]> = Vec::new();
    for (side, holds) in [(0, row.in_old()), (1, row.in_new())] {
        if let Some(prefix) = finds.prefixes[side].get(&row.left)
            && holds
            && !starts.contains(&prefix.as_slice())
        {
            starts.push(prefix);
        }
    }
    let mut texts: Vec<Vec<u32>> = Vec::new();
    for start in starts {
        for token in std::iter::once(None).chain(scan.alphabet.iter().map(Some)) {
            let mut text = Vec::with_capacity(start.len() + right.len() + 1);
            text.extend_from_slice(start);
            text.extend_from_slice(right);
            text.extend(token);
            texts.push(text);
        }
    }
    texts.sort_unstable_by(|left, right| text_order(left, right));
    texts.dedup();
    texts
}

/// The join search over one group of rows, in order.
fn search_group<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    rows: &[usize],
    finds: &Finds,
    worker: &mut Worker<S>,
) -> Result<GroupFinds, String> {
    let mut shaped = Shaped::default();
    let mut found_rows = Vec::with_capacity(rows.len());
    for &row in rows {
        found_rows.push(search_row(scan, config, row, finds, worker, &mut shaped)?);
    }
    Ok(GroupFinds {
        rows: found_rows,
        shaped: shaped.into_keys().collect(),
    })
}

/// The join search over one row.
fn search_row<S: Shape>(
    scan: &Scan,
    config: &ConfigScan,
    row_index: usize,
    finds: &Finds,
    worker: &mut Worker<S>,
    shaped: &mut Shaped,
) -> Result<RowFound, String> {
    let row = &config.rows[row_index];
    let mut found: Option<Vec<u32>> =
        finds.seen[row_index].map(|index| config.texts.get(index).to_vec());
    let mut source = Source::Candidate;
    let inventory: Vec<Vec<u32>> = row.inventory.iter().cloned().collect();
    let extended = extended_texts(scan, row, finds);
    for (texts, origin) in [
        (&inventory, Source::Inventory),
        (&extended, Source::Extended),
    ] {
        for candidate in texts {
            if found
                .as_ref()
                .is_some_and(|known| text_order(candidate, known).is_ge())
            {
                break;
            }
            if row_holds(scan, config, row, candidate, worker, shaped)? {
                found = Some(candidate.clone());
                source = origin;
                break;
            }
        }
    }
    if let (Some(left), Some(right)) = (&row.left_word, &row.right_word) {
        let shorter_than = found.as_ref().map(Vec::len);
        let core: Vec<u32> = left.iter().chain(right).copied().collect();
        let alphabet = &scan.alphabet;
        let before = alphabet.iter().map(|&token| (Some(token), None));
        let after = alphabet.iter().map(|&token| (None, Some(token)));
        let around = alphabet
            .iter()
            .flat_map(|&first| alphabet.iter().map(move |&last| (Some(first), Some(last))));
        let mut text: Vec<u32> = Vec::with_capacity(core.len() + 2);
        for (first, last) in std::iter::once((None, None))
            .chain(before)
            .chain(after)
            .chain(around)
        {
            text.clear();
            text.extend(first);
            text.extend_from_slice(&core);
            text.extend(last);
            if shorter_than.is_some_and(|bound| text.len() >= bound) {
                break;
            }
            if row_holds(scan, config, row, &text, worker, shaped)? {
                found = Some(text.clone());
                source = Source::Search;
                break;
            }
        }
    }
    Ok((found, source))
}

/// One worker's results with their items' positions, or its failure with its item's position.
type Claimed<T> = Result<Vec<(usize, T)>, (usize, String)>;

/// Runs `answer` on every item of `work` with at most `workers` threads, each with the state `open` makes for it at its first item, and returns the results in list order. Items are claimed in list order and a claimed item runs to its end; the first failure stops further claims, and the failure returned is the one at the earliest position, before which every item has run, so the result is the same at any width.
fn claim<W: Sync, T: Send, S>(
    work: &[W],
    workers: usize,
    open: &(impl Fn() -> Result<S, String> + Sync),
    answer: &(impl Fn(&mut S, &W) -> Result<T, String> + Sync),
) -> Result<Vec<T>, String> {
    let next = AtomicUsize::new(0);
    let stop = AtomicBool::new(false);
    let workers = workers.min(work.len()).max(1);
    let outcomes: Vec<Claimed<T>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..workers)
            .map(|_| {
                scope.spawn(|| {
                    let mut state: Option<S> = None;
                    let mut mine: Vec<(usize, T)> = Vec::new();
                    while !stop.load(Ordering::Relaxed) {
                        let position = next.fetch_add(1, Ordering::Relaxed);
                        let Some(item) = work.get(position) else {
                            break;
                        };
                        let opened = match state.take() {
                            Some(opened) => Ok(opened),
                            None => open(),
                        };
                        let result = opened.and_then(|mut opened| {
                            let found = answer(&mut opened, item);
                            state = Some(opened);
                            found
                        });
                        match result {
                            Ok(found) => mine.push((position, found)),
                            Err(error) => {
                                stop.store(true, Ordering::Relaxed);
                                return Err((position, error));
                            }
                        }
                    }
                    Ok(mine)
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|handle| {
                handle
                    .join()
                    .unwrap_or_else(|panic| std::panic::resume_unwind(panic))
            })
            .collect()
    });
    let mut placed: Vec<Option<T>> = (0..work.len()).map(|_| None).collect();
    let mut failure: Option<(usize, String)> = None;
    for outcome in outcomes {
        match outcome {
            Ok(found) => {
                for (position, one) in found {
                    placed[position] = Some(one);
                }
            }
            Err((position, error)) => {
                if failure
                    .as_ref()
                    .is_none_or(|(earliest, _)| position < *earliest)
                {
                    failure = Some((position, error));
                }
            }
        }
    }
    if let Some((_, error)) = failure {
        return Err(error);
    }
    Ok(placed
        .into_iter()
        .map(|one| one.expect("a run with no failure answered every item"))
        .collect())
}

/// One cell change of an answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CellAnswer {
    pub rune: String,
    pub old: String,
    pub new: String,
    pub length: usize,
    pub texts: Vec<Vec<u32>>,
    pub lefts: Vec<(String, String)>,
}

/// One letter's quiet record of an answer: its unattributed text, quiet certificate, quiet text and least certificate, each a text or none.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct QuietAnswer {
    pub rune: String,
    pub unattributed: Option<Vec<u32>>,
    pub quiet_certificate: Option<Vec<u32>>,
    pub quiet: Option<Vec<u32>>,
    pub certificate: Option<Vec<u32>>,
}

/// One join row's text of an answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JoinAnswer {
    pub text: Option<Vec<u32>>,
    pub source: Source,
}

/// One cell change a configuration's witnesses show, with its first witness.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WitnessCellAnswer {
    pub rune: String,
    pub old: String,
    pub new: String,
    pub text: Vec<u32>,
}

/// One letter's first quiet witness.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WitnessQuietAnswer {
    pub rune: String,
    pub text: Vec<u32>,
}

/// One configuration of an answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfigAnswer {
    pub config: String,
    pub texts: usize,
    pub substitutions: Vec<CellAnswer>,
    pub quiet: Vec<QuietAnswer>,
    pub joins: Vec<JoinAnswer>,
    pub witness_cells: Vec<WitnessCellAnswer>,
    pub witness_quiet: Vec<WitnessQuietAnswer>,
}

/// One item of the main scan or of the witnesses' scan: a configuration and a run of its candidates or of its witnesses.
struct TextsItem {
    config: usize,
    start: u32,
    end: u32,
}

/// Scans every configuration of `scan` with at most `workers` threads, each shaping through what `open` makes for it, and returns each configuration's answer.
pub fn run<S: Shape>(
    scan: &Scan,
    workers: usize,
    open: &(impl Fn() -> Result<S, String> + Sync),
) -> Result<Vec<ConfigAnswer>, String> {
    run_chunked(scan, workers, CHUNK_TEXTS, open)
}

/// Each configuration's texts, as `texts` gives them, in runs of `chunk`, in configuration order and text order.
fn texts_items(scan: &Scan, chunk: u32, texts: impl Fn(&ConfigScan) -> &Texts) -> Vec<TextsItem> {
    let mut items: Vec<TextsItem> = Vec::new();
    for (config, scanned) in scan.configs.iter().enumerate() {
        let count = u32::try_from(texts(scanned).len()).expect("Scan::new indexes every text");
        let mut start = 0;
        while start < count {
            let end = count.min(start.saturating_add(chunk));
            items.push(TextsItem { config, start, end });
            start = end;
        }
    }
    items
}

/// [`run`] with the main scan's and the witnesses' items `chunk` texts long, which a test varies to show the merge gives what one pass gives.
fn run_chunked<S: Shape>(
    scan: &Scan,
    workers: usize,
    chunk: usize,
    open: &(impl Fn() -> Result<S, String> + Sync),
) -> Result<Vec<ConfigAnswer>, String> {
    let chunk = u32::try_from(chunk.max(1)).unwrap_or(u32::MAX);
    let items = texts_items(scan, chunk, |config| &config.texts);
    let open_worker = || open().map(Worker::new);
    let chunks = claim(
        &items,
        workers,
        &open_worker,
        &|worker, item: &TextsItem| {
            scan_texts(
                scan,
                &scan.configs[item.config],
                item.start,
                item.end,
                worker,
            )
        },
    )?;
    let mut finds: Vec<Finds> = scan.configs.iter().map(Finds::new).collect();
    for (item, found) in items.iter().zip(chunks) {
        finds[item.config].absorb(found);
    }
    let witness_items = texts_items(scan, chunk, |config| &config.witnesses);
    let witnessed = claim(
        &witness_items,
        workers,
        &open_worker,
        &|worker, item: &TextsItem| {
            scan_witnesses(
                scan,
                &scan.configs[item.config],
                item.start,
                item.end,
                worker,
            )
        },
    )?;
    let mut witness_finds: Vec<WitnessFinds> = scan.configs.iter().map(WitnessFinds::new).collect();
    for (item, found) in witness_items.iter().zip(witnessed) {
        witness_finds[item.config].absorb(found);
    }
    let groups: Vec<(usize, Vec<usize>)> = scan
        .configs
        .iter()
        .enumerate()
        .flat_map(|(config, scanned)| {
            row_groups(scanned)
                .into_iter()
                .map(move |rows| (config, rows))
        })
        .collect();
    let searched = claim(&groups, workers, &open_worker, &|worker, (config, rows)| {
        search_group(scan, &scan.configs[*config], rows, &finds[*config], worker)
    })?;
    let mut rows: Vec<Vec<Option<RowFound>>> = scan
        .configs
        .iter()
        .map(|config| config.rows.iter().map(|_| None).collect())
        .collect();
    let mut shaped: Vec<HashSet<Vec<u32>>> =
        scan.configs.iter().map(|_| HashSet::default()).collect();
    for ((config, group), found) in groups.iter().zip(searched) {
        for (&row, one) in group.iter().zip(found.rows) {
            rows[*config][row] = Some(one);
        }
        shaped[*config].extend(found.shaped);
    }
    let mut given: Vec<(usize, usize, Given)> = Vec::new();
    let mut witnesses_given: Vec<(usize, usize, FirstWitnesses)> = Vec::new();
    for (from, (found, witnessed)) in finds.iter_mut().zip(&mut witness_finds).enumerate() {
        let own = std::mem::take(&mut found.given).into_iter();
        given.extend(own.map(|(to, given)| (from, to, given)));
        let own = std::mem::take(&mut witnessed.given).into_iter();
        witnesses_given.extend(own.map(|(to, given)| (from, to, given)));
    }
    let mut answers: Vec<ConfigAnswer> = scan
        .configs
        .iter()
        .zip(finds)
        .zip(witness_finds)
        .zip(rows)
        .zip(shaped)
        .map(|((((config, found), witnessed), rows), shaped)| {
            let rows = rows
                .into_iter()
                .map(|row| row.expect("every row is in one group"))
                .collect();
            config_answer(scan, config, found, witnessed, rows, shaped.len())
        })
        .collect();
    for (from, to, given) in given {
        receive(scan, [from, to], &given, &mut answers[to]);
    }
    for (from, to, given) in witnesses_given {
        for witness in witness_answers(scan, &scan.configs[from], &given) {
            let known = answers[to].witness_cells.iter_mut().find(|known| {
                (&known.rune, &known.old, &known.new) == (&witness.rune, &witness.old, &witness.new)
            });
            match known {
                Some(known) if text_order(&witness.text, &known.text).is_lt() => *known = witness,
                Some(_) => {}
                None => answers[to].witness_cells.push(witness),
            }
        }
    }
    Ok(answers)
}

/// Adds to a smaller combination's answer what a larger one's candidates showed of its own: `at` is the larger one's place in the request and the smaller one's. A cell change takes the larger one's texts where they are shorter, and both where they are as long; a join row takes the text only where the smaller one's own search found none.
fn receive(scan: &Scan, at: [usize; 2], given: &Given, answer: &mut ConfigAnswer) {
    let [from, to] = at.map(|at| &scan.configs[at]);
    for found in cell_answers(scan, from, &given.cells) {
        let known = answer.substitutions.iter_mut().find(|known| {
            (&known.rune, &known.old, &known.new) == (&found.rune, &found.old, &found.new)
        });
        let Some(known) = known else {
            answer.substitutions.push(found);
            continue;
        };
        match found.length.cmp(&known.length) {
            std::cmp::Ordering::Less => {
                known.length = found.length;
                known.texts = found.texts;
            }
            std::cmp::Ordering::Equal => {
                known.texts.extend(found.texts);
                known
                    .texts
                    .sort_unstable_by(|left, right| text_order(left, right));
                known.texts.dedup();
            }
            std::cmp::Ordering::Greater => {}
        }
        known.lefts.extend(found.lefts);
        known.lefts.sort_unstable();
        known.lefts.dedup();
    }
    for (&row, &index) in &given.rows {
        let row = &from.rows[row];
        let Some(&row) = to.row_of.get(&(row.left, row.right)) else {
            continue;
        };
        let join = &mut answer.joins[row];
        if join.text.is_none() {
            *join = JoinAnswer {
                text: Some(from.texts.get(index).to_vec()),
                source: Source::Candidate,
            };
        }
    }
}

/// A configuration's cell changes, as its answer lists them.
fn cell_answers(scan: &Scan, config: &ConfigScan, found: &CellTable) -> Vec<CellAnswer> {
    let names = &scan.names;
    found
        .cells
        .iter()
        .map(|found| {
            let mut lefts: Vec<(String, String)> = found
                .lefts
                .iter()
                .map(|&(before, after)| {
                    (names.name(before).to_owned(), names.name(after).to_owned())
                })
                .collect();
            lefts.sort_unstable();
            CellAnswer {
                rune: names.name(found.cell.rune).to_owned(),
                old: names.name(found.cell.old).to_owned(),
                new: names.name(found.cell.new).to_owned(),
                length: found.length,
                texts: found
                    .texts
                    .iter()
                    .map(|&index| config.texts.get(index).to_vec())
                    .collect(),
                lefts,
            }
        })
        .collect()
}

/// Cell changes with their witnesses, as an answer lists them, the witnesses `config`'s.
fn witness_answers(
    scan: &Scan,
    config: &ConfigScan,
    cells: &[(Cell, u32)],
) -> Vec<WitnessCellAnswer> {
    let names = &scan.names;
    cells
        .iter()
        .map(|&(cell, index)| WitnessCellAnswer {
            rune: names.name(cell.rune).to_owned(),
            old: names.name(cell.old).to_owned(),
            new: names.name(cell.new).to_owned(),
            text: config.witnesses.get(index).to_vec(),
        })
        .collect()
}

/// A join row's two cells' spellings, which group the rows of one configuration.
type Spellings<'a> = (Option<&'a [u32]>, Option<&'a [u32]>);

/// A configuration's join rows grouped by their two cells' spellings, each group in row order and the groups in the order of their first rows. The rows of a group try the same bounded-search texts, which the group's search shapes once ([`Shaped`]).
fn row_groups(config: &ConfigScan) -> Vec<Vec<usize>> {
    let mut groups: Vec<Vec<usize>> = Vec::new();
    let mut group_of: HashMap<Spellings<'_>, usize> = HashMap::default();
    for (at, row) in config.rows.iter().enumerate() {
        let key = (row.left_word.as_deref(), row.right_word.as_deref());
        let group = *group_of.entry(key).or_insert_with(|| {
            groups.push(Vec::new());
            groups.len() - 1
        });
        groups[group].push(at);
    }
    groups
}

fn config_answer(
    scan: &Scan,
    config: &ConfigScan,
    finds: Finds,
    witnessed: WitnessFinds,
    rows: Vec<RowFound>,
    shaped: usize,
) -> ConfigAnswer {
    let names = &scan.names;
    let text = |index: Option<u32>| index.map(|index| config.texts.get(index).to_vec());
    let texts = config.texts.len() + config.witnesses.len() + shaped;
    let substitutions = cell_answers(scan, config, &finds.cells);
    let quiet = config
        .letters
        .iter()
        .enumerate()
        .filter(|(_, letter)| !finds.substituted.contains(&letter.rune))
        .map(|(at, letter)| QuietAnswer {
            rune: names.name(letter.rune).to_owned(),
            unattributed: text(finds.unattributed[at]),
            quiet_certificate: text(finds.quiet_certificate[at]),
            quiet: text(finds.quiet[at]),
            certificate: letter.certificate.clone(),
        })
        .collect();
    let joins = rows
        .into_iter()
        .map(|(text, source)| JoinAnswer { text, source })
        .collect();
    let witness_cells = witness_answers(scan, config, &witnessed.cells);
    let witness_quiet = config
        .letters
        .iter()
        .zip(&witnessed.quiet)
        .filter_map(|(letter, quiet)| {
            quiet.map(|index| WitnessQuietAnswer {
                rune: names.name(letter.rune).to_owned(),
                text: config.witnesses.get(index).to_vec(),
            })
        })
        .collect();
    ConfigAnswer {
        config: config.name.clone(),
        texts,
        substitutions,
        quiet,
        joins,
        witness_cells,
        witness_quiet,
    }
}

/// Each configuration's answer in request order, over the fonts at `before` and `after` with at most `workers` threads, once each font's glyph count is checked against its order: the accept's sweep scans through it ([`crate::accept_sweep`]).
pub fn answers(
    request: &Request,
    before: &Path,
    after: &Path,
    workers: usize,
) -> Result<Vec<ConfigAnswer>, String> {
    let fonts = [before, after];
    for (side, font) in fonts.iter().enumerate() {
        let shaper = hb::Shaper::open(font, ClusterLevel::MonotoneGraphemes)?;
        let order = request.glyphs[side].len();
        if shaper.glyph_count() as usize != order {
            return Err(format!(
                "{}: the font has {} glyphs where the request's {} glyph order names {order}",
                font.display(),
                shaper.glyph_count(),
                SIDE_NAMES[side]
            ));
        }
    }
    let scan = Scan::new(request)?;
    let open = || FontPair::open(before, after);
    run(&scan, workers, &open)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The stand-in alphabet's first symbol, `a`.
    const FIRST: u32 = 0x61;

    /// The stand-in fonts' glyph order over `symbols` symbols: a glyph `g<i>` a symbol, then `g1.after`, the after font's second symbol after the first, then `g2_g3`, the after font's ligature of the third and fourth.
    fn order(symbols: u32) -> Vec<String> {
        (0..symbols)
            .map(|symbol| format!("g{symbol}"))
            .chain(["g1.after".to_owned(), "g2_g3".to_owned()])
            .collect()
    }

    /// A stand-in for the two fonts over `symbols` symbols from `a`: each symbol is its own glyph, 100 units wide, and the after font draws `b` after `a` as `g1.after`, ligates `c` and `d` into `g2_g3`, and sets `e` 120 wide. A text in `refused` fails to shape.
    #[derive(Clone)]
    struct Stand {
        symbols: u32,
        refused: Vec<Vec<u32>>,
    }

    impl Shape for Stand {
        fn shape(
            &mut self,
            side: usize,
            _features: &hb::Features,
            text: &[u32],
            out: &mut Vec<Glyph>,
        ) -> Result<(), String> {
            if self.refused.iter().any(|refused| refused == text) {
                return Err("the stand-in refuses it".to_owned());
            }
            out.clear();
            let mut at = 0;
            while at < text.len() {
                let symbol = text[at] - FIRST;
                let (mut id, mut width, mut step) = (symbol, 100, 1);
                if side == 1 {
                    if symbol == 1 && at > 0 && text[at - 1] == FIRST {
                        id = self.symbols;
                    } else if symbol == 2 && text.get(at + 1) == Some(&(FIRST + 3)) {
                        id = self.symbols + 1;
                        step = 2;
                    } else if symbol == 4 {
                        width = 120;
                    }
                }
                out.push(Glyph {
                    id,
                    cluster: u32::try_from(at).expect("a short text"),
                    x_advance: width,
                    y_advance: 0,
                    x_offset: 0,
                    y_offset: 0,
                });
                at += step;
            }
            Ok(())
        }
    }

    fn text(spelled: &str) -> Vec<u32> {
        spelled.chars().map(u32::from).collect()
    }

    fn letter(rune: &str, word: Option<&str>, certificates: &[&str]) -> Letter {
        Letter {
            rune: rune.to_owned(),
            word: word.map(text),
            certificates: certificates.iter().map(|spelled| text(spelled)).collect(),
            witnesses: Vec::new(),
        }
    }

    fn witnessed(letter: Letter, witnesses: &[&str]) -> Letter {
        Letter {
            witnesses: witnesses.iter().map(|spelled| text(spelled)).collect(),
            ..letter
        }
    }

    fn row(
        cells: (&str, &str),
        held: (bool, bool),
        words: (Option<&str>, Option<&str>),
        inventory: Option<&str>,
    ) -> JoinRow {
        JoinRow {
            left: cells.0.to_owned(),
            right: cells.1.to_owned(),
            old: held.0,
            new: held.1,
            left_word: words.0.map(text),
            right_word: words.1.map(text),
            inventory: inventory.map(text),
        }
    }

    fn config(
        name: &str,
        letters: Vec<Letter>,
        extra_texts: &[&str],
        joins: Vec<JoinRow>,
    ) -> ConfigRequest {
        ConfigRequest {
            config: name.to_owned(),
            features: if name == "default" {
                Vec::new()
            } else {
                vec![name.to_owned()]
            },
            groups: Vec::new(),
            beneath: Vec::new(),
            letters,
            extra_texts: extra_texts.iter().map(|spelled| text(spelled)).collect(),
            joins,
        }
    }

    fn request(symbols: u32, context: usize, configs: Vec<ConfigRequest>) -> Request {
        Request {
            glyphs: [order(symbols), order(symbols)],
            unlike: vec!["g5".to_owned()],
            alphabet: (FIRST..FIRST + symbols).collect(),
            context,
            configs,
        }
    }

    fn scanned(
        request: &Request,
        workers: usize,
        chunk: usize,
        refused: &[&str],
    ) -> Result<Vec<ConfigAnswer>, String> {
        let scan = Scan::new(request)?;
        let stand = Stand {
            symbols: u32::try_from(request.alphabet.len()).expect("a short alphabet"),
            refused: refused.iter().map(|spelled| text(spelled)).collect(),
        };
        run_chunked(&scan, workers, chunk, &|| Ok(stand.clone()))
    }

    /// Six symbols, one symbol of context, and two configurations: `default` with four changed letters, an extra text and six join rows, one for each way the search ends; `ss04` with no letters, so its rows are found by the bounded search or not at all.
    fn worked_request() -> Request {
        request(
            6,
            1,
            vec![
                config(
                    "default",
                    vec![
                        letter("g1", Some("b"), &["ab", "ba"]),
                        letter("g4", Some("e"), &[]),
                        letter("g5", Some("f"), &["fa"]),
                        letter("g3", Some("d"), &["da", "d"]),
                    ],
                    &["cd"],
                    vec![
                        row(
                            ("g0", "g1.after"),
                            (false, true),
                            (Some("a"), Some("b")),
                            None,
                        ),
                        row(("g2", "g3"), (true, false), (Some("c"), Some("d")), None),
                        row(
                            ("g2_g3", "g4"),
                            (false, true),
                            (Some("cd"), Some("e")),
                            Some("cde"),
                        ),
                        row(("g4", "g0"), (true, true), (Some("e"), Some("a")), None),
                        row(
                            ("g1.after", "g4"),
                            (false, true),
                            (Some("b"), Some("e")),
                            None,
                        ),
                        row(
                            ("g0", "g0.never"),
                            (true, true),
                            (Some("a"), Some("a")),
                            None,
                        ),
                    ],
                ),
                config(
                    "ss04",
                    Vec::new(),
                    &[],
                    vec![
                        row(
                            ("g0", "g1.after"),
                            (false, true),
                            (Some("a"), Some("b")),
                            None,
                        ),
                        row(("g2", "g3"), (true, false), (Some("c"), Some("d")), None),
                        row(
                            ("g0", "g0.never"),
                            (true, true),
                            (Some("a"), Some("a")),
                            None,
                        ),
                        row(("g9", "g0"), (true, true), (None, Some("a")), None),
                    ],
                ),
            ],
        )
    }

    fn found(spelled: Option<&str>, source: Source) -> JoinAnswer {
        JoinAnswer {
            text: spelled.map(text),
            source,
        }
    }

    /// The worked request's answer, read off the stand-in fonts by hand. `default` has 36 candidates: the sweeps of `b`, `e`, `f` and `d` with one symbol on either side, and `cd`, every certificate being one of those. `ab` shows `b` after `a` drawn as `g1.after` and `cd` the after font's ligature, whose rune is its own glyph's, since it covers more; both name `g1`, so `g1` keeps no quiet record. `e` is wider in the after font and `g5` draws unlike, so their texts are never quiet, and `g3`'s first text that draws differently with every name alike is `de`. The search shapes `cde` (the inventory's), `be` and `abe` (an extended text, found before the bounded search's `abe`), and the 48 distinct texts the bounded search makes of `a` and `a` around nothing or one symbol, none holding the pair that is never drawn; `ss04` shapes `ab` and `cd`, each the first bounded text, and the same 48.
    #[test]
    fn the_worked_request_answers_as_read_by_hand() {
        let answers = scanned(&worked_request(), 1, CHUNK_TEXTS, &[]).expect("a clean scan");
        let pair = |before: &str, after: &str| (before.to_owned(), after.to_owned());
        let default = &answers[0];
        assert_eq!(default.texts, 36 + 51);
        assert_eq!(
            default.substitutions,
            vec![
                CellAnswer {
                    rune: "g1".to_owned(),
                    old: "g1".to_owned(),
                    new: "g1.after".to_owned(),
                    length: 2,
                    texts: vec![text("ab")],
                    lefts: vec![pair("g0", "g0")],
                },
                CellAnswer {
                    rune: "g2_g3".to_owned(),
                    old: "g2".to_owned(),
                    new: "g2_g3".to_owned(),
                    length: 2,
                    texts: vec![text("cd")],
                    lefts: vec![pair(EDGE, EDGE)],
                },
            ]
        );
        let quiet = |rune: &str, texts: [Option<&str>; 4]| QuietAnswer {
            rune: rune.to_owned(),
            unattributed: texts[0].map(text),
            quiet_certificate: texts[1].map(text),
            quiet: texts[2].map(text),
            certificate: texts[3].map(text),
        };
        assert_eq!(
            default.quiet,
            vec![
                quiet("g4", [Some("e"), None, None, None]),
                quiet("g5", [Some("f"), None, None, Some("fa")]),
                quiet("g3", [Some("de"), Some("d"), Some("d"), Some("d")]),
            ]
        );
        assert_eq!(
            default.joins,
            vec![
                found(Some("ab"), Source::Candidate),
                found(Some("cd"), Source::Candidate),
                found(Some("cde"), Source::Inventory),
                found(Some("ea"), Source::Candidate),
                found(Some("abe"), Source::Extended),
                found(None, Source::Candidate),
            ]
        );
        let ss04 = &answers[1];
        assert_eq!(
            (ss04.texts, ss04.substitutions.len(), ss04.quiet.len()),
            (50, 0, 0)
        );
        assert_eq!(
            ss04.joins,
            vec![
                found(Some("ab"), Source::Search),
                found(Some("cd"), Source::Search),
                found(None, Source::Candidate),
                found(None, Source::Candidate),
            ]
        );
    }

    /// Three letters with witnesses and no context, so the candidates are the three spellings and `g3`'s certificate, read off the stand-in fonts by hand. The witnesses in candidate order are `ab`, `eb`, `fd`, `aab` and `cdb`. `ab` and `aab` show `b` after `a` drawn as `g1.after`, `ab` first, and `cdb` the after font's ligature of `c` and `d`; neither change is a candidate's, so every letter keeps its quiet record. `eb` sets `e` wider in the after font with every name alike, so it is the quiet witness of both letters that list it, and `fd` draws `g5` unlike, after `eb` in candidate order. `g0`'s one witness shows a substitution and is not quiet. The configuration shapes three candidates and five witnesses.
    #[test]
    fn the_witnesses_answer_as_read_by_hand() {
        let witnesses = request(
            6,
            0,
            vec![config(
                "default",
                vec![
                    witnessed(letter("g1", Some("b"), &[]), &["aab", "eb", "cdb"]),
                    witnessed(letter("g3", Some("d"), &["d"]), &["eb", "fd"]),
                    witnessed(letter("g0", Some("a"), &[]), &["ab"]),
                ],
                &[],
                Vec::new(),
            )],
        );
        let answers = scanned(&witnesses, 1, CHUNK_TEXTS, &[]).expect("a clean scan");
        let default = &answers[0];
        assert_eq!(default.texts, 3 + 5);
        assert!(default.substitutions.is_empty());
        let quiet = |rune: &str, texts: [Option<&str>; 4]| QuietAnswer {
            rune: rune.to_owned(),
            unattributed: texts[0].map(text),
            quiet_certificate: texts[1].map(text),
            quiet: texts[2].map(text),
            certificate: texts[3].map(text),
        };
        assert_eq!(
            default.quiet,
            vec![
                quiet("g1", [None, None, Some("b"), None]),
                quiet("g3", [None, Some("d"), Some("d"), Some("d")]),
                quiet("g0", [None, None, Some("a"), None]),
            ]
        );
        let cell = |rune: &str, old: &str, new: &str, spelled: &str| WitnessCellAnswer {
            rune: rune.to_owned(),
            old: old.to_owned(),
            new: new.to_owned(),
            text: text(spelled),
        };
        assert_eq!(
            default.witness_cells,
            vec![
                cell("g1", "g1", "g1.after", "ab"),
                cell("g2_g3", "g2", "g2_g3", "cdb"),
            ]
        );
        let first = |rune: &str, spelled: &str| WitnessQuietAnswer {
            rune: rune.to_owned(),
            text: text(spelled),
        };
        assert_eq!(
            default.witness_quiet,
            vec![first("g1", "eb"), first("g3", "eb")]
        );
        for (workers, chunk) in [(2, 1), (3, 2), (8, CHUNK_TEXTS)] {
            assert_eq!(
                &scanned(&witnesses, workers, chunk, &[]).expect("a clean scan"),
                &answers,
                "{workers} workers, items of {chunk}"
            );
        }
    }

    /// A cell change a candidate shows is still a witness cell when a witness shows it too, with the witness's own first text: the answer lists what the witnesses show, and its `substitutions` what the candidates do.
    #[test]
    fn a_witness_cell_a_candidate_shows_is_listed_too() {
        let shown = request(
            6,
            0,
            vec![config(
                "default",
                vec![witnessed(letter("g1", Some("b"), &["ab"]), &["aab"])],
                &[],
                Vec::new(),
            )],
        );
        let answers = scanned(&shown, 1, CHUNK_TEXTS, &[]).expect("a clean scan");
        let cells: Vec<(&str, &str, &str)> = answers[0]
            .substitutions
            .iter()
            .map(|cell| (cell.rune.as_str(), cell.old.as_str(), cell.new.as_str()))
            .collect();
        assert_eq!(cells, [("g1", "g1", "g1.after")]);
        assert_eq!(
            answers[0].witness_cells,
            vec![WitnessCellAnswer {
                rune: "g1".to_owned(),
                old: "g1".to_owned(),
                new: "g1.after".to_owned(),
                text: text("aab"),
            }]
        );
    }

    /// A witness gives a join row neither its pair nor a prefix of its left cell: `ab` and `abe` hold `g0` before `g1.after` and `g1.after` before `g4`, yet the only candidate, `e`, holds neither, the first row has no spellings for the search, and the second's extended texts need a candidate's prefix of `g1.after`, so both rows end with no text, and the configuration shapes its one candidate and its two witnesses.
    #[test]
    fn a_witness_feeds_no_join_row() {
        let rows = request(
            6,
            0,
            vec![config(
                "default",
                vec![witnessed(letter("g4", Some("e"), &[]), &["ab", "abe"])],
                &[],
                vec![
                    row(("g0", "g1.after"), (false, true), (None, None), None),
                    row(("g1.after", "g4"), (false, true), (None, Some("e")), None),
                ],
            )],
        );
        let answers = scanned(&rows, 1, CHUNK_TEXTS, &[]).expect("a clean scan");
        assert_eq!(
            answers[0].joins,
            vec![
                found(None, Source::Candidate),
                found(None, Source::Candidate)
            ]
        );
        assert_eq!(answers[0].witness_cells.len(), 1);
        assert_eq!(answers[0].texts, 1 + 2);
    }

    /// The bounded search tries the two spellings together, then with each symbol before them in alphabet order, then each after, then each pair around: a row whose pair only `bba` holds, `b` then `a`, is found there after the search has shaped `bb` and all six texts with a symbol before, and nothing more.
    #[test]
    fn the_bounded_search_tries_the_pair_then_each_symbol_before_then_after() {
        let search = request(
            6,
            0,
            vec![config(
                "default",
                Vec::new(),
                &[],
                vec![row(
                    ("g1", "g0"),
                    (false, true),
                    (Some("b"), Some("b")),
                    None,
                )],
            )],
        );
        let answers = scanned(&search, 1, CHUNK_TEXTS, &[]).expect("a clean scan");
        assert_eq!(answers[0].joins, vec![found(Some("bba"), Source::Search)]);
        assert_eq!(answers[0].texts, 1 + 6 + 1);
    }

    /// A witness that fails to shape is reported after every candidate's failure and before the join search's, at any width.
    #[test]
    fn a_witness_fails_after_the_candidates_and_before_the_join_search() {
        let failing = request(
            6,
            0,
            vec![
                config(
                    "default",
                    vec![witnessed(letter("g1", Some("b"), &["ab"]), &["eb", "cdb"])],
                    &[],
                    vec![row(
                        ("g1.after", "g4"),
                        (false, true),
                        (Some("b"), Some("e")),
                        None,
                    )],
                ),
                config("ss03", vec![letter("g3", Some("d"), &[])], &[], Vec::new()),
            ],
        );
        for workers in [1, 2, 8] {
            for chunk in [1, CHUNK_TEXTS] {
                let candidate = scanned(&failing, workers, chunk, &["cdb", "d", "be"])
                    .expect_err("a refused candidate");
                assert_eq!(
                    candidate,
                    "ss03: shaping 0064 in the before font: the stand-in refuses it"
                );
                let witness = scanned(&failing, workers, chunk, &["cdb", "be"])
                    .expect_err("a refused witness");
                assert_eq!(
                    witness,
                    "default: shaping 0063 0064 0062 in the before font: the stand-in refuses it"
                );
                let search =
                    scanned(&failing, workers, chunk, &["be"]).expect_err("a refused search text");
                assert!(
                    search.starts_with("default: shaping 0062 0065 in the before font"),
                    "{search}"
                );
            }
        }
    }

    /// Thirty symbols with two of context around each of three letters make each configuration's candidates several items long; the answer is the same at any width and any item length, the one-candidate and one-witness items among them.
    #[test]
    fn the_answer_does_not_depend_on_the_width_or_the_item_length() {
        let letters = || {
            vec![
                witnessed(
                    letter("g1", Some("b"), &["ab"]),
                    &["aab", "cdab", "eb", "fb", "abcd", "eeee", "cdcdb"],
                ),
                letter("g4", Some("e"), &[]),
                witnessed(letter("g3", Some("d"), &["d"]), &["eb", "fd", "fdfd"]),
            ]
        };
        let joins = || {
            vec![
                row(
                    ("g0", "g1.after"),
                    (false, true),
                    (Some("a"), Some("b")),
                    None,
                ),
                row(
                    ("g1.after", "g4"),
                    (false, true),
                    (Some("b"), Some("e")),
                    None,
                ),
                row(
                    ("g0", "g0.never"),
                    (true, true),
                    (Some("a"), Some("a")),
                    None,
                ),
            ]
        };
        let wide = request(
            30,
            2,
            vec![
                config("default", letters(), &["cdcd"], joins()),
                config("ss03", letters(), &[], joins()),
            ],
        );
        let once = scanned(&wide, 1, usize::MAX, &[]).expect("a clean scan");
        assert!(once[0].texts > 3 * CHUNK_TEXTS);
        assert!(!once[0].witness_cells.is_empty() && !once[0].witness_quiet.is_empty());
        for (workers, chunk) in [
            (1, CHUNK_TEXTS),
            (2, CHUNK_TEXTS),
            (3, 97),
            (8, 1),
            (8, CHUNK_TEXTS),
        ] {
            assert_eq!(
                scanned(&wide, workers, chunk, &[]).expect("a clean scan"),
                once,
                "{workers} workers, items of {chunk}"
            );
        }
    }

    /// A failure stops the scan, and the one reported is the earliest in the scan's order whatever the width: a main-scan failure before any of the join search's, and within each list the earliest item's, within it the earliest text's.
    #[test]
    fn the_earliest_failure_is_reported_at_any_width() {
        let worked = worked_request();
        for workers in [1, 2, 8] {
            for chunk in [1, CHUNK_TEXTS] {
                let main = scanned(&worked, workers, chunk, &["ef", "fd", "abe"])
                    .expect_err("a refused candidate");
                assert_eq!(
                    main,
                    "default: shaping 0065 0066 in the before font: the stand-in refuses it"
                );
                let search = scanned(&worked, workers, chunk, &["aaf", "abe"])
                    .expect_err("a refused search text");
                assert!(
                    search.starts_with("default: shaping 0061 0062 0065 in the before font"),
                    "{search}"
                );
            }
        }
    }

    /// Every text that holds the word with at most `context` symbols around it, each once: `sweep_size` counts placements, so a text two placements spell alike is counted twice there and made once here. No context makes the word alone, and one symbol of it the word with each symbol before and after.
    #[test]
    fn the_sweep_makes_every_text_within_its_context() {
        let alphabet = [10, 11, 12];
        let mut alone = Vec::new();
        sweep_texts(&alphabet, &[7, 8], 0, &mut alone);
        assert_eq!(alone, vec![vec![7, 8]]);
        assert_eq!(sweep_size(3, 0), Some(1));
        let mut one = Vec::new();
        sweep_texts(&alphabet, &[7, 8], 1, &mut one);
        one.sort_unstable();
        let mut beside: Vec<Vec<u32>> = vec![vec![7, 8]];
        for &symbol in &alphabet {
            beside.extend([vec![symbol, 7, 8], vec![7, 8, symbol]]);
        }
        beside.sort_unstable();
        assert_eq!(one, beside);
        assert_eq!(sweep_size(3, 1), Some(1 + 2 * 3));
        let mut made = Vec::new();
        sweep_texts(&alphabet, &[7, 8], 2, &mut made);
        assert_eq!(made.len(), sweep_size(3, 2).expect("a small sweep"));
        assert_eq!(sweep_size(3, 2), Some(1 + 2 * 3 + 3 * 9));
        let mut expected: Vec<Vec<u32>> = vec![vec![7, 8]];
        for &one in &alphabet {
            expected.push(vec![one, 7, 8]);
            expected.push(vec![7, 8, one]);
            for &two in &alphabet {
                expected.extend([
                    vec![one, two, 7, 8],
                    vec![one, 7, 8, two],
                    vec![7, 8, one, two],
                ]);
            }
        }
        made.sort_unstable();
        expected.sort_unstable();
        assert_eq!(made, expected);
        assert_eq!(sweep_size(47, usize::MAX), None);
    }

    /// A combination's sweep makes exactly the texts of the plain sweep that hold a code point of each group, whether the spelling, the symbols around it or one symbol in two groups gives it, and a group past the first widens the context by one symbol.
    #[test]
    fn a_grouped_sweep_makes_the_plain_sweeps_texts_that_hold_every_group() {
        let alphabet = [10, 11, 12];
        let cases: [(&[u32], Vec<Vec<u32>>); 5] = [
            (&[7, 8], vec![vec![10], vec![11]]),
            (&[10], vec![vec![10], vec![11]]),
            (&[7], vec![vec![10, 11], vec![11, 12]]),
            (&[10, 11], vec![vec![10], vec![11]]),
            (&[7], vec![vec![10], vec![11], vec![12], vec![13]]),
        ];
        for (word, groups) in cases {
            let sorted = |mut texts: Vec<Vec<u32>>| {
                texts.sort_unstable();
                texts
            };
            let (mut every, mut made) = (Vec::new(), Vec::new());
            sweep_texts(&alphabet, word, 3, &mut every);
            grouped_sweep_texts(&alphabet, word, 3, &groups, &mut made);
            every.retain(|text| {
                groups
                    .iter()
                    .all(|group| text.iter().any(|point| group.contains(point)))
            });
            assert_eq!(sorted(made), sorted(every), "{word:?} {groups:?}");
        }
        assert_eq!(
            [0, 1, 2, 3].map(|groups| sweep_context(2, groups)),
            [2, 2, 3, 4]
        );
    }

    /// A text's substitutions are its positions where both runs start a cluster and the two glyphs differ, each as its cell change and the left glyph it is seen after in each run: ·Tea losing its entry extension after ·Day is one, and two runs that are one have none. Where the after font forms the ·Day+Utter ligature at the text's start, the rune is the ligature's, whose cluster covers more, and the left glyph is the run's edge on both sides.
    #[test]
    fn substitutions_name_every_position_whose_glyph_differs() {
        let order = order_of(&[
            "qsDay.full",
            "qsTea.half.en-y5.en-ext-1",
            "qsTea.half.en-y5",
            "qsMay.loop",
            "qsDay_qsUtter.full",
            "qsUtter.mono",
            "qsTea.half",
        ]);
        let scan = Scan::new(&Request {
            glyphs: [order.clone(), order],
            unlike: Vec::new(),
            alphabet: Vec::new(),
            context: 0,
            configs: Vec::new(),
        })
        .expect("a prepared request");
        let run = |names: &[&str], clusters: &[u32]| Run {
            names: names.iter().map(|name| scan.names.ids[*name]).collect(),
            clusters: clusters.to_vec(),
            positions: vec![(0, 0, 100); names.len()],
        };
        let found = |runs: [Run; 2]| {
            let mut starts = Default::default();
            let mut cells = Vec::new();
            substitutions(&scan, &runs, 3, &mut starts, |_, cell, (before, after)| {
                cells.push(
                    [cell.rune, before, after, cell.old, cell.new]
                        .map(|id| scan.names.name(id).to_owned()),
                );
            });
            cells
        };
        let extended = ["qsDay.full", "qsTea.half.en-y5.en-ext-1", "qsMay.loop"];
        let plain = ["qsDay.full", "qsTea.half.en-y5", "qsMay.loop"];
        assert_eq!(
            found([run(&extended, &[0, 1, 2]), run(&plain, &[0, 1, 2])]),
            [[
                "qsTea",
                "qsDay.full",
                "qsDay.full",
                "qsTea.half.en-y5.en-ext-1",
                "qsTea.half.en-y5"
            ]]
        );
        assert!(found([run(&extended, &[0, 1, 2]), run(&extended, &[0, 1, 2])]).is_empty());
        assert_eq!(
            found([
                run(&["qsDay.full", "qsUtter.mono", "qsTea.half"], &[0, 1, 2]),
                run(&["qsDay_qsUtter.full", "qsTea.half"], &[0, 2]),
            ]),
            [[
                "qsDay_qsUtter",
                EDGE,
                EDGE,
                "qsDay.full",
                "qsDay_qsUtter.full"
            ]]
        );
    }

    /// Each cluster's first glyph and the code points it covers, the last cluster's reaching the text's end.
    #[test]
    fn a_cluster_starts_at_its_first_glyph_and_covers_up_to_the_next() {
        let mut starts = Vec::new();
        cluster_starts(&[0, 0, 2, 3], 5, &mut starts);
        assert_eq!(starts, vec![(0, 0, 2), (2, 2, 1), (3, 3, 2)]);
        cluster_starts(&[], 0, &mut starts);
        assert!(starts.is_empty());
    }

    fn whole_request() -> serde_json::Value {
        serde_json::json!({
            "format": REQUEST_FORMAT,
            "glyphs": [["a", "b"], ["a", "c"]],
            "unlike": ["a"],
            "alphabet": [97, 98],
            "context": 2,
            "configs": [{
                "config": "default",
                "features": ["ss03"],
                "groups": [[97], [98, 99]],
                "beneath": [[], ["ss04"]],
                "letters": [{"rune": "qsPea", "word": "a", "certificates": ["ab", "b"], "witnesses": ["bab"]}],
                "extra_texts": ["ba", "a"],
                "joins": [{
                    "left": "a", "right": "b", "old": true, "new": true,
                    "left_word": "a", "right_word": null, "inventory": "ab"
                }],
            }],
        })
    }

    /// A stand-in whose after font draws `b` after `a` as `g1.after`: everywhere with two features on, and with fewer at the text's second symbol alone.
    struct Sets(Stand);

    impl Shape for Sets {
        fn shape(
            &mut self,
            side: usize,
            features: &hb::Features,
            text: &[u32],
            out: &mut Vec<Glyph>,
        ) -> Result<(), String> {
            self.0.shape(side, features, text, out)?;
            if features.on() < 2 {
                for glyph in out.iter_mut().filter(|glyph| glyph.cluster > 1) {
                    glyph.id = text[glyph.cluster as usize] - FIRST;
                }
            }
            Ok(())
        }
    }

    /// Under a combination a text shows only what no configuration beneath it shows at the same place in the same text: `ab` changes `b` with fewer sets on too, so nothing is found in it, and `abab` changes its second `b` under the combination alone, so the cell change and the join row are found there, among the candidates and among the witnesses, and the bounded search passes `ab` over for `aab`. With nothing beneath it, all three find `ab`.
    #[test]
    fn a_combinations_find_is_what_nothing_beneath_it_shows_in_the_same_place() {
        let found = |beneath: Vec<Vec<String>>| {
            let join = |words| row(("g0", "g1.after"), (false, true), words, None);
            let combination = |letters, extra: &[&str], joins| ConfigRequest {
                features: vec!["ss03".to_owned(), "ss04".to_owned()],
                beneath: beneath.clone(),
                ..config("ss03+ss04", letters, extra, joins)
            };
            let scan = Scan::new(&request(
                6,
                0,
                vec![
                    combination(
                        vec![witnessed(letter("g1", None, &[]), &["ab", "abab"])],
                        &["ab", "abab"],
                        vec![join((None, None))],
                    ),
                    combination(Vec::new(), &[], vec![join((Some("a"), Some("b")))]),
                ],
            ))
            .expect("a prepared request");
            let answers = run_chunked(&scan, 1, 8, &|| {
                Ok(Sets(Stand {
                    symbols: 6,
                    refused: Vec::new(),
                }))
            })
            .expect("a scan");
            let joined = |answer: &ConfigAnswer| answer.joins[0].text.clone();
            let [listed, searched] = &answers[..] else {
                panic!("two configurations");
            };
            (
                listed.substitutions[0].texts.clone(),
                listed.witness_cells[0].text.clone(),
                joined(listed),
                joined(searched),
            )
        };
        let (candidates, witness, join, searched) = found(Vec::new());
        assert_eq!(candidates[0], text("ab"));
        assert_eq!((witness, join), (text("ab"), Some(text("ab"))));
        assert_eq!(searched, Some(text("ab")));
        let (candidates, witness, join, searched) =
            found(vec![vec!["ss03".to_owned()], Vec::new()]);
        assert_eq!(candidates, [text("abab")]);
        assert_eq!((witness, join), (text("abab"), Some(text("abab"))));
        assert_eq!(searched, Some(text("aab")));
    }

    /// What a larger combination's texts show of a smaller one's own goes to the smaller one: the larger one lists the texts, and with two of its sets on the after font draws `abab` alike, so the cell change, the join row and the witness are in the smaller one's answer and none is in the larger one's.
    #[test]
    fn a_larger_combinations_texts_give_a_smaller_one_its_own() {
        let sets = |on: &[&str]| on.iter().map(|set| (*set).to_owned()).collect::<Vec<_>>();
        let join = || row(("g0", "g1.after"), (false, true), (None, None), None);
        let smaller = ConfigRequest {
            features: sets(&["ss03", "ss04"]),
            beneath: vec![sets(&[]), sets(&["ss03"]), sets(&["ss04"])],
            ..config("ss03+ss04", Vec::new(), &[], vec![join()])
        };
        let larger = ConfigRequest {
            features: sets(&["ss03", "ss04", "ss07"]),
            beneath: vec![
                sets(&[]),
                sets(&["ss03"]),
                sets(&["ss04"]),
                sets(&["ss03", "ss04"]),
            ],
            ..config(
                "ss03+ss04+ss07",
                vec![witnessed(letter("g1", None, &[]), &["abab"])],
                &["ab", "abab"],
                vec![join()],
            )
        };
        let scan = Scan::new(&request(6, 0, vec![smaller, larger])).expect("a prepared request");
        let answers = run_chunked(&scan, 1, 1, &|| {
            Ok(Sets(Stand {
                symbols: 6,
                refused: Vec::new(),
            }))
        })
        .expect("a scan");
        let [smaller, larger] = &answers[..] else {
            panic!("two configurations");
        };
        assert_eq!(smaller.substitutions[0].texts, [text("abab")]);
        assert_eq!(smaller.joins[0].text, Some(text("abab")));
        assert_eq!(smaller.witness_cells[0].text, text("abab"));
        assert!(larger.substitutions.is_empty() && larger.witness_cells.is_empty());
        assert_eq!(larger.joins[0].text, None);
    }

    /// A whole request parses to what it says.
    #[test]
    fn a_whole_request_parses() {
        let parsed = parse_request(&whole_request().to_string()).expect("a whole request");
        assert_eq!(
            parsed.glyphs,
            [order_of(&["a", "b"]), order_of(&["a", "c"])]
        );
        assert_eq!((parsed.alphabet, parsed.context), (vec![97, 98], 2));
        let config = &parsed.configs[0];
        assert_eq!(config.features, ["ss03"]);
        assert_eq!(config.groups, [vec![97], vec![98, 99]]);
        assert_eq!(config.beneath, [vec![], vec!["ss04".to_owned()]]);
        assert_eq!(
            config.letters,
            [witnessed(
                letter("qsPea", Some("a"), &["ab", "b"]),
                &["bab"]
            )]
        );
        assert_eq!(config.extra_texts, [text("ba"), text("a")]);
        assert_eq!(
            config.joins,
            [row(("a", "b"), (true, true), (Some("a"), None), Some("ab"))]
        );
    }

    fn order_of(names: &[&str]) -> Vec<String> {
        names.iter().map(|name| (*name).to_owned()).collect()
    }

    /// Each malformation is refused with where it is: the format, a missing or unknown field, a value of the wrong type, an empty name, word, certificate, witness or inventory text, anything listed twice, an `unlike` glyph one font lacks, a join row in neither table, and a code point that is not one.
    #[test]
    fn a_malformed_request_is_refused_where_it_is_malformed() {
        type Mutation = Box<dyn Fn(&mut serde_json::Value)>;
        let cases: Vec<(&str, Mutation, &str)> = vec![
            (
                "format",
                Box::new(|value| value["format"] = "ams-review-scan-request/0".into()),
                "format marker is \"ams-review-scan-request/0\"",
            ),
            (
                "absent format",
                Box::new(|value| {
                    value.as_object_mut().expect("an object").remove("format");
                }),
                "format marker is absent",
            ),
            (
                "unknown field",
                Box::new(|value| value["extra"] = 1.into()),
                "unknown [\"extra\"]",
            ),
            (
                "missing field",
                Box::new(|value| {
                    value.as_object_mut().expect("an object").remove("context");
                }),
                "missing [\"context\"]",
            ),
            (
                "one glyph order",
                Box::new(|value| value["glyphs"] = serde_json::json!([["a"]])),
                "at glyphs: expected the two fonts' glyph orders",
            ),
            (
                "a glyph twice",
                Box::new(|value| value["glyphs"][1] = serde_json::json!(["a", "a"])),
                "at glyphs.1.1: the glyph a is listed twice",
            ),
            (
                "an unlike glyph one font lacks",
                Box::new(|value| value["unlike"] = serde_json::json!(["b"])),
                "at unlike.0: the glyph b is not in both",
            ),
            (
                "a symbol twice",
                Box::new(|value| value["alphabet"] = serde_json::json!([97, 97])),
                "at alphabet.1: the symbol U+0061 is listed twice",
            ),
            (
                "a surrogate",
                Box::new(|value| value["alphabet"] = serde_json::json!([0xD800])),
                "at alphabet.0: expected a code point",
            ),
            (
                "a negative context",
                Box::new(|value| value["context"] = (-1).into()),
                "at context: expected a count",
            ),
            (
                "a configuration twice",
                Box::new(|value| {
                    let config = value["configs"][0].clone();
                    value["configs"]
                        .as_array_mut()
                        .expect("a list")
                        .push(config);
                }),
                "at configs.1: the configuration default is listed twice",
            ),
            (
                "an empty feature",
                Box::new(|value| value["configs"][0]["features"] = serde_json::json!([""])),
                "at configs.0.features.0: expected a name",
            ),
            (
                "an empty group",
                Box::new(|value| value["configs"][0]["groups"] = serde_json::json!([[97], []])),
                "at configs.0.groups: expected at most 32 groups of code points, none empty",
            ),
            (
                "a letter twice",
                Box::new(|value| {
                    let letter = value["configs"][0]["letters"][0].clone();
                    value["configs"][0]["letters"]
                        .as_array_mut()
                        .expect("a list")
                        .push(letter);
                }),
                "at configs.0.letters.1: the letter qsPea is listed twice",
            ),
            (
                "an empty word",
                Box::new(|value| value["configs"][0]["letters"][0]["word"] = "".into()),
                "at configs.0.letters.0.word: expected a text",
            ),
            (
                "a certificate twice",
                Box::new(|value| {
                    value["configs"][0]["letters"][0]["certificates"] =
                        serde_json::json!(["b", "b"])
                }),
                "at configs.0.letters.0.certificates.1: the certificate 0062 is listed twice",
            ),
            (
                "an empty certificate",
                Box::new(|value| {
                    value["configs"][0]["letters"][0]["certificates"] = serde_json::json!([""])
                }),
                "at configs.0.letters.0.certificates.0: expected a text",
            ),
            (
                "a witness twice",
                Box::new(|value| {
                    value["configs"][0]["letters"][0]["witnesses"] = serde_json::json!(["ba", "ba"])
                }),
                "at configs.0.letters.0.witnesses.1: the witness 0062 0061 is listed twice",
            ),
            (
                "an empty witness",
                Box::new(|value| {
                    value["configs"][0]["letters"][0]["witnesses"] = serde_json::json!([""])
                }),
                "at configs.0.letters.0.witnesses.0: expected a text, got the empty string",
            ),
            (
                "a letter without its witnesses",
                Box::new(|value| {
                    value["configs"][0]["letters"][0]
                        .as_object_mut()
                        .expect("an object")
                        .remove("witnesses");
                }),
                "missing [\"witnesses\"]",
            ),
            (
                "an extra text twice",
                Box::new(|value| {
                    value["configs"][0]["extra_texts"] = serde_json::json!(["ba", "ba"])
                }),
                "at configs.0.extra_texts.1: the text 0062 0061 is listed twice",
            ),
            (
                "a join row in neither table",
                Box::new(|value| {
                    value["configs"][0]["joins"][0]["old"] = false.into();
                    value["configs"][0]["joins"][0]["new"] = false.into();
                }),
                "at configs.0.joins.0: the join row a + b is in neither table",
            ),
            (
                "an inventory text for a row only the old table holds",
                Box::new(|value| value["configs"][0]["joins"][0]["new"] = false.into()),
                "at configs.0.joins.0.inventory: the join row a + b has an inventory text but the new table does not hold it",
            ),
            (
                "an empty extra text",
                Box::new(|value| {
                    value["configs"][0]["extra_texts"] = serde_json::json!(["ba", ""])
                }),
                "at configs.0.extra_texts.1: expected a text, got the empty string",
            ),
            (
                "a join row twice",
                Box::new(|value| {
                    let row = value["configs"][0]["joins"][0].clone();
                    value["configs"][0]["joins"]
                        .as_array_mut()
                        .expect("a list")
                        .push(row);
                }),
                "at configs.0.joins.1: the join row a + b is listed twice",
            ),
            (
                "an empty inventory text",
                Box::new(|value| value["configs"][0]["joins"][0]["inventory"] = "".into()),
                "at configs.0.joins.0.inventory: expected a text",
            ),
            (
                "a held flag that is not a boolean",
                Box::new(|value| value["configs"][0]["joins"][0]["new"] = 0.into()),
                "at configs.0.joins.0.new: expected a boolean",
            ),
        ];
        for (what, mutate, fragment) in cases {
            let mut value = whole_request();
            mutate(&mut value);
            let error = parse_request(&value.to_string())
                .expect_err(what)
                .to_string();
            assert!(error.contains(fragment), "{what}: {error}");
        }
        assert!(
            parse_request("not json")
                .expect_err("not JSON")
                .to_string()
                .starts_with("not an ams-review-scan-request/3 request")
        );
    }

    /// A feature HarfBuzz cannot read is refused when the request is prepared, naming its configuration.
    #[test]
    fn a_feature_harfbuzz_cannot_read_is_refused() {
        let mut refused = request(6, 0, vec![config("ss03", Vec::new(), &[], Vec::new())]);
        refused.configs[0].features = vec!["=".to_owned()];
        let error = Scan::new(&refused).err().expect("an unreadable tag");
        assert!(error.starts_with("ss03: HarfBuzz cannot read"), "{error}");
    }

    /// Two join rows of different spelling groups that try one text shape it once each, and the configuration counts it once, as it counts each distinct text its join search shaped: the first row's inventory text holds it, the second's does not, and neither has more to try.
    #[test]
    fn a_text_two_groups_shape_is_counted_once() {
        let shared = request(
            6,
            1,
            vec![config(
                "ss04",
                Vec::new(),
                &[],
                vec![
                    row(
                        ("g0", "g1.after"),
                        (false, true),
                        (Some("a"), Some("b")),
                        Some("ab"),
                    ),
                    row(("g1.after", "g0"), (false, true), (None, None), Some("ab")),
                ],
            )],
        );
        let answers = scanned(&shared, 2, CHUNK_TEXTS, &[]).expect("a clean scan");
        assert_eq!(
            answers[0].joins,
            vec![
                found(Some("ab"), Source::Inventory),
                found(None, Source::Candidate)
            ]
        );
        assert_eq!(answers[0].texts, 1);
    }

    /// Glyphs a stand-in hands back as they are.
    struct Fixed(Vec<Glyph>);

    impl Shape for Fixed {
        fn shape(
            &mut self,
            _side: usize,
            _features: &hb::Features,
            _text: &[u32],
            out: &mut Vec<Glyph>,
        ) -> Result<(), String> {
            out.clone_from(&self.0);
            Ok(())
        }
    }

    /// A shaped run is refused, naming the configuration, the text and the font, for a nonzero y advance, a cluster below the one before it, and a glyph id outside the font's glyph order; a run with none of them is read into glyph names.
    #[test]
    fn a_run_shaper_shape_refuses_is_refused() {
        let scan = Scan::new(&request(
            6,
            0,
            vec![config("default", Vec::new(), &[], Vec::new())],
        ))
        .expect("a prepared request");
        let glyph = |id: u32, cluster: u32| Glyph {
            id,
            cluster,
            x_advance: 100,
            y_advance: 0,
            x_offset: 0,
            y_offset: 0,
        };
        let refusal = |glyphs: Vec<Glyph>| {
            Worker::new(Fixed(glyphs))
                .shape(&scan, &scan.configs[0], &text("ab"))
                .expect_err("a refused run")
        };
        let prefix = "default: shaping 0061 0062 in the before font: ";
        assert_eq!(
            refusal(vec![Glyph {
                y_advance: 5,
                ..glyph(0, 0)
            }]),
            format!("{prefix}glyph id 0 has a nonzero y advance")
        );
        assert_eq!(
            refusal(vec![glyph(0, 1), glyph(1, 0)]),
            format!("{prefix}cluster 0 follows a greater one")
        );
        assert_eq!(
            refusal(vec![glyph(0, 0), glyph(8, 1)]),
            format!("{prefix}glyph id 8 is outside the font's glyph order")
        );
        let mut worker = Worker::new(Fixed(vec![glyph(0, 0), glyph(7, 0)]));
        worker
            .shape(&scan, &scan.configs[0], &text("ab"))
            .expect("a run within the order");
        let names: Vec<&str> = worker.runs[1]
            .names
            .iter()
            .map(|&id| scan.names.name(id))
            .collect();
        assert_eq!(names, ["g0", "g2_g3"]);
    }
}
