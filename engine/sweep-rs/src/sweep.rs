//! One unit of the font-versus-settlement sweep: texts of one acceptance configuration, each shaped with HarfBuzz ([`hb`]) and compared with the kernel's settlement of the same text ([`ams_kernel::walk`]). The sweep driver runs it through the `sweep-font` subcommand, one process a unit, and merges its [`UnitResult`] with its configuration's other units' ([`crate::sweep_run::merge_unit_results`]).
//!
//! A unit is one of three kinds ([`Kind`]), which [`Facts::kind`] decides from the unit's features. A settlement configuration's unit expects the walk's names. A cosmetic configuration's, whose features hold a cosmetic set that its settlement features leave out, settles under its settlement features and expects the walk's names with each redrawn cell's name replaced by its cosmetic copy's (`model.cosmetic_renames`), and every check runs on it as on a settlement configuration's. The isolated overlay's settles nothing: each text's expected names are its symbols' overlay labels, which the facts carry ([`Overlay`]), one a symbol, the namer dot's aside ([`Dots`]), and it gets the split-buffer, name and isolated-position checks alone ([`Unit::walk_unit`]). The sweep driver gives a cosmetic configuration's unit `conform.COSMETIC_MAX_LENGTH` and the overlay's `conform.OVERLAY_MAX_LENGTH` as their maximum lengths, whatever maximum length the run sweeps to ([`crate::sweep_run::unit_arguments`]), so a unit reads neither constant.
//!
//! A unit's texts ([`UnitTexts`]) are one of two kinds. A unit of the exhaustive sweep takes the texts of each length in sweep order ([`LengthTexts`]): lengths 1 through the maximum, each in `itertools.product` order over the alphabet with the last symbol fixed, less the texts that hold no letter of some trigger group when the unit has trigger groups. A unit of the targeted sweep (`engine/tools/deep_sweep.py`'s `--targeted`) takes a list of texts ([`TextList`]) and sweeps them in the list's order. Each text is settled by the shared walk with the unit's horizon ([`UnitTexts::horizon`]), the maximum length or the list's longest text, so a window that spells out its text is kept in no memo (`ams_kernel::walk::Walk::with_horizon`). Before a text that could take the walk's memos past the unit's window ceiling the walk releases them and its engine's ([`Unit::walk_unit`]); The result does not depend on where the walk releases, because the memos are pure caches. Between ceiling releases the walk releases its engine's memos alone after every [`ENGINE_WINDOWS`] windows it settles.
//!
//! The per-text checks are the sweeps' only ones, here with their divergence kinds, positions and messages: [`check_split_buffer`] on a text that holds a splitter, its segments of up to [`SEGMENT_MEMO_LENGTH`] symbols shaped once a unit ([`SegmentMemo`]), then [`check_glyph_names`], then [`check_heights`], then [`check_join_gaps`] when the facts carry anchors, then [`check_break_advances`] when they carry the kern assignment, or under the overlay [`check_isolated_positions`] in place of the last three, each stopping at its first divergence. A divergence is counted by kind, and the first [`EXEMPLAR_LIMIT`] kept in full ([`Divergences`]), ranked by its text's symbols read as a number over the alphabet, whatever the text's place among the unit's texts, so a listed text's rank is the one a product-order sweep gives it too.
//!
//! Everything the checks read that is neither settlement nor shaping comes from the facts file `ams-build sweep-facts` writes ([`Facts`], `engine/build-rs/src/sweep_facts.rs`): the font's glyph order, and by glyph id its `hmtx` advance, its outline class, and its entry and exit anchors in font units; the kern assignment by glyph name; the boundary glyph names; the splitter and alphabet code points; the glyph name the build minted for each settled cell, keyed by the kernel's [`cell_label`]; the overlay's features and each symbol's overlay label; and each cosmetic configuration's features and renames. A settled letter's expected name is that minted name, or for a cell with none its [`cell_label`], the name the build gives such a cell's glyph. Every sweep passes the build's whole inventory, in which every cell the font holds has its minted name, so there the fallback is reached only by a cell the font has no glyph for, which diverges by name.
//!
//! The namer dot's expected name is the glyph the font draws there, which the settlement does not say and the spec does: `periodcentered.lowered` when the next token of the formed text is a letter of a rune in the registry's [`SHORTS_CLASS`], so not across a ZWNJ, and `periodcentered` otherwise ([`Dots`]). The kern inventory's texts expect the same glyphs (`ams_kernel::kern_ladder::GlyphSettle`), and so does the overlay, whose copies the font lowers the dot before as it does before the letters.

use std::collections::BTreeSet;

use ams_kernel::emit::json_string;
use ams_kernel::engine::EngineModes;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_breaks::{NAMER_DOT_GLYPH, NAMER_DOT_LOWERED_GLYPH, SHORTS_CLASS};
use ams_kernel::model::Sym;
use ams_kernel::replay::symbol_at;
use ams_kernel::types::{RightToken, SettledId, TokenKind, cell_label};
use ams_kernel::walk::Walk;

use crate::hb::{self, Glyph};

/// The `format` value of a facts file, which `ams-build sweep-facts` writes (`FACTS_FORMAT` in `engine/build-rs/src/sweep_facts.rs`).
pub const FACTS_FORMAT: &str = "ams-sweep-facts/2";

/// How many texts of one length, or of a list, are shaped between progress lines (`--progress`).
pub const TEXT_CHUNK: u64 = 65_536;

/// How many divergences a result keeps in full, the count the driver's merges keep.
pub const EXEMPLAR_LIMIT: usize = 20;

/// How many windows the walk settles between releases of its engine's memos ([`ams_kernel::walk::Walk::release_engine`]). The windows a pinned window settles beneath it, its follower's prospect and candidates, enter the engine's memos though the pinned window itself enters none, so without the release the engine would keep some of nearly every text's. Measured on a length-4 unit of `default` (U+E652's), releasing at this count lowers the peak resident size from 63 MB to 27 MB and leaves the wall time where it was. The walk memo, which every later text reads, is kept.
pub const ENGINE_WINDOWS: u64 = 16_384;

/// ZWNJ, the one splitter whose slots the checks hide.
const ZWNJ: u32 = 0x200C;

/// The name a ZWNJ slot is compared under on both sides.
const ZWNJ_SENTINEL: &str = "<zwnj>";

/// The expected names that compare as the sentinel.
const ZWNJ_NAMES: [&str; 3] = ["uni200C", "zwnj", "\u{200c}"];

/// The comparison mode [`check_glyph_names`] records when the two streams match once their ZWNJ slots are dropped.
const ZWNJ_DROPPED: &str = "settlement omits ZWNJ slots; comparing with ZWNJ slots dropped";

/// One glyph's entry and exit anchors in font units, as the facts give them.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Anchors {
    pub entry: Option<(i64, i64)>,
    pub exit: Option<(i64, i64)>,
}

/// The kern assignment by glyph id, as `kern-classes.json` gives it and the facts carry it: each glyph's leading and following side, and the value of each facing pair in font units.
#[derive(Debug, Default)]
pub struct Kern {
    pub leading: Vec<Option<u32>>,
    pub following: Vec<Option<u32>>,
    pub values: HashMap<(u32, u32), i64>,
}

impl Kern {
    /// `KernSides.value`: the kern between two glyphs, or `None` when their sides are not a facing pair.
    fn value(&self, left: u32, right: u32) -> Option<i64> {
        let lead = self.leading[left as usize]?;
        let follow = self.following[right as usize]?;
        self.values.get(&(lead, follow)).copied()
    }
}

/// The isolated overlay's facts: the features the registry marks `overlay: isolated` (`model.isolated_overlay_active`), and the glyph name each alphabet symbol renders as under them, in the alphabet's order, as the facts give them (`overlay_facts` in `engine/build-rs/src/sweep_facts.rs`).
#[derive(Debug, Default)]
pub struct Overlay {
    pub features: Vec<String>,
    pub labels: Vec<String>,
}

/// One cosmetic configuration's facts: its features, and the map from the name of each cell glyph a cosmetic set among them redraws to its cosmetic copy's name (`model.cosmetic_renames`).
#[derive(Debug, Default)]
pub struct Cosmetic {
    pub features: BTreeSet<String>,
    pub renames: HashMap<String, String>,
}

/// What a facts file holds, by glyph id where it is a glyph's.
#[derive(Debug, Default)]
pub struct Facts {
    pub glyphs: Vec<String>,
    pub advances: Vec<i64>,
    pub outlines: Vec<u32>,
    /// Each glyph's anchors, or `None` for a sweep with no glyph inventory, which checks no join.
    pub anchors: Option<Vec<Anchors>>,
    /// The kern assignment, or `None` for a sweep that checks no kerned advance.
    pub kern: Option<Kern>,
    /// Whether each glyph is one of `labels.BOUNDARY_GLYPH_NAMES`.
    pub boundary: Vec<bool>,
    pub splitters: Vec<u32>,
    pub alphabet: Vec<u32>,
    /// The glyph name the build minted for each settled cell, by the cell's [`cell_label`].
    pub cells: HashMap<String, String>,
    /// The isolated overlay, or `None` for a spec that registers no `overlay: isolated` feature.
    pub overlay: Option<Overlay>,
    /// Each cosmetic configuration's renames.
    pub cosmetic: Vec<Cosmetic>,
}

/// What one unit sweeps, which the configuration's features decide: a settlement configuration's texts, a cosmetic configuration's, or the isolated overlay's ([`Facts::kind`]).
#[derive(Debug, PartialEq, Eq)]
pub enum Kind<'f> {
    /// Each text's expected names are the walk's, and every check runs.
    Settlement,
    /// Each text's expected names are the walk's with the cosmetic copies' names in place of the cells they copy, and every check runs.
    Cosmetic(&'f HashMap<String, String>),
    /// Nothing settles: each text's expected names are its symbols' overlay labels, by alphabet position, and only the split-buffer, name and isolated-position checks run.
    Overlay(&'f [String]),
}

fn field<'v>(
    document: &'v serde_json::Map<String, serde_json::Value>,
    key: &str,
) -> Result<&'v serde_json::Value, String> {
    document
        .get(key)
        .ok_or_else(|| format!("the facts have no {key:?}"))
}

fn array<'v>(
    value: &'v serde_json::Value,
    what: &str,
) -> Result<&'v Vec<serde_json::Value>, String> {
    value
        .as_array()
        .ok_or_else(|| format!("the facts' {what} is not a list"))
}

fn integer(value: &serde_json::Value, what: &str) -> Result<i64, String> {
    value
        .as_i64()
        .ok_or_else(|| format!("the facts' {what} holds {value}, which is not an integer"))
}

fn text<'v>(value: &'v serde_json::Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("the facts' {what} holds {value}, which is not a string"))
}

fn codepoints(value: &serde_json::Value, what: &str) -> Result<Vec<u32>, String> {
    array(value, what)?
        .iter()
        .map(|item| {
            u32::try_from(integer(item, what)?)
                .ok()
                .filter(|codepoint| char::from_u32(*codepoint).is_some())
                .ok_or_else(|| format!("the facts' {what} holds {item}, which is not a code point"))
        })
        .collect()
}

fn strings(value: &serde_json::Value, what: &str) -> Result<Vec<String>, String> {
    array(value, what)?
        .iter()
        .map(|item| text(item, what).map(str::to_owned))
        .collect()
}

fn point(value: &serde_json::Value, what: &str) -> Result<Option<(i64, i64)>, String> {
    if value.is_null() {
        return Ok(None);
    }
    match array(value, what)?.as_slice() {
        [x, y] => Ok(Some((integer(x, what)?, integer(y, what)?))),
        _ => Err(format!(
            "the facts' {what} holds {value}, which is not an [x, y] point"
        )),
    }
}

impl Facts {
    /// Reads a facts file's text. A file in another format, a field missing or of the wrong shape, a per-glyph list whose length is not the glyph count, a glyph name given twice, a cell label given twice, overlay labels that are not one a symbol of the alphabet, a cosmetic configuration's features given twice, and a glyph name a cosmetic configuration renames twice are each an error.
    pub fn read(source: &str) -> Result<Self, String> {
        let value: serde_json::Value = serde_json::from_str(source)
            .map_err(|error| format!("the facts are not JSON: {error}"))?;
        let document = value.as_object().ok_or("the facts are not a JSON object")?;
        let format = text(field(document, "format")?, "format")?;
        if format != FACTS_FORMAT {
            return Err(format!("the facts are {format:?}, not {FACTS_FORMAT:?}"));
        }
        let glyphs: Vec<String> = array(field(document, "glyphs")?, "glyphs")?
            .iter()
            .map(|name| text(name, "glyphs").map(str::to_owned))
            .collect::<Result<_, _>>()?;
        let mut gids: HashMap<&str, u32> = HashMap::default();
        for (gid, name) in (0u32..).zip(&glyphs) {
            if gids.insert(name.as_str(), gid).is_some() {
                return Err(format!("the facts name the glyph {name:?} twice"));
            }
        }
        let per_glyph = |key: &str| -> Result<&Vec<serde_json::Value>, String> {
            let list = array(field(document, key)?, key)?;
            if list.len() != glyphs.len() {
                return Err(format!(
                    "the facts' {key} hold {} entries for {} glyphs",
                    list.len(),
                    glyphs.len()
                ));
            }
            Ok(list)
        };
        let advances = per_glyph("advances")?
            .iter()
            .map(|advance| integer(advance, "advances"))
            .collect::<Result<_, _>>()?;
        let outlines = per_glyph("outlines")?
            .iter()
            .map(|class| {
                u32::try_from(integer(class, "outlines")?)
                    .map_err(|_| format!("the facts' outlines hold {class}, which is no class id"))
            })
            .collect::<Result<_, _>>()?;
        let anchors = if field(document, "anchors")?.is_null() {
            None
        } else {
            Some(
                per_glyph("anchors")?
                    .iter()
                    .map(|pair| match array(pair, "anchors")?.as_slice() {
                        [entry, exit] => Ok(Anchors {
                            entry: point(entry, "anchors")?,
                            exit: point(exit, "anchors")?,
                        }),
                        _ => Err(format!(
                            "the facts' anchors hold {pair}, which is not an [entry, exit] pair"
                        )),
                    })
                    .collect::<Result<_, String>>()?,
            )
        };
        let kern = match field(document, "kern")? {
            serde_json::Value::Null => None,
            serde_json::Value::Object(kern) => Some(read_kern(kern, &gids, glyphs.len())?),
            other => return Err(format!("the facts' kern is {other}, not an object or null")),
        };
        let mut boundary = vec![false; glyphs.len()];
        for name in array(field(document, "boundary_glyphs")?, "boundary_glyphs")? {
            if let Some(gid) = gids.get(text(name, "boundary_glyphs")?) {
                boundary[*gid as usize] = true;
            }
        }
        let mut cells: HashMap<String, String> = HashMap::default();
        for pair in array(field(document, "cells")?, "cells")? {
            let [label, name] = array(pair, "cells")?.as_slice() else {
                return Err(format!(
                    "the facts' cells hold {pair}, which is not a [label, name] pair"
                ));
            };
            let label = text(label, "cells")?;
            if cells
                .insert(label.to_owned(), text(name, "cells")?.to_owned())
                .is_some()
            {
                return Err(format!("the facts name the cell {label:?} twice"));
            }
        }
        let alphabet = codepoints(field(document, "alphabet")?, "alphabet")?;
        let overlay = match field(document, "overlay")? {
            serde_json::Value::Null => None,
            serde_json::Value::Object(overlay) => {
                let labels = strings(field(overlay, "labels")?, "overlay labels")?;
                if labels.len() != alphabet.len() {
                    return Err(format!(
                        "the facts' overlay labels hold {} entries for {} symbols",
                        labels.len(),
                        alphabet.len()
                    ));
                }
                Some(Overlay {
                    features: strings(field(overlay, "features")?, "overlay features")?,
                    labels,
                })
            }
            other => {
                return Err(format!(
                    "the facts' overlay is {other}, not an object or null"
                ));
            }
        };
        let mut cosmetic: Vec<Cosmetic> = Vec::new();
        for entry in array(field(document, "cosmetic")?, "cosmetic")? {
            let [features, pairs] = array(entry, "cosmetic")?.as_slice() else {
                return Err(format!(
                    "the facts' cosmetic holds {entry}, which is not a [features, renames] pair"
                ));
            };
            let features: BTreeSet<String> = strings(features, "cosmetic features")?
                .into_iter()
                .collect();
            if cosmetic.iter().any(|known| known.features == features) {
                return Err(format!(
                    "the facts give the cosmetic features {features:?} twice"
                ));
            }
            let mut renames: HashMap<String, String> = HashMap::default();
            for pair in array(pairs, "cosmetic renames")? {
                let [from, to] = array(pair, "cosmetic renames")?.as_slice() else {
                    return Err(format!(
                        "the facts' cosmetic renames hold {pair}, which is not a [name, copy] pair"
                    ));
                };
                let from = text(from, "cosmetic renames")?;
                if renames
                    .insert(from.to_owned(), text(to, "cosmetic renames")?.to_owned())
                    .is_some()
                {
                    return Err(format!(
                        "the facts rename the glyph {from:?} twice under {features:?}"
                    ));
                }
            }
            cosmetic.push(Cosmetic { features, renames });
        }
        Ok(Self {
            advances,
            outlines,
            anchors,
            kern,
            boundary,
            splitters: codepoints(field(document, "splitters")?, "splitters")?,
            alphabet,
            cells,
            glyphs,
            overlay,
            cosmetic,
        })
    }

    /// What `plan` sweeps over `texts`. A unit whose features hold one of the overlay's is the isolated overlay's, which settles nothing and sweeps every text up to its maximum length, so it takes no list of texts, no trigger letters, no settlement features and no window ceiling. Otherwise a unit whose features differ from its settlement features is a cosmetic configuration's, swept whole up to its maximum length, so it takes no list of texts, no last symbol and no trigger letters, and its renames are the facts' for its features, or, where the facts have none for them, the facts' for the features its settlement features leave out: a `cosmetic:` record names one cosmetic set and reads no other, so a cosmetic set makes the same renames whichever settlement sets are on beside it. Every other unit is a settlement configuration's or a combined configuration's, which settle and are checked alike. A unit that takes what its kind refuses, and a cosmetic unit whose features the facts give no renames for, are each an error.
    pub fn kind(&self, plan: &UnitPlan<'_>, texts: &UnitTexts) -> Result<Kind<'_>, String> {
        let (listed, last, triggers) = match texts {
            UnitTexts::Lengths(lengths) => {
                (false, lengths.last.is_some(), !lengths.triggers.is_empty())
            }
            UnitTexts::List(_) => (true, false, false),
        };
        if let Some(overlay) = &self.overlay
            && plan
                .features
                .iter()
                .any(|feature| overlay.features.iter().any(|named| named == feature))
        {
            if listed || triggers || !plan.settle_features.is_empty() || plan.memo_windows.is_some()
            {
                return Err("an overlay unit settles nothing and sweeps every text up to its maximum length: it takes no --texts=, --triggers=, --settle-features= or --memo-windows=".to_owned());
            }
            return Ok(Kind::Overlay(&overlay.labels));
        }
        let features: BTreeSet<&str> = plan.features.iter().copied().collect();
        let settled: BTreeSet<&str> = plan.settle_features.iter().copied().collect();
        if features == settled {
            return Ok(Kind::Settlement);
        }
        if listed || last || triggers {
            return Err("a cosmetic configuration's unit, whose --features= differ from its --settle-features=, is swept whole up to its maximum length: it takes no --texts=, --last= or --triggers=".to_owned());
        }
        let renames_for = |features: &BTreeSet<&str>| {
            self.cosmetic.iter().find(|known| {
                known
                    .features
                    .iter()
                    .map(String::as_str)
                    .eq(features.iter().copied())
            })
        };
        let left_out: BTreeSet<&str> = features.difference(&settled).copied().collect();
        renames_for(&features)
            .or_else(|| renames_for(&left_out))
            .map(|known| Kind::Cosmetic(&known.renames))
            .ok_or_else(|| {
                format!(
                    "the facts give no cosmetic renames for the features {}",
                    plan.features.join(",")
                )
            })
    }
}

/// The kern assignment by glyph id. A side given to a glyph the font does not hold is left out, since no shaped slot can name it.
fn read_kern(
    kern: &serde_json::Map<String, serde_json::Value>,
    gids: &HashMap<&str, u32>,
    glyphs: usize,
) -> Result<Kern, String> {
    let mut sides: HashMap<String, u32> = HashMap::default();
    let mut side_of = |name: &str| -> u32 {
        let next = u32::try_from(sides.len()).expect("fewer sides than glyphs");
        *sides.entry(name.to_owned()).or_insert(next)
    };
    let assigned =
        |key: &str, side_of: &mut dyn FnMut(&str) -> u32| -> Result<Vec<Option<u32>>, String> {
            let what = format!("kern {key}");
            let map = field(kern, key)?
                .as_object()
                .ok_or_else(|| format!("the facts' {what} is not an object"))?;
            let mut out = vec![None; glyphs];
            for (name, side) in map {
                let side = side_of(text(side, &what)?);
                if let Some(gid) = gids.get(name.as_str()) {
                    out[*gid as usize] = Some(side);
                }
            }
            Ok(out)
        };
    let leading = assigned("leading", &mut side_of)?;
    let following = assigned("following", &mut side_of)?;
    let mut values: HashMap<(u32, u32), i64> = HashMap::default();
    for entry in array(field(kern, "values")?, "kern values")? {
        let [lead, follow, value] = array(entry, "kern values")?.as_slice() else {
            return Err(format!(
                "the facts' kern values hold {entry}, which is not a [lead, follow, value] triple"
            ));
        };
        values.insert(
            (
                side_of(text(lead, "kern values")?),
                side_of(text(follow, "kern values")?),
            ),
            integer(value, "kern values")?,
        );
    }
    Ok(Kern {
        leading,
        following,
        values,
    })
}

/// The id a missing name and the ZWNJ sentinel share.
pub const SENTINEL: u32 = u32::MAX;

/// Every glyph name a comparison can hold, each spelled once: the font's glyph order first, so a glyph id is its own name's id, then each other name an expected stream needs, and the ZWNJ sentinel as [`SENTINEL`]. Two names are equal exactly when their ids are.
pub struct Names {
    texts: Vec<String>,
    ids: HashMap<String, u32>,
}

impl Names {
    pub fn new(glyphs: &[String]) -> Self {
        let mut names = Self {
            texts: Vec::with_capacity(glyphs.len()),
            ids: HashMap::default(),
        };
        for glyph in glyphs {
            names.intern(glyph);
        }
        names
    }

    fn intern(&mut self, text: &str) -> u32 {
        if let Some(&id) = self.ids.get(text) {
            return id;
        }
        let id = u32::try_from(self.texts.len()).expect("fewer names than ids");
        self.texts.push(text.to_owned());
        self.ids.insert(text.to_owned(), id);
        id
    }

    /// An expected name's id as it is compared: the sentinel for a ZWNJ name.
    pub fn expected(&mut self, text: &str) -> u32 {
        if ZWNJ_NAMES.contains(&text) {
            return SENTINEL;
        }
        self.intern(text)
    }

    pub fn text(&self, id: u32) -> &str {
        if id == SENTINEL {
            ZWNJ_SENTINEL
        } else {
            &self.texts[id as usize]
        }
    }
}

/// The namer dot's two glyphs as [`Names`] ids, and the runes whose letters the font lowers it before.
struct Dots {
    plain: u32,
    lowered: u32,
    shorts: HashSet<Sym>,
}

impl Dots {
    fn new(index: &SpecIndex, names: &mut Names) -> Self {
        let shorts = index
            .registry()
            .predicate_classes
            .iter()
            .filter(|(class, _)| index.resolve(*class) == SHORTS_CLASS)
            .flat_map(|(_, members)| members.iter().copied())
            .collect();
        Self {
            plain: names.expected(NAMER_DOT_GLYPH),
            lowered: names.expected(NAMER_DOT_LOWERED_GLYPH),
            shorts,
        }
    }

    /// The expected name of a dot whose next token is `next`, as the module docs say.
    fn before(&self, next: Option<RightToken>) -> u32 {
        match next.and_then(RightToken::rune) {
            Some(rune) if self.shorts.contains(&rune) => self.lowered,
            _ => self.plain,
        }
    }
}

/// One kept divergence, less the configuration, which the result carries once.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Exemplar {
    pub text: String,
    pub position: i64,
    pub expected: String,
    pub got: String,
    pub kind: &'static str,
    pub length: usize,
    pub rank: u128,
}

/// One unit's result: the texts walked and shaped, the divergences counted by kind in the order each kind first appears, where each kind first appears, the first [`EXEMPLAR_LIMIT`] divergences, and the comparison modes.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct UnitResult {
    pub sequences: u64,
    pub shaping_runs: u64,
    pub by_kind: Vec<(&'static str, u64)>,
    pub first_seen: Vec<(&'static str, (usize, u128, usize))>,
    pub exemplars: Vec<Exemplar>,
    pub modes: BTreeSet<&'static str>,
}

impl UnitResult {
    /// The result as the JSON document the driver reads ([`crate::sweep_run::decode_result`]): the counts, `divergences_by_kind` and `first_seen` as objects in first-seen order, each exemplar's divergence fields beside its length and rank, and the modes sorted.
    pub fn json(&self, config: &str) -> String {
        let by_kind: Vec<String> = self
            .by_kind
            .iter()
            .map(|(kind, count)| format!("{}:{count}", json_string(kind)))
            .collect();
        let first_seen: Vec<String> = self
            .first_seen
            .iter()
            .map(|(kind, (length, rank, within))| {
                format!("{}:[{length},{rank},{within}]", json_string(kind))
            })
            .collect();
        let exemplars: Vec<String> = self
            .exemplars
            .iter()
            .map(|exemplar| {
                format!(
                    "{{\"text\":{},\"position\":{},\"expected\":{},\"got\":{},\"kind\":{},\"length\":{},\"rank\":{}}}",
                    json_string(&exemplar.text),
                    exemplar.position,
                    json_string(&exemplar.expected),
                    json_string(&exemplar.got),
                    json_string(exemplar.kind),
                    exemplar.length,
                    exemplar.rank
                )
            })
            .collect();
        let modes: Vec<String> = self.modes.iter().map(|mode| json_string(mode)).collect();
        format!(
            "{{\"config\":{},\"sequences\":{},\"shaping_runs\":{},\"divergences_by_kind\":{{{}}},\"first_seen\":{{{}}},\"exemplars\":[{}],\"modes\":[{}]}}",
            json_string(config),
            self.sequences,
            self.shaping_runs,
            by_kind.join(","),
            first_seen.join(","),
            exemplars.join(","),
            modes.join(",")
        )
    }
}

/// The sink the checks record one text's divergences into: every divergence is counted by kind, and while fewer than [`EXEMPLAR_LIMIT`] are kept it is kept in full, ranked by its text's place in `itertools.product` order over the alphabet. The first divergence of each kind also records where it appears, as the text's length, its rank, and its index among the text's divergences.
pub struct Divergences<'r> {
    result: &'r mut UnitResult,
    text: &'r [u32],
    positions: &'r [usize],
    symbols: usize,
    within: usize,
}

impl<'r> Divergences<'r> {
    /// The sink for one text, given by its code points and by its symbols' alphabet positions over an alphabet of `symbols` symbols.
    pub fn new(
        result: &'r mut UnitResult,
        text: &'r [u32],
        positions: &'r [usize],
        symbols: usize,
    ) -> Self {
        Self {
            result,
            text,
            positions,
            symbols,
            within: 0,
        }
    }

    /// The text's rank: its symbols read as a number in base `symbols`.
    fn rank(&self) -> u128 {
        self.positions.iter().fold(0u128, |rank, position| {
            rank * self.symbols as u128 + *position as u128
        })
    }

    /// Records one divergence of `kind` at `position`. `detail` gives its expected and got strings, and is called only for a divergence kept in full.
    pub fn append(
        &mut self,
        kind: &'static str,
        position: i64,
        detail: impl FnOnce() -> (String, String),
    ) {
        let within = self.within;
        self.within += 1;
        let result = &mut *self.result;
        let fresh_kind = match result.by_kind.iter_mut().find(|(seen, _)| *seen == kind) {
            Some((_, count)) => {
                *count += 1;
                false
            }
            None => {
                result.by_kind.push((kind, 1));
                true
            }
        };
        let keep = result.exemplars.len() < EXEMPLAR_LIMIT;
        if !(fresh_kind || keep) {
            return;
        }
        let rank = self.rank();
        let result = &mut *self.result;
        if fresh_kind {
            result
                .first_seen
                .push((kind, (self.text.len(), rank, within)));
        }
        if keep {
            let (expected, got) = detail();
            result.exemplars.push(Exemplar {
                text: self
                    .text
                    .iter()
                    .map(|codepoint| char::from_u32(*codepoint).expect("a text is code points"))
                    .collect(),
                position,
                expected,
                got,
                kind,
                length: self.text.len(),
                rank,
            });
        }
    }
}

/// Which slots came from a ZWNJ in the text, all of them false when the text holds none.
pub fn zwnj_slots(text: &[u32], shaped: &[Glyph]) -> Vec<bool> {
    let any = text.contains(&ZWNJ);
    shaped
        .iter()
        .map(|glyph| any && text.get(glyph.cluster as usize) == Some(&ZWNJ))
        .collect()
}

/// The first slot after `index` that is not hidden: the glyph a GPOS lookup reads after slot `index`, or none at the end of the run.
fn next_slot(index: usize, hidden: &[bool]) -> Option<usize> {
    (index + 1..hidden.len()).find(|following| !hidden[*following])
}

/// The kern the font adds to slot `index`'s advance before the slot `following`, 0 at the end of the run or beside a boundary glyph that has no side on that face, and `None` when the two glyphs have no facing pair.
fn kern_after(
    shaped: &[Glyph],
    index: usize,
    following: Option<usize>,
    kern: &Kern,
    boundary: &[bool],
) -> Option<i64> {
    let Some(following) = following else {
        return Some(0);
    };
    let left = shaped[index].id;
    let right = shaped[following].id;
    let (left_boundary, right_boundary) = (boundary[left as usize], boundary[right as usize]);
    if left_boundary && kern.leading[left as usize].is_none() {
        return Some(0);
    }
    if right_boundary && kern.following[right as usize].is_none() {
        return Some(0);
    }
    if left_boundary && right_boundary {
        return Some(0);
    }
    kern.value(left, right)
}

/// The shaped names against the expected ones, both normalized, with the ZWNJ slots dropped from both when only they differ in count.
pub fn check_glyph_names(
    shaped: &[Glyph],
    hidden: &[bool],
    expected: &[u32],
    names: &Names,
    sink: &mut Divergences<'_>,
    modes: &mut BTreeSet<&'static str>,
) {
    let actual: Vec<u32> = shaped
        .iter()
        .zip(hidden)
        .map(|(glyph, hidden)| if *hidden { SENTINEL } else { glyph.id })
        .collect();
    let dropped: (Vec<u32>, Vec<u32>);
    let (actual, expected) = if actual.len() == expected.len() {
        (actual.as_slice(), expected)
    } else {
        let without = |names: &[u32]| -> Vec<u32> {
            names
                .iter()
                .copied()
                .filter(|name| *name != SENTINEL)
                .collect()
        };
        dropped = (without(&actual), without(expected));
        if dropped.0.len() != dropped.1.len() {
            sink.append("length", -1, || {
                (
                    format!("{} glyphs", expected.len()),
                    format!("{} glyphs", actual.len()),
                )
            });
            return;
        }
        modes.insert(ZWNJ_DROPPED);
        (dropped.0.as_slice(), dropped.1.as_slice())
    };
    for (index, (want, got)) in (0i64..).zip(expected.iter().zip(actual)) {
        if want != got {
            sink.append("name", index, || {
                (names.text(*want).to_owned(), names.text(*got).to_owned())
            });
            return;
        }
    }
}

/// Every slot must sit at the height its glyph is drawn at, with no y offset (`height`): a join puts an exit on an entry of the same height, so no attachment moves a glyph up or down, and nothing else in the font does.
pub fn check_heights(shaped: &[Glyph], glyphs: &[String], sink: &mut Divergences<'_>) {
    for (index, glyph) in shaped.iter().enumerate() {
        if glyph.y_offset != 0 {
            sink.append("height", index as i64, || {
                (
                    format!("y offset 0 ({})", glyphs[glyph.id as usize]),
                    format!("y offset {}", glyph.y_offset),
                )
            });
            return;
        }
    }
}

/// At every pair whose exit and entry anchors meet at one height, the two points must meet (`gap`).
pub fn check_join_gaps(
    shaped: &[Glyph],
    anchors: &[Anchors],
    glyphs: &[String],
    sink: &mut Divergences<'_>,
) {
    let mut pen: i64 = 0;
    let mut origins: Vec<(i64, i64)> = Vec::with_capacity(shaped.len());
    for glyph in shaped {
        origins.push((pen + i64::from(glyph.x_offset), i64::from(glyph.y_offset)));
        pen += i64::from(glyph.x_advance);
    }
    for index in 0..shaped.len().saturating_sub(1) {
        let (left, right) = (shaped[index], shaped[index + 1]);
        let (Some(exit), Some(entry)) = (
            anchors[left.id as usize].exit,
            anchors[right.id as usize].entry,
        ) else {
            continue;
        };
        let exit_point = (origins[index].0 + exit.0, origins[index].1 + exit.1);
        let entry_point = (
            origins[index + 1].0 + entry.0,
            origins[index + 1].1 + entry.1,
        );
        if exit_point.1 == entry_point.1 && exit_point.0 != entry_point.0 {
            sink.append("gap", index as i64, || {
                (
                    format!(
                        "gap 0 at junction (exit ({}, {}))",
                        exit_point.0, exit_point.1
                    ),
                    format!(
                        "entry ({}, {}) ({} -> {})",
                        entry_point.0,
                        entry_point.1,
                        glyphs[left.id as usize],
                        glyphs[right.id as usize]
                    ),
                )
            });
            return;
        }
    }
}

/// Every slot that does not exit into a join, ZWNJ slots skipped, must advance by its `hmtx` advance plus the kern before the slot after it, and the two glyphs at a break must be a facing pair of the kern assignment.
pub fn check_break_advances(
    shaped: &[Glyph],
    hidden: &[bool],
    anchors: Option<&[Anchors]>,
    kern: &Kern,
    facts: &Facts,
    sink: &mut Divergences<'_>,
) {
    for (index, glyph) in shaped.iter().enumerate() {
        if hidden[index] {
            continue;
        }
        let following = next_slot(index, hidden);
        if let (Some(following), Some(anchors)) = (following, anchors)
            && let (Some(exit), Some(entry)) = (
                anchors[glyph.id as usize].exit,
                anchors[shaped[following].id as usize].entry,
            )
            && exit.1 == entry.1
        {
            continue;
        }
        let name = &facts.glyphs[glyph.id as usize];
        let Some(kerned) = kern_after(shaped, index, following, kern, &facts.boundary) else {
            let following = following.expect("a pair with no facing sides has a second glyph");
            sink.append("kern-side", index as i64, || {
                (
                    format!(
                        "a facing pair in kern-classes.json for {name} | {}",
                        facts.glyphs[shaped[following].id as usize]
                    ),
                    "no facing pair of their sides".to_owned(),
                )
            });
            return;
        };
        let want = facts.advances[glyph.id as usize] + kerned;
        let got = i64::from(glyph.x_advance) - i64::from(glyph.x_offset);
        if got != want {
            sink.append("kern", index as i64, || {
                (
                    format!("advance {want} ({name}: hmtx plus kern {kerned})"),
                    format!("advance {got}"),
                )
            });
            return;
        }
    }
}

/// Under the overlay every slot must sit at zero offset with its `hmtx` advance plus the kern before the next slot that is not a ZWNJ slot, and a ZWNJ slot with zero advance; given the kern assignment, two glyphs whose sides are no facing pair are a kern-side divergence.
pub fn check_isolated_positions(
    shaped: &[Glyph],
    hidden: &[bool],
    facts: &Facts,
    sink: &mut Divergences<'_>,
) {
    for (index, glyph) in shaped.iter().enumerate() {
        let name = &facts.glyphs[glyph.id as usize];
        let mut kerned = 0;
        if let Some(kern) = &facts.kern
            && !hidden[index]
        {
            let following = next_slot(index, hidden);
            let Some(found) = kern_after(shaped, index, following, kern, &facts.boundary) else {
                let following = following.expect("a pair with no facing sides has a second glyph");
                sink.append("kern-side", index as i64, || {
                    (
                        format!(
                            "a facing pair in kern-classes.json for {name} | {}",
                            facts.glyphs[shaped[following].id as usize]
                        ),
                        "no facing pair of their sides".to_owned(),
                    )
                });
                return;
            };
            kerned = found;
        }
        let want = if hidden[index] {
            0
        } else {
            facts.advances[glyph.id as usize] + kerned
        };
        if (glyph.x_offset, glyph.y_offset, i64::from(glyph.x_advance)) != (0, 0, want) {
            sink.append("overlay-position", index as i64, || {
                (
                    format!("offset (0, 0) advance {want} ({name})"),
                    format!(
                        "offset ({}, {}) advance {}",
                        glyph.x_offset, glyph.y_offset, glyph.x_advance
                    ),
                )
            });
            return;
        }
    }
}

/// The shaped buffer with its splitter slots dropped must match its splitter-separated segments shaped alone (`shape` shapes one segment), slot by slot on outline class, advance and offsets, with the kern a slot carries across one or more ZWNJ slots taken off its advance. `shape` failing is an error.
pub fn check_split_buffer(
    text: &[u32],
    shaped: &[Glyph],
    hidden: &[bool],
    facts: &Facts,
    shape: &mut ShapeSegment<'_>,
    sink: &mut Divergences<'_>,
) -> Result<(), String> {
    let kept: Vec<usize> = (0..shaped.len())
        .filter(|index| {
            !text
                .get(shaped[*index].cluster as usize)
                .is_some_and(|codepoint| facts.splitters.contains(codepoint))
        })
        .collect();
    let mut crossing: HashMap<usize, i64> = HashMap::default();
    if let Some(kern) = &facts.kern {
        for index in &kept {
            if let Some(following) = next_slot(*index, hidden)
                && following > index + 1
            {
                crossing.insert(
                    *index,
                    kern_after(shaped, *index, Some(following), kern, &facts.boundary).unwrap_or(0),
                );
            }
        }
    }
    let mut split: Vec<Glyph> = Vec::new();
    let mut segment_glyphs: Vec<Glyph> = Vec::new();
    for segment in text
        .split(|codepoint| facts.splitters.contains(codepoint))
        .filter(|segment| !segment.is_empty())
    {
        shape(segment, &mut segment_glyphs)?;
        split.extend_from_slice(&segment_glyphs);
    }
    if kept.len() != split.len() {
        sink.append("split-length", -1, || {
            (
                format!("{} glyphs (split)", split.len()),
                format!("{} glyphs (full)", kept.len()),
            )
        });
        return Ok(());
    }
    let signature = |glyph: &Glyph, kern: i64| {
        (
            facts.outlines[glyph.id as usize],
            i64::from(glyph.x_advance) - kern,
            glyph.x_offset,
            glyph.y_offset,
        )
    };
    for (position, (index, split_glyph)) in (0i64..).zip(kept.iter().zip(&split)) {
        let full_glyph = &shaped[*index];
        if signature(full_glyph, crossing.get(index).copied().unwrap_or(0))
            != signature(split_glyph, 0)
        {
            sink.append("split", position, || {
                (
                    format!("{} (split halves)", facts.glyphs[split_glyph.id as usize]),
                    format!("{} (full)", facts.glyphs[full_glyph.id as usize]),
                )
            });
            return Ok(());
        }
    }
    Ok(())
}

/// The texts of one length in sweep order: `itertools.product` over the alphabet's positions, the last position fixed at `last` when one is given, each text yielded as its symbols' positions, less the texts that hold no position of some group of `wanted`, each group a flag for every position of the alphabet. With no group every text is yielded.
pub struct LengthTexts<'w> {
    symbols: usize,
    free: usize,
    positions: Vec<usize>,
    wanted: &'w [Vec<bool>],
    started: bool,
    done: bool,
}

impl<'w> LengthTexts<'w> {
    pub fn new(
        symbols: usize,
        length: usize,
        last: Option<usize>,
        wanted: &'w [Vec<bool>],
    ) -> Self {
        let mut positions = vec![0; length];
        let free = match last {
            Some(last) if length > 0 => {
                positions[length - 1] = last;
                length - 1
            }
            _ => length,
        };
        Self {
            symbols,
            free,
            positions,
            wanted,
            started: false,
            done: symbols == 0 || length == 0,
        }
    }

    /// The next text's positions, or `None` once the length's texts are all yielded.
    pub fn next_text(&mut self) -> Option<&[usize]> {
        while !self.done {
            if self.started {
                let mut advanced = false;
                for slot in (0..self.free).rev() {
                    self.positions[slot] += 1;
                    if self.positions[slot] < self.symbols {
                        advanced = true;
                        break;
                    }
                    self.positions[slot] = 0;
                }
                if !advanced {
                    self.done = true;
                    return None;
                }
            }
            self.started = true;
            let named = self
                .wanted
                .iter()
                .all(|group| self.positions.iter().any(|position| group[*position]));
            if named {
                return Some(&self.positions);
            }
        }
        None
    }
}

/// Reads one line of texts input into `out`: code points in hexadecimal separated by spaces, the form `sweep_exec._texts_input` and the driver ([`crate::sweep_targeted`]) write and both `shape` and a [`TextList`] read. A word that is not a code point is an error naming it.
pub fn read_codepoints(line: &str, out: &mut Vec<u32>) -> Result<(), String> {
    out.clear();
    for word in line.split(' ').filter(|word| !word.is_empty()) {
        let codepoint = u32::from_str_radix(word, 16)
            .ok()
            .filter(|codepoint| char::from_u32(*codepoint).is_some())
            .ok_or_else(|| format!("{word:?} is not a code point in hexadecimal"))?;
        out.push(codepoint);
    }
    Ok(())
}

/// Whether every text of `length` symbols over an alphabet of `symbols` has a rank ([`Divergences`]) that fits in a `u128`: the largest is `symbols` to the power `length`, less one.
pub fn rank_fits(symbols: usize, length: usize) -> bool {
    u32::try_from(length).is_ok_and(|length| (symbols as u128).checked_pow(length).is_some())
}

/// A list of texts over the facts' alphabet in the order given, each held as its symbols' alphabet positions, as [`LengthTexts`] yields a text.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct TextList {
    positions: Vec<usize>,
    ends: Vec<usize>,
}

impl TextList {
    /// Reads a list of texts, one a line as [`read_codepoints`] reads it. A line that holds no code point, a code point that is not a symbol of `alphabet`, and a text too long for its rank to fit ([`rank_fits`]) are each an error naming the line.
    pub fn read(input: &str, alphabet: &[u32]) -> Result<Self, String> {
        let mut list = Self::default();
        let mut text: Vec<u32> = Vec::new();
        for (number, line) in (1usize..).zip(input.lines()) {
            read_codepoints(line, &mut text).map_err(|error| format!("line {number}: {error}"))?;
            if text.is_empty() {
                return Err(format!("line {number} holds no code point"));
            }
            if !rank_fits(alphabet.len(), text.len()) {
                return Err(format!(
                    "line {number} holds {} code points, too many to rank over {} symbols",
                    text.len(),
                    alphabet.len()
                ));
            }
            for codepoint in &text {
                let position = alphabet
                    .iter()
                    .position(|symbol| symbol == codepoint)
                    .ok_or_else(|| {
                        format!(
                            "line {number}: U+{codepoint:04X} is not a symbol of the facts' alphabet"
                        )
                    })?;
                list.positions.push(position);
            }
            list.ends.push(list.positions.len());
        }
        Ok(list)
    }

    /// Each text's positions, in the list's order.
    pub fn iter(&self) -> impl Iterator<Item = &[usize]> {
        let starts = std::iter::once(0).chain(self.ends.iter().copied());
        starts
            .zip(&self.ends)
            .map(|(start, end)| &self.positions[start..*end])
    }

    /// The length of the longest text, 0 for an empty list.
    pub fn longest(&self) -> usize {
        self.iter().map(<[usize]>::len).max().unwrap_or(0)
    }
}

/// The texts of an exhaustive unit, by code point: every text of length 1 through `max_length`, ending in `last` when it is given and holding a letter of each group of `triggers`, which is every text when there is none.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Lengths {
    pub max_length: usize,
    pub last: Option<u32>,
    pub triggers: Vec<Vec<u32>>,
}

/// What texts one unit sweeps: an exhaustive unit's, length by length ([`LengthTexts`]), or a list's, in its order.
#[derive(Debug, PartialEq, Eq)]
pub enum UnitTexts {
    Lengths(Lengths),
    List(TextList),
}

impl UnitTexts {
    /// The walk's horizon, the length of the longest text the unit sweeps: the maximum length, or the list's longest text.
    pub fn horizon(&self) -> usize {
        match self {
            Self::Lengths(lengths) => lengths.max_length,
            Self::List(list) => list.longest(),
        }
    }
}

/// What one unit sweeps besides its texts: the configuration name stamped on its result, the features HarfBuzz shapes with and the features the walk settles under, the window ceiling, the engine's two mode flags, and whether progress lines and the walk's cache stats are written.
pub struct UnitPlan<'a> {
    pub config: &'a str,
    pub features: Vec<&'a str>,
    pub settle_features: Vec<&'a str>,
    pub memo_windows: Option<usize>,
    pub simulated_prospect: bool,
    pub follower_prefer_slots: bool,
    pub progress: bool,
    pub cache_stats: bool,
}

/// What the split-buffer check shapes one segment with: the code points in, the slots out.
pub type ShapeSegment<'s> = dyn FnMut(&[u32], &mut Vec<Glyph>) -> Result<(), String> + 's;

/// The longest segment whose shaping [`SegmentMemo`] keeps. A segment is a run of the alphabet's symbols that are not splitters, so over `n` of them the memo holds at most `n + n² + n³` shapings whatever the maximum length, and `artifact_cycle.CONFORM_SWEEP_UNIT_BYTES`' comment has what that adds to a unit. A segment recurs only where it fits beside a splitter in more than one of a unit's texts. At maximum length 4 a unit whose texts end in a letter shapes each of its `n²` three-symbol segments twice, and a unit whose texts end in a splitter keeps its `n³` and shapes each once; from maximum length 5 on they recur in every unit. Four-symbol segments recur only from maximum length 5 on, where a unit whose texts end in a splitter shapes each of its `n⁴` once and a unit whose texts end in a letter each of its `n³` twice, so keeping them would hold `n⁴` shapings, hundreds of megabytes, to save at most one shaping each.
pub const SEGMENT_MEMO_LENGTH: usize = 3;

/// The split-buffer check's shapings of the segments of up to [`SEGMENT_MEMO_LENGTH`] symbols, by the segment's code points, so that a unit shapes each such segment once ([`SegmentMemo::shape`]). A segment's slots depend on nothing but its code points, the font and the feature list, `kern` among it, and a unit shapes every segment over one font with one feature list: [`hb::Shaper::shape`] clears the buffer before each text, which resets its segment properties, its context and its random state, sets the same cluster level, leaves the flags at their default, and guesses the script, direction and language from the segment's own code points and the process's locale. So the slots the memo keeps are the slots shaping the segment again gives, and the check compares each text's whole-run shaping, which is never kept, with the same halves either way. What the memo does not do is shape a segment again after other texts, which only a HarfBuzz whose output depends on what it shaped before would tell apart.
#[derive(Default)]
pub struct SegmentMemo {
    shaped: HashMap<(usize, [u32; SEGMENT_MEMO_LENGTH]), Vec<Glyph>>,
}

impl SegmentMemo {
    /// Leaves `segment`'s slots in `out`, replacing what it held: the ones the memo keeps for it, or else `shape`'s, which it keeps when the segment has at most [`SEGMENT_MEMO_LENGTH`] symbols. `shape` failing is an error, and the memo keeps nothing for it.
    pub fn shape(
        &mut self,
        segment: &[u32],
        out: &mut Vec<Glyph>,
        shape: impl FnOnce(&[u32], &mut Vec<Glyph>) -> Result<(), String>,
    ) -> Result<(), String> {
        if segment.len() > SEGMENT_MEMO_LENGTH {
            return shape(segment, out);
        }
        let mut symbols = [0; SEGMENT_MEMO_LENGTH];
        symbols[..segment.len()].copy_from_slice(segment);
        let key = (segment.len(), symbols);
        if let Some(slots) = self.shaped.get(&key) {
            out.clear();
            out.extend_from_slice(slots);
            return Ok(());
        }
        shape(segment, out)?;
        self.shaped.insert(key, out.clone());
        Ok(())
    }
}

/// One unit's sweep: the shaper, the split-buffer check's segment memo, the walk, the names, the expected name of each settled record the walk has handed out, and what the unit's kind adds ([`Kind`]): a cosmetic configuration's renames, or the overlay's label of each alphabet symbol by alphabet position.
pub struct Unit<'i, 'f> {
    facts: &'f Facts,
    shaper: hb::Shaper,
    features: hb::Features,
    segments: SegmentMemo,
    walk: Walk<'i>,
    names: Names,
    alphabet: Vec<RightToken>,
    expected_of: Vec<Option<u32>>,
    renames: Option<&'f HashMap<String, String>>,
    overlay: Option<Vec<u32>>,
    dots: Dots,
}

/// What a unit's sweep carries from one text to the next: the result so far, the buffers each text reuses, the walk's settle count at the last release of the engine's memos, and the texts shaped since the last progress line.
#[derive(Default)]
struct Sweeping {
    result: UnitResult,
    text: Vec<u32>,
    raw: Vec<RightToken>,
    formed: Vec<RightToken>,
    expected: Vec<u32>,
    shaped: Vec<Glyph>,
    engine_settles: u64,
    chunk: u64,
}

impl Sweeping {
    /// Counts one text shaped, writing a progress line when it completes a [`TEXT_CHUNK`] and the plan asks for them.
    fn counted(&mut self, plan: &UnitPlan<'_>) {
        self.chunk += 1;
        if self.chunk == TEXT_CHUNK {
            self.chunk = 0;
            if plan.progress {
                eprintln!("[p] shaped {}", self.result.sequences);
            }
        }
    }

    /// Writes a progress line for the texts shaped since the last one, if any, when the plan asks for them: after a length's last texts, or after a list's.
    fn flush(&mut self, plan: &UnitPlan<'_>) {
        if self.chunk > 0 && plan.progress {
            eprintln!("[p] shaped {}", self.result.sequences);
        }
        self.chunk = 0;
    }
}

impl<'i, 'f> Unit<'i, 'f> {
    /// Checks the facts against the spec and the font, and builds the walk, with `horizon` as its horizon ([`UnitTexts::horizon`]), and the shaper, for a unit of `kind` ([`Facts::kind`]). The font's glyph count must be the facts' glyph count, every alphabet code point must be a symbol of the spec's alphabet, and every feature the walk settles under must be one the spec mentions. An overlay unit builds the walk too and never walks it.
    pub fn open(
        index: &'i SpecIndex,
        facts: &'f Facts,
        font: &std::path::Path,
        plan: &UnitPlan<'_>,
        kind: Kind<'f>,
        horizon: usize,
    ) -> Result<Self, String> {
        let shaper = hb::Shaper::open(font, hb::ClusterLevel::MonotoneCharacters)?;
        if shaper.glyph_count() as usize != facts.glyphs.len() {
            return Err(format!(
                "{}: the font has {} glyphs and the facts name {}; the facts are another font's",
                font.display(),
                shaper.glyph_count(),
                facts.glyphs.len()
            ));
        }
        let alphabet = facts
            .alphabet
            .iter()
            .map(|codepoint| {
                symbol_at(index, i64::from(*codepoint))
                    .map_err(|error| format!("the facts' alphabet: {error}"))
            })
            .collect::<Result<Vec<RightToken>, String>>()?;
        let mut settle_features: Vec<Sym> = Vec::with_capacity(plan.settle_features.len());
        for name in &plan.settle_features {
            settle_features.push(
                index
                    .sym_of(name)
                    .ok_or_else(|| format!("{name} is a feature the spec never mentions"))?,
            );
        }
        let mut walk = Walk::new(
            index,
            settle_features,
            EngineModes {
                simulated_prospect: plan.simulated_prospect,
                follower_prefer_slots: plan.follower_prefer_slots,
                ..EngineModes::default()
            },
        );
        walk.with_horizon(horizon);
        let mut names = Names::new(&facts.glyphs);
        let dots = Dots::new(index, &mut names);
        let (renames, overlay) = match kind {
            Kind::Settlement => (None, None),
            Kind::Cosmetic(renames) => (Some(renames), None),
            Kind::Overlay(labels) => (
                None,
                Some(labels.iter().map(|label| names.expected(label)).collect()),
            ),
        };
        Ok(Self {
            facts,
            shaper,
            features: hb::Features::new(&plan.features, &[])?,
            segments: SegmentMemo::default(),
            walk,
            names,
            alphabet,
            expected_of: Vec::new(),
            renames,
            overlay,
            dots,
        })
    }

    /// The id of one expected name of the walk's, after the unit's cosmetic renames, which apply to the walk's names before they are normalized as [`Names::expected`] normalizes them.
    fn named(&mut self, text: &str) -> u32 {
        let renames = self.renames;
        let renamed = renames
            .and_then(|renames| renames.get(text))
            .map_or(text, String::as_str);
        self.names.expected(renamed)
    }

    /// The expected name of one formed token of the last text walked: a boundary's own label, or a settled letter's minted name, else its cell label, each renamed by the unit's cosmetic renames.
    fn expected(
        &mut self,
        token: RightToken,
        next: Option<RightToken>,
        settled: Option<SettledId>,
    ) -> u32 {
        let Some(id) = settled else {
            return match token.kind() {
                TokenKind::Space => self.named("space"),
                TokenKind::Zwnj => self.named("uni200C"),
                TokenKind::NamerDot => self.dots.before(next),
                kind => unreachable!("a formed text holds no {} token", kind.as_str()),
            };
        };
        if let Some(Some(name)) = self.expected_of.get(id.index()) {
            return *name;
        }
        let label = cell_label(self.walk.index(), &self.walk.settled(id).cell);
        let facts = self.facts;
        let name = match facts.cells.get(&label) {
            Some(minted) => self.named(minted),
            None => self.named(&label),
        };
        if self.expected_of.len() <= id.index() {
            self.expected_of.resize(id.index() + 1, None);
        }
        self.expected_of[id.index()] = Some(name);
        name
    }

    /// Sweeps the unit's texts: an exhaustive unit's length by length, writing a progress line to stderr after each [`TEXT_CHUNK`] texts of a length and after a length's last texts, or the overlay's after each length alone, or a list's in its order, writing one after each [`TEXT_CHUNK`] texts and after its last, when the plan asks for them; and the walk's cache stats once the texts are swept when it asks for those. An exhaustive unit's last symbol must be a symbol of the facts' alphabet, and its maximum length short enough for every text's rank to fit ([`rank_fits`]), as [`TextList::read`] holds a list's texts to both.
    pub fn walk_unit(
        &mut self,
        plan: &UnitPlan<'_>,
        texts: &UnitTexts,
    ) -> Result<UnitResult, String> {
        let mut sweeping = Sweeping::default();
        match texts {
            UnitTexts::Lengths(lengths) => {
                let symbols = self.alphabet.len();
                if !rank_fits(symbols, lengths.max_length) {
                    return Err(format!(
                        "texts of length {} over {symbols} symbols are too long to rank",
                        lengths.max_length
                    ));
                }
                let last = match lengths.last {
                    Some(codepoint) => Some(
                        self.facts
                            .alphabet
                            .iter()
                            .position(|symbol| *symbol == codepoint)
                            .ok_or_else(|| {
                                format!("U+{codepoint:04X} is not a symbol of the facts' alphabet")
                            })?,
                    ),
                    None => None,
                };
                let wanted: Vec<Vec<bool>> = lengths
                    .triggers
                    .iter()
                    .map(|group| {
                        self.facts
                            .alphabet
                            .iter()
                            .map(|symbol| group.contains(symbol))
                            .collect()
                    })
                    .collect();
                for length in 1..=lengths.max_length {
                    let mut texts = LengthTexts::new(symbols, length, last, &wanted);
                    if self.overlay.is_some() {
                        while let Some(positions) = texts.next_text() {
                            self.sweep_overlay_text(positions, &mut sweeping)?;
                        }
                        if plan.progress {
                            eprintln!("[p] shaped {}", sweeping.result.sequences);
                        }
                        continue;
                    }
                    while let Some(positions) = texts.next_text() {
                        self.sweep_text(plan, positions, &mut sweeping)?;
                    }
                    sweeping.flush(plan);
                }
            }
            UnitTexts::List(list) => {
                for positions in list.iter() {
                    self.sweep_text(plan, positions, &mut sweeping)?;
                }
                sweeping.flush(plan);
            }
        }
        if plan.cache_stats {
            for line in self.walk.cache_stats(plan.config) {
                eprintln!("{line}");
            }
        }
        Ok(sweeping.result)
    }

    /// Settles, shapes and checks one text, given by its symbols' alphabet positions, into `sweeping`'s result. Before the text the walk releases its memos and its engine's when they hold any window and the text's windows could take them past the ceiling, and otherwise its engine's alone once it has settled [`ENGINE_WINDOWS`] windows since the last release of either kind.
    fn sweep_text(
        &mut self,
        plan: &UnitPlan<'_>,
        positions: &[usize],
        sweeping: &mut Sweeping,
    ) -> Result<(), String> {
        let symbols = self.alphabet.len();
        sweeping.text.clear();
        sweeping.text.extend(
            positions
                .iter()
                .map(|position| self.facts.alphabet[*position]),
        );
        sweeping.raw.clear();
        sweeping
            .raw
            .extend(positions.iter().map(|position| self.alphabet[*position]));
        if let Some(ceiling) = plan.memo_windows
            && self.walk.memo_windows() > 0
            && self.walk.memo_windows() + positions.len() > ceiling
        {
            self.walk.release();
            sweeping.engine_settles = self.walk.settles();
        } else if self.walk.settles() - sweeping.engine_settles >= ENGINE_WINDOWS {
            self.walk.release_engine();
            sweeping.engine_settles = self.walk.settles();
        }
        self.walk.walk_text(&sweeping.raw, &mut sweeping.formed)?;
        sweeping.expected.clear();
        for (at, token) in sweeping.formed.iter().enumerate() {
            let settled = self.walk.stream()[at];
            let next = sweeping.formed.get(at + 1).copied();
            let name = self.expected(*token, next, settled);
            sweeping.expected.push(name);
        }
        let (text, shaped, result) = (&sweeping.text, &mut sweeping.shaped, &mut sweeping.result);
        result.sequences += 1;
        self.shaper.shape(text, &self.features, shaped)?;
        result.shaping_runs += 1;
        let hidden = zwnj_slots(text, shaped);
        let mut modes = std::mem::take(&mut result.modes);
        {
            let mut sink = Divergences::new(result, text, positions, symbols);
            if text
                .iter()
                .any(|codepoint| self.facts.splitters.contains(codepoint))
            {
                let (shaper, features, segments) =
                    (&mut self.shaper, &self.features, &mut self.segments);
                check_split_buffer(
                    text,
                    shaped,
                    &hidden,
                    self.facts,
                    &mut |segment, out| {
                        segments.shape(segment, out, |segment, out| {
                            shaper.shape(segment, features, out)
                        })
                    },
                    &mut sink,
                )?;
            }
            check_glyph_names(
                shaped,
                &hidden,
                &sweeping.expected,
                &self.names,
                &mut sink,
                &mut modes,
            );
            check_heights(shaped, &self.facts.glyphs, &mut sink);
            if let Some(anchors) = &self.facts.anchors {
                check_join_gaps(shaped, anchors, &self.facts.glyphs, &mut sink);
            }
            if let Some(kern) = &self.facts.kern {
                check_break_advances(
                    shaped,
                    &hidden,
                    self.facts.anchors.as_deref(),
                    kern,
                    self.facts,
                    &mut sink,
                );
            }
        }
        result.modes = modes;
        sweeping.counted(plan);
        Ok(())
    }

    /// Shapes and checks one text of the overlay's, given by its symbols' alphabet positions, into `sweeping`'s result: its expected names are its symbols' overlay labels, and it gets the split-buffer check when it holds a splitter, then the name check, then the isolated-position check. Nothing settles.
    fn sweep_overlay_text(
        &mut self,
        positions: &[usize],
        sweeping: &mut Sweeping,
    ) -> Result<(), String> {
        let symbols = self.alphabet.len();
        let labels = self.overlay.as_deref().expect("an overlay unit has labels");
        sweeping.text.clear();
        sweeping.text.extend(
            positions
                .iter()
                .map(|position| self.facts.alphabet[*position]),
        );
        sweeping.expected.clear();
        for (at, position) in positions.iter().enumerate() {
            sweeping
                .expected
                .push(match self.alphabet[*position].kind() {
                    TokenKind::NamerDot => self
                        .dots
                        .before(positions.get(at + 1).map(|next| self.alphabet[*next])),
                    _ => labels[*position],
                });
        }
        let (text, shaped, result) = (&sweeping.text, &mut sweeping.shaped, &mut sweeping.result);
        result.sequences += 1;
        self.shaper.shape(text, &self.features, shaped)?;
        result.shaping_runs += 1;
        let hidden = zwnj_slots(text, shaped);
        let mut modes = std::mem::take(&mut result.modes);
        {
            let mut sink = Divergences::new(result, text, positions, symbols);
            if text
                .iter()
                .any(|codepoint| self.facts.splitters.contains(codepoint))
            {
                let (shaper, features, segments) =
                    (&mut self.shaper, &self.features, &mut self.segments);
                check_split_buffer(
                    text,
                    shaped,
                    &hidden,
                    self.facts,
                    &mut |segment, out| {
                        segments.shape(segment, out, |segment, out| {
                            shaper.shape(segment, features, out)
                        })
                    },
                    &mut sink,
                )?;
            }
            check_glyph_names(
                shaped,
                &hidden,
                &sweeping.expected,
                &self.names,
                &mut sink,
                &mut modes,
            );
            check_isolated_positions(shaped, &hidden, self.facts, &mut sink);
        }
        result.modes = modes;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn slot(id: u32, cluster: u32, x_advance: i32, x_offset: i32) -> Glyph {
        Glyph {
            id,
            cluster,
            x_advance,
            y_advance: 0,
            x_offset,
            y_offset: 0,
        }
    }

    /// Glyphs 0 `space`, 1 `uni200C`, 2 `a`, 3 `b`, 4 `periodcentered.lowered`, 5 `periodcentered`, with advances 100, 0, 300, 400, 200, 200; `a` exits and `b` enters at height 0, `a`'s exit 300 to the right of its origin and `b`'s entry at its own origin; and a kern assignment in which `a` leads into `b` by -50 and `b` into `a` by 0, `a` follows nothing, and `b` leads nothing past `b`.
    fn facts() -> Facts {
        let glyphs: Vec<String> = [
            "space",
            "uni200C",
            "a",
            "b",
            "periodcentered.lowered",
            "periodcentered",
        ]
        .map(str::to_owned)
        .to_vec();
        let mut anchors = vec![Anchors::default(); glyphs.len()];
        anchors[2].exit = Some((300, 0));
        anchors[3].entry = Some((0, 0));
        let mut values: HashMap<(u32, u32), i64> = HashMap::default();
        values.insert((0, 1), -50);
        values.insert((2, 3), 0);
        let kern = Kern {
            leading: vec![None, None, Some(0), Some(2), None, None],
            following: vec![None, None, Some(3), Some(1), None, None],
            values,
        };
        Facts {
            advances: vec![100, 0, 300, 400, 200, 200],
            outlines: vec![0, 1, 2, 3, 4, 4],
            anchors: Some(anchors),
            kern: Some(kern),
            boundary: vec![true, true, false, false, true, true],
            splitters: vec![0x20, ZWNJ],
            alphabet: vec![0x20, 0x61, 0x62, ZWNJ],
            cells: HashMap::default(),
            glyphs,
            overlay: None,
            cosmetic: Vec::new(),
        }
    }

    fn sink_for<'r>(
        result: &'r mut UnitResult,
        text: &'r [u32],
        positions: &'r [usize],
    ) -> Divergences<'r> {
        Divergences::new(result, text, positions, 4)
    }

    /// `sweep_texts`: with a last symbol, the texts of a length run over the other positions in product order, the rightmost fastest, and end in the symbol; without one every position runs; with one group of wanted positions, only the texts holding one of them are yielded, and every text is when the last symbol is wanted; with several, only the texts holding one of each group, as a filter of every text gives them.
    #[test]
    fn the_texts_of_a_length_come_in_product_order() {
        let collect = |length: usize, last: Option<usize>, wanted: &[Vec<bool>]| {
            let mut texts = LengthTexts::new(3, length, last, wanted);
            let mut out: Vec<Vec<usize>> = Vec::new();
            while let Some(positions) = texts.next_text() {
                out.push(positions.to_vec());
            }
            assert!(texts.next_text().is_none(), "the texts stay finished");
            out
        };
        assert_eq!(collect(1, Some(2), &[]), vec![vec![2]]);
        assert_eq!(collect(1, None, &[]), vec![vec![0], vec![1], vec![2]]);
        assert_eq!(
            collect(3, Some(1), &[]),
            vec![
                vec![0, 0, 1],
                vec![0, 1, 1],
                vec![0, 2, 1],
                vec![1, 0, 1],
                vec![1, 1, 1],
                vec![1, 2, 1],
                vec![2, 0, 1],
                vec![2, 1, 1],
                vec![2, 2, 1],
            ]
        );
        let wanted = [vec![false, false, true]];
        assert_eq!(
            collect(3, Some(0), &wanted),
            vec![
                vec![0, 2, 0],
                vec![1, 2, 0],
                vec![2, 0, 0],
                vec![2, 1, 0],
                vec![2, 2, 0],
            ]
        );
        assert_eq!(collect(2, Some(2), &wanted).len(), 3);
        assert_eq!(
            collect(2, None, &wanted),
            vec![vec![0, 2], vec![1, 2], vec![2, 0], vec![2, 1], vec![2, 2]]
        );
        let groups = [vec![true, false, false], vec![false, true, true]];
        assert_eq!(
            collect(2, None, &groups),
            vec![vec![0, 1], vec![0, 2], vec![1, 0], vec![2, 0]]
        );
        assert_eq!(collect(2, Some(1), &groups), vec![vec![0, 1]]);
        for last in [None, Some(0), Some(1), Some(2)] {
            for length in 1..=5 {
                let filtered: Vec<Vec<usize>> = collect(length, last, &[])
                    .into_iter()
                    .filter(|text| text.contains(&0) && text.iter().any(|at| *at != 0))
                    .collect();
                assert_eq!(collect(length, last, &groups), filtered);
            }
        }
        assert!(LengthTexts::new(0, 2, None, &[]).next_text().is_none());
    }

    /// A list reads one text a line, as each symbol's alphabet position, in the list's order and with every repeat kept, its longest text giving the horizon; a line that is not code points, that holds none, that names a code point outside the alphabet, or that is too long to rank is refused naming its line.
    #[test]
    fn a_text_list_reads_each_line_as_alphabet_positions() {
        let alphabet = [0x20, 0x61, 0x62, ZWNJ];
        let list = TextList::read("62 61 200C 20\n61\n\n", &alphabet);
        let error = list.expect_err("a blank line holds no text");
        assert_eq!(error, "line 3 holds no code point");
        let list = TextList::read("62 61 200C 20\n61\n61 62\n61\n", &alphabet).expect("a list");
        let texts: Vec<&[usize]> = list.iter().collect();
        assert_eq!(
            texts,
            vec![&[2, 1, 3, 0][..], &[1][..], &[1, 2][..], &[1][..]]
        );
        assert_eq!(
            UnitTexts::List(list).horizon(),
            4,
            "a list's horizon is its longest text"
        );
        let empty = TextList::read("", &alphabet).expect("an empty list");
        assert!(empty.iter().next().is_none() && empty.longest() == 0);
        for (input, needle) in [
            ("61\n6x\n", "line 2: \"6x\" is not a code point"),
            ("61 63\n", "line 1: U+0063 is not a symbol"),
            ("D800\n", "line 1: \"D800\" is not a code point"),
        ] {
            let error = TextList::read(input, &alphabet).expect_err(needle);
            assert!(error.contains(needle), "{error}");
        }
        let longest = ["61"; 64].join(" ");
        let error = TextList::read(&longest, &alphabet).expect_err("4^64 is 2^128");
        assert!(
            error.contains("64 code points, too many to rank over 4"),
            "{error}"
        );
        assert!(TextList::read(&["61"; 63].join(" "), &alphabet).is_ok());
        assert!(rank_fits(47, 23) && !rank_fits(47, 24));
    }

    /// A listed text's divergences are ranked by its symbols read as a number over the alphabet, whatever its place in the list, so a list out of product order keeps each text's product-order rank, and each kind's first appearance is where the list first meets it.
    #[test]
    fn a_listed_text_is_ranked_by_its_symbols_not_its_place_in_the_list() {
        let alphabet = [0x20, 0x61, 0x62, ZWNJ];
        let list = TextList::read("62 61\n61\n20 62 61\n62 61\n", &alphabet).expect("a list");
        let mut result = UnitResult::default();
        for (positions, kind) in list.iter().zip(["gap", "name", "gap", "kern"]) {
            let text: Vec<u32> = positions.iter().map(|at| alphabet[*at]).collect();
            let mut sink = Divergences::new(&mut result, &text, positions, alphabet.len());
            sink.append(kind, 0, || ("x".to_owned(), "y".to_owned()));
        }
        let ranks: Vec<(usize, u128)> = result
            .exemplars
            .iter()
            .map(|exemplar| (exemplar.length, exemplar.rank))
            .collect();
        assert_eq!(ranks, vec![(2, 9), (1, 1), (3, 2 * 4 + 1), (2, 9)]);
        assert_eq!(
            result.first_seen,
            vec![("gap", (2, 9, 0)), ("name", (1, 1, 0)), ("kern", (2, 9, 0))]
        );
        assert_eq!(result.by_kind, vec![("gap", 2), ("name", 1), ("kern", 1)]);
    }

    /// The tally counts every divergence, keeps the first twenty in full with their text's product-order rank, and records each kind where it first appears, with the divergence's index among its text's divergences; a kind first seen after the exemplars are full still records where.
    #[test]
    fn the_tally_keeps_twenty_and_records_where_each_kind_first_appears() {
        let mut result = UnitResult::default();
        let text = [0x61, 0x62, 0x20];
        let positions = [1, 2, 0];
        for _ in 0..25 {
            let mut sink = sink_for(&mut result, &text, &positions);
            sink.append("name", 0, || ("x".to_owned(), "y".to_owned()));
        }
        let mut sink = sink_for(&mut result, &text, &positions);
        sink.append("gap", 2, || {
            unreachable!("a divergence past the exemplars is not spelled")
        });
        sink.append("kern", 1, || unreachable!("nor is this one"));
        assert_eq!(result.by_kind, vec![("name", 25), ("gap", 1), ("kern", 1)]);
        assert_eq!(result.exemplars.len(), EXEMPLAR_LIMIT);
        let rank = 4 * 4 + 2 * 4;
        assert_eq!(
            result.first_seen,
            vec![
                ("name", (3, rank, 0)),
                ("gap", (3, rank, 0)),
                ("kern", (3, rank, 1))
            ]
        );
        assert_eq!(
            result.exemplars[0],
            Exemplar {
                text: "ab ".to_owned(),
                position: 0,
                expected: "x".to_owned(),
                got: "y".to_owned(),
                kind: "name",
                length: 3,
                rank,
            }
        );
        assert_eq!(
            result.json("default"),
            format!(
                "{{\"config\":\"default\",\"sequences\":0,\"shaping_runs\":0,\"divergences_by_kind\":{{\"name\":25,\"gap\":1,\"kern\":1}},\"first_seen\":{{\"name\":[3,{rank},0],\"gap\":[3,{rank},0],\"kern\":[3,{rank},1]}},\"exemplars\":[{}],\"modes\":[]}}",
                vec![format!("{{\"text\":\"ab \",\"position\":0,\"expected\":\"x\",\"got\":\"y\",\"kind\":\"name\",\"length\":3,\"rank\":{rank}}}"); EXEMPLAR_LIMIT].join(",")
            )
        );
    }

    /// The names comparison: a ZWNJ slot and an expected ZWNJ name compare as the sentinel, the namer dot's two glyphs each as itself, a count that differs only by ZWNJ slots compares with them dropped and records the mode, any other count difference is a length divergence, and the first differing name is a name divergence at its index.
    #[test]
    fn the_names_compare_after_normalization() {
        let facts = facts();
        let mut names = Names::new(&facts.glyphs);
        let text = [0x61, ZWNJ, 0xB7];
        let shaped = [slot(2, 0, 300, 0), slot(0, 1, 0, 0), slot(4, 2, 200, 0)];
        let hidden = zwnj_slots(&text, &shaped);
        assert_eq!(hidden, vec![false, true, false]);
        let a = names.expected("a");
        let zwnj = names.expected("uni200C");
        let dot = names.expected("periodcentered.lowered");
        let plain = names.expected("periodcentered");
        assert_eq!(zwnj, SENTINEL);
        let check = |expected: &[u32]| {
            let mut result = UnitResult::default();
            let mut modes = BTreeSet::new();
            let positions = [1, 3, 0];
            let mut sink = sink_for(&mut result, &text, &positions);
            check_glyph_names(&shaped, &hidden, expected, &names, &mut sink, &mut modes);
            (result, modes)
        };
        let (clean, modes) = check(&[a, zwnj, dot]);
        assert!(clean.by_kind.is_empty() && modes.is_empty());
        let (dropped, modes) = check(&[a, dot]);
        assert!(dropped.by_kind.is_empty());
        assert_eq!(modes.into_iter().collect::<Vec<_>>(), vec![ZWNJ_DROPPED]);
        let (short, _) = check(&[a]);
        assert_eq!(
            (short.exemplars[0].kind, short.exemplars[0].position),
            ("length", -1)
        );
        assert_eq!(
            (&*short.exemplars[0].expected, &*short.exemplars[0].got),
            ("1 glyphs", "3 glyphs")
        );
        let b = names
            .texts
            .iter()
            .position(|text| text == "b")
            .expect("b is a glyph") as u32;
        let (raised, _) = check(&[a, zwnj, plain]);
        assert_eq!(
            (
                raised.exemplars[0].kind,
                &*raised.exemplars[0].expected,
                &*raised.exemplars[0].got
            ),
            ("name", "periodcentered", "periodcentered.lowered")
        );
        let (named, _) = check(&[a, b, dot]);
        assert_eq!(named.by_kind, vec![("name", 1)]);
        assert_eq!(
            (
                named.exemplars[0].position,
                &*named.exemplars[0].expected,
                &*named.exemplars[0].got
            ),
            (1, "b", "<zwnj>")
        );
    }

    /// A slot with a y offset, up or down, is a height divergence at its place, the first such slot alone; slots with none raise nothing.
    #[test]
    fn a_slot_off_its_height_is_a_divergence() {
        let facts = facts();
        let text = [0x61, 0x62, 0x62];
        let check = |offsets: [i32; 3]| {
            let mut result = UnitResult::default();
            let mut shaped = [slot(2, 0, 300, 0), slot(3, 1, 400, 0), slot(3, 2, 400, 0)];
            for (glyph, offset) in shaped.iter_mut().zip(offsets) {
                glyph.y_offset = offset;
            }
            let mut sink = sink_for(&mut result, &text, &[1, 2, 2]);
            check_heights(&shaped, &facts.glyphs, &mut sink);
            result
        };
        assert!(check([0, 0, 0]).by_kind.is_empty());
        for (offsets, position, got) in [
            ([0, -50, 0], 1, "y offset -50"),
            ([0, 0, 50], 2, "y offset 50"),
            ([0, 50, 50], 1, "y offset 50"),
        ] {
            let found = check(offsets);
            assert_eq!(found.by_kind, vec![("height", 1)]);
            assert_eq!(
                (
                    found.exemplars[0].position,
                    &*found.exemplars[0].expected,
                    &*found.exemplars[0].got
                ),
                (position, "y offset 0 (b)", got)
            );
        }
    }

    /// A join whose exit and entry meet at one height must meet at one point; a gap names both points and both glyphs, and a pair at two heights is no join.
    #[test]
    fn a_join_gap_names_both_points() {
        let facts = facts();
        let anchors = facts.anchors.as_ref().expect("the fixture has anchors");
        let text = [0x61, 0x62];
        let positions = [1, 2];
        let gap = |advance: i32| {
            let mut result = UnitResult::default();
            let mut sink = sink_for(&mut result, &text, &positions);
            check_join_gaps(
                &[slot(2, 0, advance, 0), slot(3, 1, 400, 0)],
                anchors,
                &facts.glyphs,
                &mut sink,
            );
            result
        };
        assert!(gap(300).by_kind.is_empty());
        let wide = gap(350);
        assert_eq!(wide.by_kind, vec![("gap", 1)]);
        assert_eq!(
            (&*wide.exemplars[0].expected, &*wide.exemplars[0].got),
            (
                "gap 0 at junction (exit (300, 0))",
                "entry (350, 0) (a -> b)"
            )
        );
    }

    /// The height a pair meets at is where its slots put the two anchors, y offsets included: a slot moved off its height makes no gap with its neighbor whatever its advance, and a slot moved onto it does.
    #[test]
    fn a_join_gap_is_judged_where_the_slots_put_the_anchors() {
        let facts = facts();
        let mut anchors = facts.anchors.clone().expect("the fixture has anchors");
        let kinds = |anchors: &[Anchors], y_offset: i32| {
            let mut result = UnitResult::default();
            let mut second = slot(3, 1, 400, 0);
            second.y_offset = y_offset;
            let mut sink = sink_for(&mut result, &[0x61, 0x62], &[1, 2]);
            check_join_gaps(
                &[slot(2, 0, 350, 0), second],
                anchors,
                &facts.glyphs,
                &mut sink,
            );
            result.by_kind
        };
        assert_eq!(kinds(&anchors, 0), vec![("gap", 1)]);
        assert!(kinds(&anchors, 50).is_empty());
        anchors[3].entry = Some((0, -50));
        assert!(kinds(&anchors, 0).is_empty());
        assert_eq!(kinds(&anchors, 50), vec![("gap", 1)]);
    }

    /// A break's advance is the glyph's `hmtx` advance plus the kern before the next glyph that is not a ZWNJ slot; a join is skipped; a pair whose sides are no facing pair is a kern-side divergence, and a wrong advance a kern divergence; a boundary glyph with no side kerns by nothing.
    #[test]
    fn a_break_advances_by_its_kern() {
        let facts = facts();
        let kern = facts.kern.as_ref().expect("the fixture kerns");
        let check = |text: &[u32], shaped: &[Glyph], anchors: Option<&[Anchors]>| {
            let mut result = UnitResult::default();
            let positions = vec![0; text.len()];
            let hidden = zwnj_slots(text, shaped);
            let mut sink = sink_for(&mut result, text, &positions);
            check_break_advances(shaped, &hidden, anchors, kern, &facts, &mut sink);
            result
        };
        let anchors = facts.anchors.as_deref();
        let joined = [slot(2, 0, 300, 0), slot(3, 1, 400, 0)];
        assert!(check(&[0x61, 0x62], &joined, anchors).by_kind.is_empty());
        let unjoined = check(&[0x61, 0x62], &joined, None);
        assert_eq!(unjoined.by_kind, vec![("kern", 1)]);
        assert_eq!(
            (
                &*unjoined.exemplars[0].expected,
                &*unjoined.exemplars[0].got
            ),
            ("advance 250 (a: hmtx plus kern -50)", "advance 300")
        );
        let across = [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)];
        assert!(check(&[0x61, ZWNJ, 0x62], &across, None).by_kind.is_empty());
        let sideless = check(
            &[0x62, 0x62],
            &[slot(3, 0, 400, 0), slot(3, 1, 400, 0)],
            None,
        );
        assert_eq!(sideless.by_kind, vec![("kern-side", 1)]);
        assert_eq!(
            (
                &*sideless.exemplars[0].expected,
                &*sideless.exemplars[0].got
            ),
            (
                "a facing pair in kern-classes.json for b | b",
                "no facing pair of their sides"
            )
        );
        let spaced = [slot(2, 0, 300, 0), slot(0, 1, 100, 0)];
        assert!(check(&[0x61, 0x20], &spaced, None).by_kind.is_empty());
        let mut apart = facts.anchors.clone().expect("the fixture has anchors");
        apart[3].entry = Some((0, 250));
        assert_eq!(
            check(&[0x61, 0x62], &joined, Some(&apart)).by_kind,
            vec![("kern", 1)],
            "an exit and an entry at two heights are no join, so the pair kerns"
        );
        let wide = check(
            &[0x62, 0x61],
            &[slot(3, 0, 400, 0), slot(2, 1, 350, 0)],
            None,
        );
        assert_eq!(wide.by_kind, vec![("kern", 1)], "the last slot is checked");
        assert_eq!(
            (
                wide.exemplars[0].position,
                &*wide.exemplars[0].expected,
                &*wide.exemplars[0].got
            ),
            (1, "advance 300 (a: hmtx plus kern 0)", "advance 350")
        );
    }

    /// Every break the kern assignment reaches: a facing pair whose kern is 0 advances by its `hmtx` advance alone; the kern across a ZWNJ is checked as at any other break; a space ends the kern, so the letter before it advances by its `hmtx` advance; a ZWNJ at the end of the run leaves the slot before it unkerned; and a letter the assignment gives no side on its face is a kern-side divergence.
    #[test]
    fn every_break_advances_by_its_hmtx_advance_plus_its_kern() {
        let facts = facts();
        let kern = facts.kern.as_ref().expect("the fixture kerns");
        let kinds = |kern: &Kern, text: &[u32], shaped: &[Glyph]| {
            let mut result = UnitResult::default();
            let positions = vec![0; text.len()];
            let hidden = zwnj_slots(text, shaped);
            let mut sink = sink_for(&mut result, text, &positions);
            check_break_advances(shaped, &hidden, None, kern, &facts, &mut sink);
            result.by_kind
        };
        let unkerned = [0x62, 0x61];
        assert!(kinds(kern, &unkerned, &[slot(3, 0, 400, 0), slot(2, 1, 300, 0)]).is_empty());
        assert_eq!(
            kinds(kern, &unkerned, &[slot(3, 0, 350, 0), slot(2, 1, 300, 0)]),
            vec![("kern", 1)]
        );
        let across = [0x61, ZWNJ, 0x62];
        assert_eq!(
            kinds(
                kern,
                &across,
                &[slot(2, 0, 300, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)]
            ),
            vec![("kern", 1)]
        );
        let spaced = [0x61, 0x20, 0x62];
        assert!(
            kinds(
                kern,
                &spaced,
                &[slot(2, 0, 300, 0), slot(0, 1, 100, 0), slot(3, 2, 400, 0)]
            )
            .is_empty()
        );
        assert_eq!(
            kinds(
                kern,
                &spaced,
                &[slot(2, 0, 250, 0), slot(0, 1, 100, 0), slot(3, 2, 400, 0)]
            ),
            vec![("kern", 1)]
        );
        assert!(kinds(kern, &[0x61, ZWNJ], &[slot(2, 0, 300, 0), slot(1, 1, 0, 0)]).is_empty());
        let mut sideless = Kern {
            leading: kern.leading.clone(),
            following: kern.following.clone(),
            values: kern.values.clone(),
        };
        sideless.leading[3] = None;
        assert_eq!(
            kinds(
                &sideless,
                &unkerned,
                &[slot(3, 0, 400, 0), slot(2, 1, 300, 0)]
            ),
            vec![("kern-side", 1)]
        );
    }

    /// The namer dot is a boundary glyph that the assignment can give sides, as it gives a registry kern glyph: with a side it kerns against a letter like any other glyph, and a letter and the dot with sides that are no facing pair are a missed break; without one, as `periodcentered.lowered` has none, it ends the kern, and so does a dot beside a letter when the assignment gives sides to letters alone.
    #[test]
    fn the_namer_dot_kerns_once_it_has_a_side() {
        let facts = facts();
        let mut kern = Kern {
            leading: vec![None, None, Some(0), None, None, Some(4)],
            following: vec![None, None, Some(3), None, None, Some(5)],
            values: HashMap::default(),
        };
        kern.values.insert((0, 5), -50);
        kern.values.insert((4, 3), -100);
        let dotted = [slot(2, 0, 250, 0), slot(5, 1, 200, 0), slot(2, 2, 300, 0)];
        assert_eq!(
            kern_after(&dotted, 0, Some(1), &kern, &facts.boundary),
            Some(-50)
        );
        assert_eq!(
            kern_after(&dotted, 1, Some(2), &kern, &facts.boundary),
            Some(-100)
        );
        let space = [slot(2, 0, 300, 0), slot(0, 1, 100, 0)];
        assert_eq!(
            kern_after(&space, 0, Some(1), &kern, &facts.boundary),
            Some(0)
        );
        let lowered = [slot(2, 0, 300, 0), slot(4, 1, 200, 0)];
        assert_eq!(
            kern_after(&lowered, 0, Some(1), &kern, &facts.boundary),
            Some(0)
        );
        let letters_only = Kern {
            leading: vec![None, None, Some(0), None, None, None],
            following: vec![None, None, Some(3), None, None, None],
            values: HashMap::default(),
        };
        assert_eq!(
            kern_after(&dotted, 0, Some(1), &letters_only, &facts.boundary),
            Some(0)
        );
        let missing = Kern {
            leading: vec![None, None, Some(0), None, None, None],
            following: vec![None, None, None, None, None, Some(5)],
            values: HashMap::default(),
        };
        assert_eq!(
            kern_after(&dotted, 0, Some(1), &missing, &facts.boundary),
            None
        );
    }

    /// The split-buffer check drops the splitter slots, shapes each segment alone, and compares slot by slot with the kern across a ZWNJ taken off; a different count is a split-length divergence and a different slot a split divergence naming both glyphs. Without the kern assignment no kern is taken off, so the same buffer is a split divergence.
    #[test]
    fn a_split_buffer_matches_its_segments() {
        let facts = facts();
        let text = [0x61, ZWNJ, 0x62];
        let positions = [1, 3, 2];
        let full = [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)];
        let hidden = zwnj_slots(&text, &full);
        let check = |segments: &[&[Glyph]]| {
            let mut result = UnitResult::default();
            let mut sink = sink_for(&mut result, &text, &positions);
            let mut asked: Vec<Vec<u32>> = Vec::new();
            let mut next = segments.iter();
            check_split_buffer(
                &text,
                &full,
                &hidden,
                &facts,
                &mut |segment, out| {
                    asked.push(segment.to_vec());
                    out.clear();
                    out.extend_from_slice(next.next().expect("one shape a segment"));
                    Ok(())
                },
                &mut sink,
            )
            .expect("the stand-in shaper shapes");
            assert_eq!(asked, vec![vec![0x61], vec![0x62]]);
            result
        };
        assert!(
            check(&[&[slot(2, 0, 300, 0)], &[slot(3, 0, 400, 0)]])
                .by_kind
                .is_empty()
        );
        let moved = check(&[&[slot(2, 0, 300, 0)], &[slot(3, 0, 400, 50)]]);
        assert_eq!(moved.by_kind, vec![("split", 1)]);
        assert_eq!(
            (
                moved.exemplars[0].position,
                &*moved.exemplars[0].expected,
                &*moved.exemplars[0].got
            ),
            (1, "b (split halves)", "b (full)")
        );
        let mut raised = slot(3, 0, 400, 0);
        raised.y_offset = 50;
        assert_eq!(
            check(&[&[slot(2, 0, 300, 0)], &[raised]]).by_kind,
            vec![("split", 1)]
        );
        let short = check(&[&[slot(2, 0, 300, 0)], &[]]);
        assert_eq!(short.by_kind, vec![("split-length", 1)]);
        assert_eq!(
            (&*short.exemplars[0].expected, &*short.exemplars[0].got),
            ("1 glyphs (split)", "2 glyphs (full)")
        );
        let mut blind = super::tests::facts();
        blind.kern = None;
        let mut result = UnitResult::default();
        {
            let mut sink = sink_for(&mut result, &text, &positions);
            let halves = [[slot(2, 0, 300, 0)], [slot(3, 0, 400, 0)]];
            let mut segments = halves.iter();
            check_split_buffer(
                &text,
                &full,
                &hidden,
                &blind,
                &mut |_segment, out| {
                    out.clear();
                    out.extend_from_slice(segments.next().expect("one shape a segment"));
                    Ok(())
                },
                &mut sink,
            )
            .expect("the stand-in shaper shapes");
        }
        assert_eq!(
            result.by_kind,
            vec![("split", 1)],
            "without the kern assignment the kern across the ZWNJ stays on the slot before it"
        );
    }

    /// The memo shapes a segment of up to [`SEGMENT_MEMO_LENGTH`] symbols once and gives its kept slots after that, telling segments of different lengths apart; a longer segment is shaped every time, and a shaping that fails is an error the memo keeps nothing for.
    #[test]
    fn a_short_segment_is_shaped_once_and_a_long_one_every_time() {
        let mut memo = SegmentMemo::default();
        let mut asked: Vec<Vec<u32>> = Vec::new();
        let mut out: Vec<Glyph> = Vec::new();
        let mut shape = |memo: &mut SegmentMemo, segment: &[u32], out: &mut Vec<Glyph>| {
            memo.shape(segment, out, |segment, out| {
                asked.push(segment.to_vec());
                out.clear();
                out.extend(
                    (0u32..)
                        .zip(segment)
                        .map(|(cluster, codepoint)| slot(*codepoint, cluster, 100, 0)),
                );
                Ok(())
            })
            .expect("the stand-in shaper shapes");
        };
        let short: Vec<u32> = (0x61..).take(SEGMENT_MEMO_LENGTH).collect();
        let long: Vec<u32> = (0x61..).take(SEGMENT_MEMO_LENGTH + 1).collect();
        for _ in 0..2 {
            out.push(slot(9, 9, 9, 9));
            shape(&mut memo, &short, &mut out);
            assert_eq!(
                out.iter().map(|glyph| glyph.id).collect::<Vec<_>>(),
                short,
                "the slots replace what the buffer held"
            );
            shape(&mut memo, &[0x61], &mut out);
            shape(&mut memo, &long, &mut out);
        }
        assert_eq!(
            asked,
            vec![short.clone(), vec![0x61], long.clone(), long.clone()]
        );
        let failed = memo.shape(&[0x7A], &mut out, |_segment, _out| {
            Err("no shaper".to_owned())
        });
        assert_eq!(failed, Err("no shaper".to_owned()));
        let mut retried = false;
        memo.shape(&[0x7A], &mut out, |_segment, out| {
            retried = true;
            out.clear();
            Ok(())
        })
        .expect("the stand-in shaper shapes");
        assert!(retried, "a failed shaping is not kept");
    }

    /// Through the memo the split-buffer check finds what it finds shaping every segment again: each text's own segments, the kept ones and the ones shaped for it, against its whole-run shaping, whose divergence it reports however the halves were shaped before.
    #[test]
    fn a_memoized_split_buffer_finds_what_reshaping_finds() {
        let facts = facts();
        let text = [0x61, ZWNJ, 0x62];
        let positions = [1, 3, 2];
        fn halves(segment: &[u32], out: &mut Vec<Glyph>) -> Result<(), String> {
            out.clear();
            out.push(match segment {
                [0x61] => slot(2, 0, 300, 0),
                [0x62] => slot(3, 0, 400, 0),
                _ => unreachable!("the text has two segments"),
            });
            Ok(())
        }
        let mut memo = SegmentMemo::default();
        let mut shaped = 0;
        let fulls = [
            [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)],
            [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 50)],
            [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)],
        ];
        let mut found: Vec<Vec<(&str, u64)>> = Vec::new();
        for full in &fulls {
            let hidden = zwnj_slots(&text, full);
            let mut result = UnitResult::default();
            let mut fresh = UnitResult::default();
            {
                let mut sink = sink_for(&mut result, &text, &positions);
                check_split_buffer(
                    &text,
                    full,
                    &hidden,
                    &facts,
                    &mut |segment, out| {
                        memo.shape(segment, out, |segment, out| {
                            shaped += 1;
                            halves(segment, out)
                        })
                    },
                    &mut sink,
                )
                .expect("the stand-in shaper shapes");
                let mut sink = sink_for(&mut fresh, &text, &positions);
                check_split_buffer(&text, full, &hidden, &facts, &mut halves, &mut sink)
                    .expect("the stand-in shaper shapes");
            }
            assert_eq!(result, fresh);
            found.push(result.by_kind);
        }
        assert_eq!(shaped, 2, "each segment is shaped once");
        assert_eq!(found, vec![vec![], vec![("split", 1)], vec![]]);
    }

    /// A facts file reads into its per-glyph tables, its overlay and its cosmetic renames, and one whose per-glyph list is short, which names a glyph twice, which is in another format, whose overlay labels are not one a symbol, or which gives one configuration's cosmetic features twice is refused with a message naming what is wrong.
    #[test]
    fn a_facts_file_reads_and_a_malformed_one_is_refused() {
        let good = r#"{"format":"ams-sweep-facts/2","glyphs":["space","a","b"],"advances":[100,300,400],"outlines":[0,1,1],"anchors":[[null,null],[null,[300,0]],[[0,0],null]],"kern":{"leading":{"a":"L","zzz":"L"},"following":{"b":"F"},"values":[["L","F",-50]]},"boundary_glyphs":["space","periodcentered"],"splitters":[32,8204],"alphabet":[32,97,98],"cells":[["qsA.half","a"]],"overlay":{"features":["ss10"],"labels":["space","a.ss10","b.ss10"]},"cosmetic":[[["ss06"],[["a","a.ss06"]]],[["ss07","ss06"],[]]]}"#;
        let facts = Facts::read(good).expect("the facts read");
        assert_eq!(facts.advances, vec![100, 300, 400]);
        assert_eq!(facts.boundary, vec![true, false, false]);
        let anchors = facts.anchors.as_ref().expect("anchors");
        assert_eq!(anchors[1].exit, Some((300, 0)));
        assert_eq!(anchors[2].entry, Some((0, 0)));
        let kern = facts.kern.as_ref().expect("kern");
        assert_eq!(kern.value(1, 2), Some(-50));
        assert_eq!(kern.value(2, 1), None);
        assert_eq!(facts.cells.get("qsA.half").map(String::as_str), Some("a"));
        let overlay = facts.overlay.as_ref().expect("an overlay");
        assert_eq!(
            (&overlay.features[..], &overlay.labels[..]),
            (
                &["ss10".to_owned()][..],
                &["space", "a.ss10", "b.ss10"].map(str::to_owned)[..]
            )
        );
        assert_eq!(facts.cosmetic.len(), 2);
        assert_eq!(
            facts.cosmetic[0].renames.get("a").map(String::as_str),
            Some("a.ss06")
        );
        assert_eq!(
            facts.cosmetic[1].features,
            ["ss06", "ss07"]
                .map(str::to_owned)
                .into_iter()
                .collect::<BTreeSet<String>>()
        );
        let bare = good
            .replace(
                r#"{"features":["ss10"],"labels":["space","a.ss10","b.ss10"]}"#,
                "null",
            )
            .replace(
                r#"[[["ss06"],[["a","a.ss06"]]],[["ss07","ss06"],[]]]"#,
                "[]",
            );
        let bare = Facts::read(&bare).expect("facts with no overlay and no cosmetic set");
        assert!(bare.overlay.is_none() && bare.cosmetic.is_empty());
        for (broken, needle) in [
            (
                good.replace("[100,300,400]", "[100,300]"),
                "advances hold 2 entries for 3 glyphs",
            ),
            (
                good.replace(r#"["space","a","b"]"#, r#"["space","a","a"]"#),
                "the glyph \"a\" twice",
            ),
            (
                good.replace("ams-sweep-facts/2", "ams-sweep-facts/1"),
                "not \"ams-sweep-facts/2\"",
            ),
            (good.replace(r#""kern":{"#, r#""kerning":{"#), "no \"kern\""),
            (
                good.replace(r#","b.ss10"]"#, "]"),
                "overlay labels hold 2 entries for 3 symbols",
            ),
            (
                good.replace(r#"["ss07","ss06"]"#, r#"["ss06"]"#),
                "the cosmetic features {\"ss06\"} twice",
            ),
            (
                good.replace(r#","cosmetic":"#, r#","cosmetics":"#),
                "no \"cosmetic\"",
            ),
        ] {
            let error = Facts::read(&broken).expect_err(needle);
            assert!(error.contains(needle), "{error}");
        }
    }

    fn plan<'a>(
        features: &[&'a str],
        settle_features: &[&'a str],
        memo_windows: Option<usize>,
    ) -> UnitPlan<'a> {
        UnitPlan {
            config: "c",
            features: features.to_vec(),
            settle_features: settle_features.to_vec(),
            memo_windows,
            simulated_prospect: true,
            follower_prefer_slots: true,
            progress: false,
            cache_stats: false,
        }
    }

    fn lengths(last: Option<u32>, triggers: &[u32]) -> UnitTexts {
        UnitTexts::Lengths(Lengths {
            max_length: 2,
            last,
            triggers: if triggers.is_empty() {
                Vec::new()
            } else {
                vec![triggers.to_vec()]
            },
        })
    }

    /// A unit whose features hold an overlay feature is the overlay's, whatever else they hold, and refuses a list, trigger letters, settlement features and a window ceiling, though not a last symbol; a unit whose features differ from its settlement features is a cosmetic configuration's, with the renames the facts give for its features, or else for the ones its settlement features leave out, and refuses a list, a last symbol and trigger letters; any other unit is a settlement configuration's and takes all of them.
    #[test]
    fn the_facts_decide_a_units_kind_from_its_features() {
        let mut facts = facts();
        facts.overlay = Some(Overlay {
            features: vec!["ss10".to_owned()],
            labels: ["space", "a.ss10", "b.ss10", "uni200C"]
                .map(str::to_owned)
                .to_vec(),
        });
        let mut renames: HashMap<String, String> = HashMap::default();
        renames.insert("a".to_owned(), "a.ss06".to_owned());
        facts.cosmetic.push(Cosmetic {
            features: ["ss07", "ss06"].map(str::to_owned).into_iter().collect(),
            renames,
        });
        let list = UnitTexts::List(TextList::default());
        let overlay = Kind::Overlay(&facts.overlay.as_ref().expect("an overlay").labels);
        assert_eq!(
            facts.kind(&plan(&["ss10"], &[], None), &lengths(Some(0x61), &[])),
            Ok(overlay)
        );
        assert!(matches!(
            facts.kind(&plan(&["ss06", "ss10"], &[], None), &lengths(None, &[])),
            Ok(Kind::Overlay(_))
        ));
        for (refused, texts) in [
            (plan(&["ss10"], &[], None), &list),
            (plan(&["ss10"], &[], None), &lengths(None, &[0x61])),
            (plan(&["ss10"], &["ss10"], None), &lengths(None, &[])),
            (plan(&["ss10"], &[], Some(9)), &lengths(None, &[])),
        ] {
            let error = facts.kind(&refused, texts).expect_err("refused");
            assert!(
                error.starts_with("an overlay unit settles nothing"),
                "{error}"
            );
        }
        let cosmetic = facts.kind(
            &plan(&["ss06", "ss07"], &["ss07"], Some(9)),
            &lengths(None, &[]),
        );
        let Ok(Kind::Cosmetic(found)) = cosmetic else {
            panic!("a cosmetic unit: {cosmetic:?}");
        };
        assert_eq!(found.get("a").map(String::as_str), Some("a.ss06"));
        for texts in [&list, &lengths(Some(0x61), &[]), &lengths(None, &[0x61])] {
            let error = facts
                .kind(&plan(&["ss06", "ss07"], &["ss07"], None), texts)
                .expect_err("refused");
            assert!(
                error.starts_with("a cosmetic configuration's unit"),
                "{error}"
            );
        }
        assert_eq!(
            facts.kind(&plan(&["ss06"], &[], None), &lengths(None, &[])),
            Err("the facts give no cosmetic renames for the features ss06".to_owned())
        );
        let every = plan(
            &["ss03", "ss04", "ss06", "ss07"],
            &["ss03", "ss04", "ss07"],
            None,
        );
        assert_eq!(
            facts.kind(&every, &lengths(None, &[])),
            Err(
                "the facts give no cosmetic renames for the features ss03,ss04,ss06,ss07"
                    .to_owned()
            )
        );
        let mut alone: HashMap<String, String> = HashMap::default();
        alone.insert("b".to_owned(), "b.ss06".to_owned());
        facts.cosmetic.push(Cosmetic {
            features: ["ss06".to_owned()].into_iter().collect(),
            renames: alone,
        });
        let Ok(Kind::Cosmetic(found)) = facts.kind(&every, &lengths(None, &[])) else {
            panic!("a cosmetic unit");
        };
        assert_eq!(found.get("b").map(String::as_str), Some("b.ss06"));
        let Ok(Kind::Cosmetic(found)) = facts.kind(
            &plan(&["ss06", "ss07"], &["ss07"], None),
            &lengths(None, &[]),
        ) else {
            panic!("a cosmetic unit");
        };
        assert_eq!(found.get("a").map(String::as_str), Some("a.ss06"));
        for texts in [&list, &lengths(Some(0x61), &[0x62])] {
            assert_eq!(
                facts.kind(&plan(&["ss07", "ss03"], &["ss03", "ss07"], Some(9)), texts),
                Ok(Kind::Settlement)
            );
        }
        facts.overlay = None;
        assert_eq!(
            facts.kind(&plan(&["ss10"], &["ss10"], None), &list),
            Ok(Kind::Settlement)
        );
    }

    /// Under the overlay a slot moved sideways or up is an overlay-position divergence that gives the offset, its advance being right.
    #[test]
    fn an_overlay_slot_moved_off_its_origin_diverges() {
        let facts = facts();
        for offset in [(50, 0), (0, 50)] {
            let mut moved = slot(3, 0, 400, offset.0);
            moved.y_offset = offset.1;
            let mut result = UnitResult::default();
            let mut sink = sink_for(&mut result, &[0x62], &[2]);
            check_isolated_positions(&[moved], &[false], &facts, &mut sink);
            assert_eq!(result.by_kind, vec![("overlay-position", 1)]);
            assert_eq!(
                (&*result.exemplars[0].expected, &*result.exemplars[0].got),
                (
                    "offset (0, 0) advance 400 (b)",
                    &*format!("offset ({}, {}) advance 400", offset.0, offset.1)
                )
            );
        }
    }

    /// Under the overlay each slot sits at zero offset with its `hmtx` advance plus its kern, a ZWNJ slot at zero advance; a slot anywhere else, or at another advance, is an overlay-position divergence naming the glyph, and given the kern assignment a pair with no facing sides is a kern-side divergence first.
    #[test]
    fn an_overlay_slot_sits_at_its_advance_plus_its_kern() {
        let mut facts = facts();
        let check = |facts: &Facts, text: &[u32], shaped: &[Glyph]| {
            let mut result = UnitResult::default();
            let positions = vec![0; text.len()];
            let hidden = zwnj_slots(text, shaped);
            let mut sink = sink_for(&mut result, text, &positions);
            check_isolated_positions(shaped, &hidden, facts, &mut sink);
            result
        };
        let kerned = [slot(2, 0, 250, 0), slot(1, 1, 0, 0), slot(3, 2, 400, 0)];
        assert!(
            check(&facts, &[0x61, ZWNJ, 0x62], &kerned)
                .by_kind
                .is_empty()
        );
        let unkerned = check(
            &facts,
            &[0x61, 0x62],
            &[slot(2, 0, 300, 0), slot(3, 1, 400, 0)],
        );
        assert_eq!(unkerned.by_kind, vec![("overlay-position", 1)]);
        assert_eq!(
            (
                unkerned.exemplars[0].position,
                &*unkerned.exemplars[0].expected,
                &*unkerned.exemplars[0].got
            ),
            (
                0,
                "offset (0, 0) advance 250 (a)",
                "offset (0, 0) advance 300"
            )
        );
        let lifted = [
            slot(2, 0, 250, 0),
            Glyph {
                y_offset: 7,
                ..slot(3, 1, 400, 0)
            },
        ];
        let moved = check(&facts, &[0x61, 0x62], &lifted);
        assert_eq!(
            (moved.exemplars[0].position, &*moved.exemplars[0].got),
            (1, "offset (0, 7) advance 400")
        );
        let wide_zwnj = [slot(2, 0, 250, 0), slot(1, 1, 5, 0), slot(3, 2, 400, 0)];
        let zwnj = check(&facts, &[0x61, ZWNJ, 0x62], &wide_zwnj);
        assert_eq!(
            (&*zwnj.exemplars[0].expected, zwnj.exemplars[0].position),
            ("offset (0, 0) advance 0 (uni200C)", 1)
        );
        let sideless = check(
            &facts,
            &[0x62, 0x62],
            &[slot(3, 0, 400, 0), slot(3, 1, 400, 0)],
        );
        assert_eq!(sideless.by_kind, vec![("kern-side", 1)]);
        facts.kern = None;
        assert!(
            check(
                &facts,
                &[0x61, 0x62],
                &[slot(2, 0, 300, 0), slot(3, 1, 400, 0)]
            )
            .by_kind
            .is_empty()
        );
    }
}
