//! The `data-expect` checker: shapes a pin's runs with HarfBuzz and checks the glyphs and junctions against the pin, reading only the font and the glyph-facts sidecar the build writes beside it. Its failures and faults are messages a pin's author reads, each quoting text, glyph names and lists as [`crate::pystr`] says.
//!
//! What the checker reads, and from where:
//!
//! - **A junction** from the font's GPOS `curs` lookups ([`crate::layout::JunctionClassifier`]) and HarfBuzz's clusters ([`CheckFont::junctions`]): two characters in one cluster are a ligature, and two glyphs are joined at each height where the left has an exit and the right an entry in that height's lookup. The shaper keeps HarfBuzz's default cluster level, so a variation selector shares its letter's cluster.
//! - **A token's glyph** is the first glyph of the cluster that covers the token's first character, so a variation selector's leftover glyph or a mark in that cluster does not stand in for the letter, and neither shifts the tokens after it.
//! - **A glyph's base, stance, entry and exit heights, adjustments and copy** from its name ([`GlyphName::parse`]), which is a cell label (`engine/pipeline/settle.py`'s `cell_label`) or the name of a raw cmap glyph or one of its copies.
//! - **A trait, a bound bitmap, and whether the glyph draws the isolated cell** from the glyph-facts sidecar ([`read_glyph_facts`], which `engine/pipeline/glyph_facts.py` writes).
//!
//! The modifier vocabulary is [`modifier_holds`]'s, which `doc/data-expect.md` documents. A modifier outside it is an error, never a pass, and a pending pin does not excuse one.
//!
//! A `|` between two Quikscript letters asserts a break and, on a font checked for its joins, that each letter beside it shapes as it does when the text is split there into separate buffers ([`check_break_isolation`]): the same outline at the same offsets and advance, both shaped with `kern` off, since a kern pair is the space the font puts between the two letters at that break. A `?` between two letters that do not join asserts the same, and `|?|` asserts the break alone. A font checked for glyph identity only (the Junior, or a font given with `--glyphs-only`) holds every connection a maybe.
//!
//! A shaping that moves a glyph vertically or gives clusters out of order is refused ([`shaped_from_slots`]); [`check_pin`] reports it as the pin's [`Status::Error`].

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;

use ams_kernel::emit::json_string;
use serde_json::Value;
use skrifa::MetadataProvider;
use skrifa::instance::{LocationRef, Size};
use skrifa::outline::{DrawSettings, OutlinePen};

use crate::expect::{Connection, Grammar, Kind, Readings, Token, token_char_spans};
use crate::hb::{self, ClusterLevel};
use crate::layout::{self, JunctionClassifier, LayoutTable};
use crate::pins::{PartitionedRun, Pin, RunFont};
use crate::pystr::{repr, repr_int_tuple, repr_list};

/// The `format` of a glyph-facts sidecar, which `engine/pipeline/glyph_facts.py` writes as its `GLYPH_FACTS_FORMAT`.
pub const GLYPH_FACTS_FORMAT: &str = "ams-glyph-facts/1";

/// The traits every font knows, whether or not it has a sidecar.
const TRAITS: [&str; 2] = ["half", "alt"];

/// The suffix of a raw glyph's locked copy, and the adjustment of a cell's locked form.
const RAW_LOCKED_SUFFIX: &str = "noentry";
const LOCKED_ADJUSTMENT: &str = "locked";

/// A pin's `space` token stands for a space or a ZWNJ, and the engine's fonts give a ZWNJ its own glyph.
const SPACE_EQUIVALENTS: [&str; 2] = ["space", "uni200C"];

/// What a glyph's name does not say: its stance's traits, the bound bitmap it draws, and whether it draws the isolated cell.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct GlyphFacts {
    pub traits: BTreeSet<String>,
    pub bitmap: Option<String>,
    pub isolated: bool,
}

/// Reads a glyph-facts sidecar into each glyph's facts: an object with `format` ([`GLYPH_FACTS_FORMAT`]) and `glyphs`, each glyph's entry an object of the optional keys `traits` (a list of strings), `bitmap` (a string) and `isolated` (a boolean), as `glyph_facts.py` writes them. Anything else is refused.
pub fn read_glyph_facts(path: &Path) -> Result<HashMap<String, GlyphFacts>, String> {
    let shown = path.display();
    let text = std::fs::read_to_string(path).map_err(|error| format!("{shown}: {error}"))?;
    let document: Value =
        serde_json::from_str(&text).map_err(|error| format!("{shown}: not JSON: {error}"))?;
    let refuse = || format!("{shown} is not an {GLYPH_FACTS_FORMAT} document");
    let Value::Object(top) = &document else {
        return Err(refuse());
    };
    if top.get("format").and_then(Value::as_str) != Some(GLYPH_FACTS_FORMAT) || top.len() != 2 {
        return Err(refuse());
    }
    let glyphs = top
        .get("glyphs")
        .and_then(Value::as_object)
        .ok_or_else(refuse)?;
    let mut facts = HashMap::with_capacity(glyphs.len());
    for (name, entry) in glyphs {
        let refuse_entry = || {
            format!("{shown}: the facts of {name} are not an object of traits, bitmap and isolated")
        };
        let entry = entry.as_object().ok_or_else(refuse_entry)?;
        let mut fact = GlyphFacts::default();
        for (key, value) in entry {
            match (key.as_str(), value) {
                ("traits", Value::Array(traits)) => {
                    for trait_name in traits {
                        fact.traits
                            .insert(trait_name.as_str().ok_or_else(refuse_entry)?.to_owned());
                    }
                }
                ("bitmap", Value::String(bitmap)) => fact.bitmap = Some(bitmap.clone()),
                ("isolated", Value::Bool(isolated)) => fact.isolated = *isolated,
                _ => return Err(refuse_entry()),
            }
        }
        facts.insert(name.clone(), fact);
    }
    Ok(facts)
}

/// A height in a glyph's name or a modifier, its decimal digits without leading zeros, so two compare equal exactly when they name the same number.
fn height_digits(digits: &str) -> Option<String> {
    if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    let trimmed = digits.trim_start_matches('0');
    Some(if trimmed.is_empty() { "0" } else { trimmed }.to_owned())
}

/// `ss\d\d`.
fn is_set(part: &str) -> bool {
    part.len() == 4
        && part.starts_with("ss")
        && part.bytes().skip(2).all(|byte| byte.is_ascii_digit())
}

/// `ss\d\d(?:_ss\d\d)*`.
fn is_copy_features(part: &str) -> bool {
    part.split('_').all(is_set)
}

/// `(en|ex)-y(\d+)`: the side and the height.
fn height_part(part: &str) -> Option<(&str, String)> {
    let (side, digits) = part
        .strip_prefix("en-y")
        .map(|digits| ("en", digits))
        .or_else(|| part.strip_prefix("ex-y").map(|digits| ("ex", digits)))?;
    Some((side, height_digits(digits)?))
}

/// Whether `part` is a prefix in `prefixes` followed by `-` and digits.
fn is_numbered(part: &str, prefixes: &[&str]) -> bool {
    prefixes.iter().any(|prefix| {
        part.strip_prefix(prefix)
            .and_then(|rest| rest.strip_prefix('-'))
            .is_some_and(|digits| height_digits(digits).is_some())
    })
}

/// `(?:en-(?:ext|con|trim)|ex-(?:ext|con))-\d+`.
fn is_adjustment(part: &str) -> bool {
    is_numbered(part, &["en-ext", "en-con", "en-trim", "ex-ext", "ex-con"])
}

/// `(?:en|ex)-ext-\d+`.
fn is_extension(part: &str) -> bool {
    is_numbered(part, &["en-ext", "ex-ext"])
}

/// A compiled glyph's name, parsed ([`GlyphName::parse`]). `base` is the rune (`qsMay`, `qsDay_qsUtter`) or, for a glyph outside the runes, the name up to its first dot. A cell's name gives its `stance`, its `entry` and `exit` heights and its `adjustments`; a raw glyph (the bare cmap glyph and its marker, ss10 and locked copies) has no stance. `features` holds the stylistic sets a raw copy stands for (`qsTea.ss03_ss05`) or the cosmetic set a cell's copy is drawn for (`qsOwe.sole.ss06`). `locked` is a cell's `locked` adjustment or a raw glyph's locked copy (`qsMay.noentry`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GlyphName {
    pub name: String,
    pub base: String,
    pub stance: Option<String>,
    pub entry: Option<String>,
    pub exit: Option<String>,
    pub adjustments: Vec<String>,
    pub features: Vec<String>,
    pub locked: bool,
}

impl GlyphName {
    /// Parses a compiled glyph's name. A rune glyph's name (one that starts with `qs`) is a raw glyph's or a cell's, told apart by its second dot-separated part, since no stance is named `noentry` or `ssNN`. A raw glyph's name is the bare rune, then the stylistic sets of a marker or ss10 copy (`ss` and two digits, several joined by `_`), then `noentry` on a locked copy, and nothing after. A cell's name is its label, `rune.stance[.en-yN][.ex-yN][.adjustment…]`, with a cosmetic copy's set (`ss` and two digits) last; a height part elsewhere among the adjustments is refused. A bare rune is a raw glyph with no copy, and a glyph outside the runes is its name up to the first dot with nothing else read. Returns the message for a rune glyph's name that fits neither form.
    pub fn parse(name: &str) -> Result<Self, String> {
        let parts: Vec<&str> = name.split('.').collect();
        let (base, rest) = (parts[0], &parts[1..]);
        let mut parsed = Self {
            name: name.to_owned(),
            base: base.to_owned(),
            stance: None,
            entry: None,
            exit: None,
            adjustments: Vec::new(),
            features: Vec::new(),
            locked: false,
        };
        if !base.starts_with("qs") || rest.is_empty() {
            return Ok(parsed);
        }
        if is_copy_features(rest[0]) || rest[0] == RAW_LOCKED_SUFFIX {
            let mut index = 0;
            if is_copy_features(rest[0]) {
                parsed.features = rest[0].split('_').map(str::to_owned).collect();
                index = 1;
            }
            if rest.get(index) == Some(&RAW_LOCKED_SUFFIX) {
                parsed.locked = true;
                index += 1;
            }
            if index != rest.len() {
                return Err(format!(
                    "{} is a raw glyph's copy with parts after its sets and lock",
                    repr(name)
                ));
            }
            return Ok(parsed);
        }
        parsed.stance = Some(rest[0].to_owned());
        let mut index = 1;
        if let Some(("en", height)) = rest.get(index).and_then(|part| height_part(part)) {
            parsed.entry = Some(height);
            index += 1;
        }
        if let Some(("ex", height)) = rest.get(index).and_then(|part| height_part(part)) {
            parsed.exit = Some(height);
            index += 1;
        }
        let mut tail = &rest[index..];
        if let Some((last, before)) = tail.split_last()
            && is_set(last)
        {
            parsed.features = vec![(*last).to_owned()];
            tail = before;
        }
        if tail.iter().any(|part| height_part(part).is_some()) {
            return Err(format!(
                "{} names a height out of the label's order",
                repr(name)
            ));
        }
        parsed.adjustments = tail.iter().map(|part| (*part).to_owned()).collect();
        parsed.locked = parsed
            .adjustments
            .iter()
            .any(|part| part == LOCKED_ADJUSTMENT);
        Ok(parsed)
    }

    /// The parse as one JSON object: `base`, `stance` (a string or null), `entry` and `exit` (a whole number or null), `adjustments` and `features` (lists of strings) and `locked` (a boolean), in that order.
    pub fn json(&self) -> String {
        let text = |value: &Option<String>| {
            value
                .as_deref()
                .map_or_else(|| "null".to_owned(), json_string)
        };
        let height = |value: &Option<String>| value.clone().unwrap_or_else(|| "null".to_owned());
        format!(
            "{{\"base\":{},\"stance\":{},\"entry\":{},\"exit\":{},\"adjustments\":{},\"features\":{},\"locked\":{}}}",
            json_string(&self.base),
            text(&self.stance),
            height(&self.entry),
            height(&self.exit),
            json_list(&self.adjustments),
            json_list(&self.features),
            self.locked
        )
    }
}

/// A list of strings as one JSON array.
pub fn json_list<S: AsRef<str>>(items: &[S]) -> String {
    let parts: Vec<String> = items
        .iter()
        .map(|item| json_string(item.as_ref()))
        .collect();
    format!("[{}]", parts.join(","))
}

/// One step of a glyph's outline as the pen draws it, which the break-isolation check compares glyph by glyph.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Segment {
    Move(f32, f32),
    Line(f32, f32),
    Quad(f32, f32, f32, f32),
    Curve(f32, f32, f32, f32, f32, f32),
    Close,
}

#[derive(Default)]
struct Recorder(Vec<Segment>);

impl OutlinePen for Recorder {
    fn move_to(&mut self, x: f32, y: f32) {
        self.0.push(Segment::Move(x, y));
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.0.push(Segment::Line(x, y));
    }
    fn quad_to(&mut self, cx0: f32, cy0: f32, x: f32, y: f32) {
        self.0.push(Segment::Quad(cx0, cy0, x, y));
    }
    fn curve_to(&mut self, cx0: f32, cy0: f32, cx1: f32, cy1: f32, x: f32, y: f32) {
        self.0.push(Segment::Curve(cx0, cy0, cx1, cy1, x, y));
    }
    fn close(&mut self) {
        self.0.push(Segment::Close);
    }
}

/// One shaped run: each slot's glyph id, cluster, and `(x offset, y offset, x advance)`.
pub struct Shaped {
    pub ids: Vec<u32>,
    pub clusters: Vec<u32>,
    pub positions: Vec<(i32, i32, i32)>,
}

/// One slot as HarfBuzz shapes it, its y advance included, which [`shaped_from_slots`] reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ShapedSlot {
    pub id: u32,
    pub cluster: u32,
    pub x_offset: i32,
    pub y_offset: i32,
    pub x_advance: i32,
    pub y_advance: i32,
}

impl ShapedSlot {
    fn of(glyph: &hb::Glyph) -> Self {
        Self {
            id: glyph.id,
            cluster: glyph.cluster,
            x_offset: glyph.x_offset,
            y_offset: glyph.y_offset,
            x_advance: glyph.x_advance,
            y_advance: glyph.y_advance,
        }
    }
}

/// The run `slots` shape `text` into: each slot's glyph id, cluster and position. Refused ([`Stop::Refused`]) when a slot moves vertically (`nonzero y_advance shaping 'text'`), and then when the clusters run backward (`non-monotonic clusters shaping 'text': (clusters)`).
pub fn shaped_from_slots(text: &[char], slots: &[ShapedSlot]) -> Result<Shaped, Stop> {
    let shown: String = text.iter().collect();
    if slots.iter().any(|slot| slot.y_advance != 0) {
        return Err(Stop::Refused(format!(
            "nonzero y_advance shaping {}",
            repr(&shown)
        )));
    }
    let shaped = Shaped {
        ids: slots.iter().map(|slot| slot.id).collect(),
        clusters: slots.iter().map(|slot| slot.cluster).collect(),
        positions: slots
            .iter()
            .map(|slot| (slot.x_offset, slot.y_offset, slot.x_advance))
            .collect(),
    };
    if shaped.clusters.windows(2).any(|pair| pair[1] < pair[0]) {
        return Err(Stop::Refused(format!(
            "non-monotonic clusters shaping {}: {}",
            repr(&shown),
            repr_int_tuple(&shaped.clusters)
        )));
    }
    Ok(shaped)
}

/// Why a check stopped short of an answer: a modifier outside the vocabulary or a fact the font has no sidecar for (`Unknown`), a pin that does not fit its text (`Structural`), or a shaping the checker refuses (`Refused`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Stop {
    Unknown(String),
    Structural(String),
    Refused(String),
}

/// One font as the checker reads it: a shaper at HarfBuzz's default cluster level, the glyph order, its joins when the checker reads them (`cursive`), its GSUB feature tags, its outlines for the isolation check, drawn as asked, and the glyph-facts sidecar when one is given.
pub struct CheckFont {
    file_name: String,
    data: Vec<u8>,
    shaper: hb::Shaper,
    glyph_names: Vec<String>,
    classifier: Option<JunctionClassifier>,
    feature_tags: HashSet<String>,
    outlines: HashMap<u32, Vec<Segment>>,
    facts: Option<HashMap<String, GlyphFacts>>,
    bitmaps: HashSet<String>,
    traits: HashSet<String>,
}

/// The last slot whose cluster is at or before `position`: the glyph that holds that character, as the left side of the junction after it. A position no slot covers is an error.
fn last_covering(clusters: &[u32], position: usize) -> Result<usize, String> {
    let mut covering = None;
    for (index, cluster) in clusters.iter().enumerate() {
        if *cluster as usize <= position {
            covering = Some(index);
        } else {
            break;
        }
    }
    covering.ok_or_else(|| {
        format!(
            "no glyph covers input position {position} (clusters={})",
            repr_int_tuple(clusters)
        )
    })
}

/// The first slot of the cluster [`last_covering`] finds: the glyph that holds that character, as the right side of the junction before it.
fn first_covering(clusters: &[u32], position: usize) -> Result<usize, String> {
    let last = last_covering(clusters, position)?;
    let mut first = last;
    while first > 0 && clusters[first - 1] == clusters[last] {
        first -= 1;
    }
    Ok(first)
}

impl CheckFont {
    /// Opens the font at `path`: its glyph order and GSUB features, with its joins read from its `curs` lookups when `cursive` (refused as [`JunctionClassifier::new`] says when they are not what the checker reads), and the glyph-facts sidecar at `glyph_facts` when one is given.
    pub fn open(path: &Path, glyph_facts: Option<&Path>, cursive: bool) -> Result<Self, String> {
        let shown = path.display();
        let data = std::fs::read(path).map_err(|error| format!("{shown}: {error}"))?;
        let (glyph_names, classifier, feature_tags) = {
            let font = read_fonts::FontRef::new(&data)
                .map_err(|error| format!("{shown}: not a font: {error}"))?;
            let glyph_names =
                layout::glyph_order(&font).map_err(|error| format!("{shown}: {error}"))?;
            let classifier = if cursive {
                Some(JunctionClassifier::new(&font).map_err(|error| format!("{shown}: {error}"))?)
            } else {
                None
            };
            let feature_tags: HashSet<String> = layout::feature_tags(&font, LayoutTable::Gsub)
                .map_err(|error| format!("{shown}: {error}"))?
                .into_iter()
                .collect();
            (glyph_names, classifier, feature_tags)
        };
        let shaper = hb::Shaper::open(path, ClusterLevel::MonotoneGraphemes)?;
        if shaper.glyph_count() as usize != glyph_names.len() {
            return Err(format!(
                "{shown}: HarfBuzz counts {} glyphs where the CFF charset names {}",
                shaper.glyph_count(),
                glyph_names.len()
            ));
        }
        let facts = glyph_facts.map(read_glyph_facts).transpose()?;
        let mut traits: HashSet<String> = TRAITS.iter().map(|name| (*name).to_owned()).collect();
        let mut bitmaps = HashSet::new();
        for fact in facts.iter().flat_map(HashMap::values) {
            traits.extend(fact.traits.iter().cloned());
            bitmaps.extend(
                fact.bitmap
                    .iter()
                    .filter(|bitmap| !bitmap.is_empty())
                    .cloned(),
            );
        }
        Ok(Self {
            file_name: path
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_default(),
            data,
            shaper,
            glyph_names,
            classifier,
            feature_tags,
            outlines: HashMap::new(),
            facts,
            bitmaps,
            traits,
        })
    }

    /// Whether the checker reads this font's joins.
    pub fn cursive(&self) -> bool {
        self.classifier.is_some()
    }

    /// The name of the glyph `id`, or the empty string for an id past the glyph order.
    pub fn name(&self, id: u32) -> &str {
        self.glyph_names.get(id as usize).map_or("", String::as_str)
    }

    fn names(&self, shaped: &Shaped) -> Vec<&str> {
        shaped.ids.iter().map(|id| self.name(*id)).collect()
    }

    /// Shapes `text` with the features `on` turned on, then `kern` off when `kern_off`, refusing a slot with a y advance and clusters out of order ([`shaped_from_slots`]).
    pub fn shape(&mut self, text: &[char], on: &[String], kern_off: bool) -> Result<Shaped, Stop> {
        let on: Vec<&str> = on.iter().map(String::as_str).collect();
        let off: &[&str] = if kern_off { &["kern"] } else { &[] };
        let features = hb::Features::new(&on, off).map_err(Stop::Refused)?;
        let points: Vec<u32> = text.iter().map(|ch| u32::from(*ch)).collect();
        // The one call into HarfBuzz's shaping, and the one place its slots become `ShapedSlot`s.
        let mut glyphs = Vec::new();
        self.shaper
            .shape(&points, &features, &mut glyphs)
            .map_err(Stop::Refused)?;
        let slots: Vec<ShapedSlot> = glyphs.iter().map(ShapedSlot::of).collect();
        shaped_from_slots(text, &slots)
    }

    /// The junction between each pair of adjacent characters: `lig` inside one glyph, and otherwise the joined heights (`y0+y5`) or `break`. A font whose joins the checker does not read has none, so every junction between two glyphs is a break.
    pub fn junctions(&self, shaped: &Shaped, length: usize) -> Result<Vec<String>, String> {
        let mut junctions = Vec::with_capacity(length.saturating_sub(1));
        for k in 0..length.saturating_sub(1) {
            let left = last_covering(&shaped.clusters, k)?;
            let right_last = last_covering(&shaped.clusters, k + 1)?;
            if left == right_last {
                junctions.push("lig".to_owned());
                continue;
            }
            let Some(classifier) = &self.classifier else {
                junctions.push("break".to_owned());
                continue;
            };
            let right = first_covering(&shaped.clusters, k + 1)?;
            junctions.push(classifier.classify(shaped.ids[left], shaped.ids[right]));
        }
        Ok(junctions)
    }

    /// The glyph's outline as the pen draws it, drawn once.
    pub fn outline(&mut self, id: u32) -> Result<&[Segment], Stop> {
        if !self.outlines.contains_key(&id) {
            let font = skrifa::FontRef::new(&self.data)
                .map_err(|error| Stop::Refused(format!("{}: {error}", self.file_name)))?;
            let mut recorder = Recorder::default();
            if let Some(glyph) = font.outline_glyphs().get(skrifa::GlyphId::new(id)) {
                glyph
                    .draw(
                        DrawSettings::unhinted(Size::unscaled(), LocationRef::default()),
                        &mut recorder,
                    )
                    .map_err(|error| {
                        Stop::Refused(format!(
                            "{}: glyph {} does not draw: {error}",
                            self.file_name,
                            self.name(id)
                        ))
                    })?;
            }
            self.outlines.insert(id, recorder.0);
        }
        Ok(&self.outlines[&id])
    }

    /// The sidecar's facts of the glyph `name`, or `None` when the font has no sidecar or the sidecar has no entry for it.
    pub fn glyph_facts(&self, name: &str) -> Option<&GlyphFacts> {
        self.facts.as_ref()?.get(name)
    }

    /// Whether the font was given a glyph-facts sidecar.
    pub fn has_sidecar(&self) -> bool {
        self.facts.is_some()
    }

    fn needs_facts(&self, modifier: &str) -> Result<(), Stop> {
        if self.facts.is_none() {
            return Err(Stop::Unknown(format!(
                "modifier .{modifier} is read from the glyph-facts sidecar, and {} has none",
                self.file_name
            )));
        }
        Ok(())
    }
}

/// Whether `modifier` (without its `!`) holds of the shaped glyph. The vocabulary, in the order it is read: a trait (`half`, `alt`, or one the sidecar names), read from the sidecar; `entry` and `exit`; `en-yN` and `ex-yN`; `extended`, any `en-ext-N` or `ex-ext-N` adjustment; `en-ext-N`, `ex-ext-N`, `en-con-N`, `ex-con-N` and `en-trim-N`, that adjustment; `locked`, the ZWNJ-locked form; and a bound bitmap the sidecar names. Anything else, and a trait or bitmap on a font without a sidecar, is [`Stop::Unknown`].
pub fn modifier_holds(font: &CheckFont, glyph: &GlyphName, modifier: &str) -> Result<bool, Stop> {
    if font.traits.contains(modifier) {
        font.needs_facts(modifier)?;
        return Ok(font
            .glyph_facts(&glyph.name)
            .is_some_and(|facts| facts.traits.contains(modifier)));
    }
    if modifier == "entry" {
        return Ok(glyph.entry.is_some());
    }
    if modifier == "exit" {
        return Ok(glyph.exit.is_some());
    }
    if let Some((side, height)) = height_part(modifier) {
        let glyph_height = if side == "en" {
            &glyph.entry
        } else {
            &glyph.exit
        };
        return Ok(glyph_height.as_ref() == Some(&height));
    }
    if modifier == "extended" {
        return Ok(glyph.adjustments.iter().any(|part| is_extension(part)));
    }
    if is_adjustment(modifier) {
        return Ok(glyph.adjustments.iter().any(|part| part == modifier));
    }
    if modifier == LOCKED_ADJUSTMENT {
        return Ok(glyph.locked);
    }
    if font.bitmaps.contains(modifier) {
        return Ok(font
            .glyph_facts(&glyph.name)
            .is_some_and(|facts| facts.bitmap.as_deref() == Some(modifier)));
    }
    Err(Stop::Unknown(format!(
        "unknown modifier .{modifier}: doc/data-expect.md lists the vocabulary (`pin_check::modifier_holds`)"
    )))
}

fn expected_base(token: &Token) -> String {
    match &token.lig_base {
        Some(partner) => format!("{}_{partner}", token.base),
        None => token.base.clone(),
    }
}

fn base_matches(expected: &str, base: &str) -> bool {
    base == expected || (expected == "space" && SPACE_EQUIVALENTS.contains(&base))
}

/// The heights a junction joins at.
fn heights(junction: &str) -> Vec<i64> {
    if !junction.starts_with('y') {
        return Vec::new();
    }
    junction
        .split('+')
        .filter_map(|part| part.get(1..).and_then(|digits| digits.parse().ok()))
        .collect()
}

/// Checks one reading of a run's tokens and connections against its shaping, and returns the first failure, or `None`: each token's glyph, its base, its `.∅`, its modifiers and, for a ligature, one glyph across its characters, in token order, then each connection in order. A reading whose tokens do not cover the text is [`Stop::Structural`].
fn try_reading(
    font: &CheckFont,
    text: &[char],
    shaped: &Shaped,
    junctions: &[String],
    tokens: &[Token],
    connections: &[Connection],
) -> Result<Option<String>, Stop> {
    let spans = token_char_spans(text, tokens).map_err(Stop::Structural)?;
    for (i, token) in tokens.iter().enumerate() {
        let (start, end) = spans[i];
        let glyph_name = font
            .name(shaped.ids[first_covering(&shaped.clusters, start).map_err(Stop::Structural)?]);
        let glyph = GlyphName::parse(glyph_name).map_err(Stop::Structural)?;
        let expected = expected_base(token);
        if !base_matches(&expected, &glyph.base) {
            return Ok(Some(format!(
                "Glyph {i}: expected base {expected}, got {}",
                repr(glyph_name)
            )));
        }
        if token.exact_glyph {
            let facts = font.glyph_facts(glyph_name);
            if font.facts.is_none() {
                return Err(Stop::Unknown(format!(
                    "modifier .∅ is read from the glyph-facts sidecar, and {} has none",
                    font.file_name
                )));
            }
            if !facts.is_some_and(|facts| facts.isolated) {
                return Ok(Some(format!(
                    "Glyph {i}: expected the isolated form of {expected}, got {}",
                    repr(glyph_name)
                )));
            }
        }
        for modifier in &token.variants {
            if !modifier_holds(font, &glyph, modifier)? {
                return Ok(Some(format!(
                    "Glyph {i}: expected .{modifier} on {}",
                    repr(glyph_name)
                )));
            }
        }
        for modifier in &token.neg_variants {
            if modifier_holds(font, &glyph, modifier)? {
                return Ok(Some(format!(
                    "Glyph {i}: .{modifier} must not hold on {}",
                    repr(glyph_name)
                )));
            }
        }
        // A span covers at least the token's first character, so `end - 1` is never before `start`.
        let last = end - 1;
        if let Some((k, junction)) = (start..last)
            .zip(&junctions[start..last])
            .find(|(_, junction)| *junction != "lig")
        {
            return Ok(Some(format!(
                "Glyph {i}: expected one ligature glyph, got a {} junction at character {k}",
                repr(junction)
            )));
        }
    }
    for (i, connection) in connections.iter().enumerate() {
        let index = spans[i + 1].0 - 1;
        let junction = &junctions[index];
        let left = font
            .name(shaped.ids[last_covering(&shaped.clusters, index).map_err(Stop::Structural)?]);
        let right = font.name(
            shaped.ids[last_covering(&shaped.clusters, index + 1).map_err(Stop::Structural)?],
        );
        let joined = heights(junction);
        let failure = match connection.kind {
            Kind::Maybe => None,
            Kind::Break | Kind::BreakNoIsolation => (junction != "break").then(|| {
                format!(
                    "Connection {i}: expected break between {left} and {right}, got {}",
                    repr(junction)
                )
            }),
            Kind::Join => joined.is_empty().then(|| {
                format!(
                    "Connection {i}: expected join between {left} and {right}, got {}",
                    repr(junction)
                )
            }),
            Kind::Height => {
                let y = connection.y.unwrap_or_default();
                (!joined.contains(&y)).then(|| {
                    format!(
                        "Connection {i}: expected join at y={y} between {left} and {right}, got {}",
                        repr(junction)
                    )
                })
            }
        };
        if failure.is_some() {
            return Ok(failure);
        }
    }
    Ok(None)
}

/// The slots of `shaped` whose cluster, offset by `offset`, falls in `span`.
fn token_glyphs(shaped: &Shaped, span: (usize, usize), offset: usize) -> Vec<usize> {
    (0..shaped.clusters.len())
        .filter(|&index| {
            let at = shaped.clusters[index] as usize + offset;
            span.0 <= at && at < span.1
        })
        .collect()
}

/// A slot as the isolation check's message lists it: `(name, (x_offset, y_offset, x_advance))`, the name quoted by [`repr`].
fn slot_repr(name: &str, position: (i32, i32, i32)) -> String {
    format!(
        "({}, ({}, {}, {}))",
        repr(name),
        position.0,
        position.1,
        position.2
    )
}

fn slots_repr(slots: &[(u32, String, (i32, i32, i32))]) -> String {
    let parts: Vec<String> = slots
        .iter()
        .map(|(_, name, position)| slot_repr(name, *position))
        .collect();
    format!("[{}]", parts.join(", "))
}

/// Why a letter beside a non-join shapes differently when the run is split there, or `None`. A non-join is a `break` between two Quikscript letter tokens, or a `maybe` between two whose junction is a break; the run is reshaped with a buffer boundary at every non-join, and each letter beside one must have the same outlines and the same offsets and advances, both shapings with `kern` off. Boundary tokens (a space, a ZWNJ, an escaped character) are left out, since the font may change a letter beside them.
fn check_break_isolation(
    font: &mut CheckFont,
    text: &[char],
    junctions: &[String],
    tokens: &[Token],
    connections: &[Connection],
    features: &[String],
) -> Result<Option<String>, Stop> {
    let is_letter = |token: &Token| token.base.starts_with("qs");
    let spans = token_char_spans(text, tokens).map_err(Stop::Structural)?;
    let isolating: Vec<usize> = connections
        .iter()
        .enumerate()
        .filter(|(i, connection)| {
            is_letter(&tokens[*i])
                && is_letter(&tokens[i + 1])
                && (connection.kind == Kind::Break
                    || (connection.kind == Kind::Maybe && junctions[spans[i + 1].0 - 1] == "break"))
        })
        .map(|(i, _)| i)
        .collect();
    if isolating.is_empty() {
        return Ok(None);
    }
    let whole_run = font.shape(text, features, true)?;
    let cuts: BTreeSet<usize> = isolating.iter().map(|&i| spans[i + 1].0).collect();
    let mut bounds = vec![0];
    bounds.extend(cuts);
    bounds.push(text.len());
    let mut segments = Vec::with_capacity(bounds.len() - 1);
    for pair in bounds.windows(2) {
        segments.push((
            pair[0],
            font.shape(&text[pair[0]..pair[1]], features, true)?,
        ));
    }
    let collect = |font: &CheckFont, shaped: &Shaped, span: (usize, usize), offset: usize| {
        token_glyphs(shaped, span, offset)
            .into_iter()
            .map(|index| {
                (
                    shaped.ids[index],
                    font.name(shaped.ids[index]).to_owned(),
                    shaped.positions[index],
                )
            })
            .collect::<Vec<_>>()
    };
    for (number, &ci) in (1usize..).zip(&isolating) {
        for (side, ti) in [("left", ci), ("right", ci + 1)] {
            let whole = collect(font, &whole_run, spans[ti], 0);
            let mut alone = Vec::new();
            for (offset, segment) in &segments {
                alone.extend(collect(font, segment, spans[ti], *offset));
            }
            let named = |slots: &[(u32, String, (i32, i32, i32))]| {
                slots
                    .iter()
                    .map(|(_, name, position)| (name.clone(), *position))
                    .collect::<Vec<_>>()
            };
            if named(&whole) == named(&alone) {
                continue;
            }
            let mut same_outline = whole.len() == alone.len();
            if same_outline {
                for ((a, _, _), (b, _, _)) in whole.iter().zip(&alone) {
                    let first = font.outline(*a)?.to_vec();
                    if first != font.outline(*b)? {
                        same_outline = false;
                        break;
                    }
                }
            }
            let same_position = whole
                .iter()
                .map(|slot| slot.2)
                .eq(alone.iter().map(|slot| slot.2));
            if same_outline && same_position {
                continue;
            }
            let differs: Vec<&str> = [("outline", same_outline), ("position", same_position)]
                .into_iter()
                .filter(|(_, same)| !same)
                .map(|(part, _)| part)
                .collect();
            return Ok(Some(format!(
                "Break #{number} (between tokens {ci} and {}): {side} glyph differs in isolation ({}) —\n  whole run: {}\n  split:     {}\nA non-joining pair must shape the same when split. A contextual lookup reads across the break.",
                ci + 1,
                differs.join(" + "),
                slots_repr(&whole),
                slots_repr(&alone),
            )));
        }
    }
    Ok(None)
}

/// Checks one run of a pin against its shaping in `font`, and returns why it fails, or `None`. A run with no text passes. A feature the run turns on that the font lacks fails the run before it is shaped. Otherwise each reading of the run's maybe-ligatures ([`Readings`]) is tried in order, every connection a maybe on a font checked for glyph identity only; the first that matches passes the run, unless the break-isolation check then fails it, and when none matches the failure lists every reading's. A reading that does not fit the text lists as `structural:`.
pub fn check_run(
    font: &mut CheckFont,
    run: &PartitionedRun,
    expect: &str,
) -> Result<Option<String>, Stop> {
    let text: Vec<char> = run.run.text.chars().collect();
    if text.is_empty() {
        return Ok(None);
    }
    let features = &run.run.features;
    let mut absent: Vec<&str> = features
        .iter()
        .filter(|tag| !font.feature_tags.contains(tag.as_str()))
        .map(String::as_str)
        .collect();
    absent.sort_unstable();
    if !absent.is_empty() {
        return Ok(Some(format!(
            "[{}] the font has no {}, which run {} of {} turns on",
            font.file_name,
            absent.join(", "),
            repr(&run.run.text),
            repr(expect)
        )));
    }
    let shaped = font.shape(&text, features, false)?;
    let junctions = font
        .junctions(&shaped, text.len())
        .map_err(Stop::Structural)?;
    let readings = Readings::new(&run.tokens, &run.connections).map_err(Stop::Structural)?;
    let names = repr_list(&font.names(&shaped));
    let mut errors = Vec::new();
    for combination in 0..readings.count() {
        let mut reading = readings.get(combination);
        if !font.cursive() {
            for connection in &mut reading.connections {
                *connection = Connection::of(Kind::Maybe);
            }
        }
        let error = match try_reading(
            font,
            &text,
            &shaped,
            &junctions,
            &reading.tokens,
            &reading.connections,
        ) {
            Ok(error) => error,
            Err(Stop::Structural(message)) => {
                errors.push(format!("structural: {message}"));
                continue;
            }
            Err(stop) => return Err(stop),
        };
        let Some(error) = error else {
            if !font.cursive() {
                return Ok(None);
            }
            let isolation = check_break_isolation(
                font,
                &text,
                &junctions,
                &reading.tokens,
                &reading.connections,
                features,
            )?;
            return Ok(isolation.map(|isolation| {
                format!(
                    "[{}] Isolation check failed for run {} in {} (shaped: {names}).\n{isolation}",
                    font.file_name,
                    repr(&run.run.text),
                    repr(expect)
                )
            }));
        };
        errors.push(error);
    }
    let listed: Vec<String> = errors
        .iter()
        .enumerate()
        .map(|(i, error)| format!("  Interpretation {}: {error}", i + 1))
        .collect();
    Ok(Some(format!(
        "[{}] No interpretation matched for run {} in {} (shaped: {names}; junctions: {}).\n{}",
        font.file_name,
        repr(&run.run.text),
        repr(expect),
        repr_list(&junctions),
        listed.join("\n")
    )))
}

/// A pin's status: `pass` or `fail`; `pending` for a pending pin that fails as expected and `pending-passes` for one that passes; `invalid` for a pin the vocabulary or the grammar rejects, pending or not; and `error` for a pin whose shaping the checker refuses.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    Pass,
    Fail,
    Pending,
    PendingPasses,
    Invalid,
    Error,
}

impl Status {
    pub fn name(self) -> &'static str {
        match self {
            Self::Pass => "pass",
            Self::Fail => "fail",
            Self::Pending => "pending",
            Self::PendingPasses => "pending-passes",
            Self::Invalid => "invalid",
            Self::Error => "error",
        }
    }
}

/// What [`check_pin`] found: the pin's failures, its vocabulary and structural faults (which no pending mark excuses), the runs it checked, and each skipped run's line. A refused shaping stops the pin: its message is the one error, and nothing else is kept.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Outcome {
    pub errors: Vec<String>,
    pub vocabulary: Vec<String>,
    pub checked_runs: usize,
    pub skipped_runs: Vec<String>,
    pub refused: bool,
}

impl Outcome {
    /// The pin's [`Status`]: `error` for a refused shaping, then `invalid` for any fault, then the pending pair for a pending pin, and `pass` or `fail` otherwise.
    pub fn status(&self, pin: &Pin) -> Status {
        if self.refused {
            Status::Error
        } else if !self.vocabulary.is_empty() {
            Status::Invalid
        } else if pin.pending.is_some() {
            if self.errors.is_empty() {
                Status::PendingPasses
            } else {
                Status::Pending
            }
        } else if self.errors.is_empty() {
            Status::Pass
        } else {
            Status::Fail
        }
    }
}

/// The fonts a pin's runs shape with, by run font, and the reason a run of a font that is not given is skipped.
pub struct Fonts {
    pub senior: Option<CheckFont>,
    pub junior: Option<CheckFont>,
    pub skip_reasons: Vec<(RunFont, String)>,
}

impl Fonts {
    fn font(&mut self, run_font: RunFont) -> Option<&mut CheckFont> {
        match run_font {
            RunFont::Senior => self.senior.as_mut(),
            RunFont::Junior => self.junior.as_mut(),
        }
    }

    fn skip_reason(&self, run_font: RunFont) -> String {
        self.skip_reasons
            .iter()
            .find(|(font, _)| *font == run_font)
            .map_or_else(
                || format!("no {} font", run_font.name()),
                |(_, reason)| reason.clone(),
            )
    }
}

/// Checks every run of `pin` against the font its run names, skipping a run whose font is not given. A pin that does not fit its text is one fault and nothing else is checked; a run's modifier outside the vocabulary or reading that does not fit is a fault of that run; a refused shaping stops the pin.
pub fn check_pin(grammar: &Grammar, fonts: &mut Fonts, pin: &Pin) -> Outcome {
    let mut outcome = Outcome::default();
    let runs = match pin.runs_with_tokens(grammar) {
        Ok(runs) => runs,
        Err(error) => {
            outcome.vocabulary.push(format!(
                "{}: {} does not fit its text: {error}",
                pin.source(),
                repr(&pin.expect)
            ));
            return outcome;
        }
    };
    for run in &runs {
        if run.run.text.is_empty() {
            continue;
        }
        let reason = fonts.skip_reason(run.run.font);
        let Some(font) = fonts.font(run.run.font) else {
            outcome.skipped_runs.push(format!(
                "{} run {}: {reason}",
                run.run.font.name(),
                repr(&run.run.text)
            ));
            continue;
        };
        outcome.checked_runs += 1;
        match check_run(font, run, &pin.expect) {
            Ok(None) => {}
            Ok(Some(error)) => outcome.errors.push(error),
            Err(Stop::Unknown(message)) => {
                outcome
                    .vocabulary
                    .push(format!("{}: {message}", pin.source()));
            }
            Err(Stop::Structural(message)) => outcome.vocabulary.push(format!(
                "{}: {} does not fit run {}: {message}",
                pin.source(),
                repr(&pin.expect),
                repr(&run.run.text)
            )),
            Err(Stop::Refused(message)) => {
                return Outcome {
                    errors: vec![message],
                    refused: true,
                    ..Outcome::default()
                };
            }
        }
    }
    outcome
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cell_labels_and_raw_glyphs_parse() {
        let cell =
            GlyphName::parse("qsTea.full.en-y0.ex-y05.ex-con-2.locked.ss06").expect("a cell label");
        assert_eq!(cell.stance.as_deref(), Some("full"));
        assert_eq!(
            (cell.entry.as_deref(), cell.exit.as_deref()),
            (Some("0"), Some("5"))
        );
        assert_eq!(cell.adjustments, ["ex-con-2", "locked"]);
        assert_eq!(cell.features, ["ss06"]);
        assert!(cell.locked);
        let raw = GlyphName::parse("qsTea.ss03_ss05.noentry").expect("a raw copy");
        assert_eq!(
            (raw.stance, raw.features.clone(), raw.locked),
            (None, vec!["ss03".to_owned(), "ss05".to_owned()], true)
        );
        assert_eq!(
            GlyphName::parse("periodcentered.lowered")
                .expect("a non-rune")
                .base,
            "periodcentered"
        );
        assert_eq!(
            GlyphName::parse("qsTea.ss03.half"),
            Err(
                "'qsTea.ss03.half' is a raw glyph's copy with parts after its sets and lock"
                    .to_owned()
            )
        );
        assert_eq!(
            GlyphName::parse("qsTea.full.en-ext-1.ex-y5"),
            Err("'qsTea.full.en-ext-1.ex-y5' names a height out of the label's order".to_owned())
        );
    }

    /// A cell label, `settle.cell_label`'s form, parses back to its stance, heights and adjustments whatever the adjustments, over labels with and without each height. `engine/test_glyph_name_parser.py` feeds every label of the live spec through the same parse.
    #[test]
    fn a_cell_label_parses_back_to_its_parts() {
        let adjustments: [&[&str]; 6] = [
            &[],
            &["en-ext-1"],
            &["locked"],
            &["ex-con-2", "locked", "ex-ext-1"],
            &["ex-bind-padded-left-1"],
            &["en-bind-low-bend", "en-con-1"],
        ];
        for (entry, exit) in [
            (None, None),
            (Some("0"), None),
            (None, Some("5")),
            (Some("6"), Some("8")),
        ] {
            for parts in adjustments {
                let mut label = vec!["qsTea".to_owned(), "half".to_owned()];
                label.extend(entry.map(|height| format!("en-y{height}")));
                label.extend(exit.map(|height| format!("ex-y{height}")));
                label.extend(parts.iter().map(|part| (*part).to_owned()));
                let name = GlyphName::parse(&label.join(".")).expect("a cell label");
                assert_eq!(name.base, "qsTea");
                assert_eq!(name.stance.as_deref(), Some("half"));
                assert_eq!((name.entry.as_deref(), name.exit.as_deref()), (entry, exit));
                assert_eq!(name.adjustments, parts);
                assert_eq!(name.locked, parts.contains(&"locked"));
                assert!(name.features.is_empty());
            }
        }
    }

    /// A raw glyph, its locked copy, its ss10 copy and its marker copies, locked or not, parse as raw glyphs of the rune with the sets they stand for; a cosmetic copy of a cell parses as the cell with its set; a glyph outside the runes is its name up to the first dot.
    #[test]
    fn raw_glyphs_and_copies_parse_as_raw_and_cosmetic_copies_as_cells() {
        for (name, features, locked) in [
            ("qsTea", &[][..], false),
            ("qsTea.noentry", &[], true),
            ("qsTea.ss10", &["ss10"], false),
            ("qsTea.ss03", &["ss03"], false),
            ("qsTea.ss05.noentry", &["ss05"], true),
            ("qsTea.ss03_ss05", &["ss03", "ss05"], false),
            ("qsTea.ss03_ss05.noentry", &["ss03", "ss05"], true),
        ] {
            let parsed = GlyphName::parse(name).expect("a raw glyph");
            assert_eq!(
                (
                    parsed.base.as_str(),
                    parsed.stance.as_deref(),
                    parsed.locked
                ),
                ("qsTea", None, locked),
                "{name}"
            );
            assert_eq!(parsed.features, features, "{name}");
        }
        let cosmetic = GlyphName::parse("qsOwe.sole.locked.ss06").expect("a cosmetic copy");
        assert_eq!(
            (
                cosmetic.base.as_str(),
                cosmetic.stance.as_deref(),
                cosmetic.adjustments.clone(),
                cosmetic.features.clone(),
                cosmetic.locked
            ),
            (
                "qsOwe",
                Some("sole"),
                vec!["locked".to_owned()],
                vec!["ss06".to_owned()],
                true
            )
        );
        assert_eq!(
            GlyphName::parse("uni200C").expect("a boundary glyph").base,
            "uni200C"
        );
    }

    /// The mini bundle's Senior with a sidecar that marks two glyphs isolated, gives one the `half` trait and another the `reaches-way-back` bitmap, written under `target/`.
    fn mini_font_with_facts(name: &str) -> CheckFont {
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
        let directory = manifest.join("target/test-scratch").join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
        let facts = directory.join("mini.glyph-facts.json");
        std::fs::write(
            &facts,
            r#"{"format": "ams-glyph-facts/1", "glyphs": {"qsPea": {"isolated": true}, "qsPea.full": {"isolated": true}, "qsPea.half.ex-y5": {"traits": ["half"]}, "qsTea.full.ex-y0": {"bitmap": "reaches-way-back"}}}"#,
        )
        .expect("the sidecar writes");
        CheckFont::open(
            &manifest.join("../review/fixtures/mini/Senior-Regular.otf"),
            Some(&facts),
            true,
        )
        .expect("the mini font opens")
    }

    /// Each modifier of the vocabulary reads the glyph's name or the sidecar, and a modifier outside it is a vocabulary fault.
    #[test]
    fn each_modifier_reads_the_name_or_the_sidecar() {
        let font = mini_font_with_facts("modifiers");
        for (glyph, modifier, holds) in [
            ("qsPea.half.ex-y5", "half", true),
            ("qsPea.full", "half", false),
            ("qsPea.half.ex-y5", "exit", true),
            ("qsPea.full", "exit", false),
            ("qsPea.full.en-y5", "entry", true),
            ("qsPea.half.ex-y5", "ex-y5", true),
            ("qsPea.half.ex-y5", "ex-y0", false),
            ("qsTea.full.en-y0.en-ext-1", "en-y0", true),
            ("qsTea.full.en-y0.en-ext-1", "extended", true),
            ("qsTea.full.en-y0.en-ext-1", "en-ext-1", true),
            ("qsTea.full.en-y0.en-ext-1", "ex-ext-1", false),
            ("qsTea.full.en-y0.en-con-1", "en-con-1", true),
            ("qsTea.full.en-y0.en-trim-2", "en-trim-2", true),
            ("qsTea.full.ex-y5.ex-con-1", "ex-con-1", true),
            ("qsTea.full.ex-y0", "extended", false),
            ("qsTea.full.ex-y0.locked", "locked", true),
            ("qsTea.noentry", "locked", true),
            ("qsTea.full.ex-y0", "locked", false),
            ("qsTea.full.ex-y0", "reaches-way-back", true),
            ("qsTea.full", "reaches-way-back", false),
            ("qsPea.full", "alt", false),
        ] {
            let name = GlyphName::parse(glyph).expect("a glyph name");
            assert_eq!(
                modifier_holds(&font, &name, modifier),
                Ok(holds),
                "{glyph} .{modifier}"
            );
        }
        for modifier in ["noentry", "baseline", "wide", "ex-dips"] {
            assert_eq!(
                modifier_holds(
                    &font,
                    &GlyphName::parse("qsPea.full").expect("a name"),
                    modifier
                ),
                Err(Stop::Unknown(format!(
                    "unknown modifier .{modifier}: doc/data-expect.md lists the vocabulary (`pin_check::modifier_holds`)"
                )))
            );
        }
    }

    /// A trait or a bitmap read from a font with no sidecar is a vocabulary fault.
    #[test]
    fn a_trait_needs_a_sidecar() {
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
        let font = CheckFont::open(
            &manifest.join("../review/fixtures/mini/Senior-Regular.otf"),
            None,
            true,
        )
        .expect("the mini font opens");
        assert_eq!(
            modifier_holds(&font, &GlyphName::parse("qsPea.full").expect("a name"), "half"),
            Err(Stop::Unknown(
                "modifier .half is read from the glyph-facts sidecar, and Senior-Regular.otf has none"
                    .to_owned()
            ))
        );
    }

    fn slot(id: u32, cluster: u32, y_advance: i32) -> ShapedSlot {
        ShapedSlot {
            id,
            cluster,
            x_offset: 0,
            y_offset: 0,
            x_advance: 500,
            y_advance,
        }
    }

    /// A slot that moves vertically and clusters that run backward are refused, the y advance first.
    #[test]
    fn a_shaping_that_moves_vertically_or_runs_backward_is_refused() {
        let text: Vec<char> = "ab".chars().collect();
        assert_eq!(
            shaped_from_slots(&text, &[slot(1, 0, 0), slot(2, 1, 0)])
                .expect("a plain run")
                .clusters,
            [0, 1]
        );
        assert_eq!(
            shaped_from_slots(&text, &[slot(1, 1, 0), slot(2, 0, 50)]).err(),
            Some(Stop::Refused("nonzero y_advance shaping 'ab'".to_owned()))
        );
        assert_eq!(
            shaped_from_slots(&text, &[slot(1, 1, 0), slot(2, 0, 0)]).err(),
            Some(Stop::Refused(
                "non-monotonic clusters shaping 'ab': (1, 0)".to_owned()
            ))
        );
    }

    #[test]
    fn adjustments_read_as_their_patterns() {
        assert!(is_adjustment("en-trim-3") && is_adjustment("ex-con-10"));
        assert!(
            !is_adjustment("ex-trim-3") && !is_adjustment("en-ext-") && !is_adjustment("en-ext-1a")
        );
        assert!(is_extension("ex-ext-2") && !is_extension("en-con-2"));
        assert_eq!(height_part("en-y007"), Some(("en", "7".to_owned())));
        assert_eq!(height_part("en-y"), None);
    }

    #[test]
    fn covering_finds_the_slot_that_holds_a_character() {
        let clusters = [0, 0, 2, 3];
        assert_eq!(last_covering(&clusters, 1), Ok(1));
        assert_eq!(first_covering(&clusters, 1), Ok(0));
        assert_eq!(
            last_covering(&[2], 0),
            Err("no glyph covers input position 0 (clusters=(2,))".to_owned())
        );
    }

    #[test]
    fn junction_heights() {
        assert_eq!(heights("y0+y5"), [0, 5]);
        assert!(heights("break").is_empty() && heights("lig").is_empty());
    }
}
