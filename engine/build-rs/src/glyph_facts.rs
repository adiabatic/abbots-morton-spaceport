//! The glyph-facts sidecar, `Senior.glyph-facts.json` (`glyph_facts.document` and `glyph_facts.write`): for every glyph the chain mints, the facts its name does not carry, which the `data-expect` checker (`read_glyph_facts` in `engine/sweep-rs/src/pin_check.rs`) reads beside the font to check a pin's modifiers.
//!
//! An entry holds `traits`, its stance's traits sorted with no repeat, which a trait modifier such as `.half` or `.alt` asks for; `bitmap`, the sibling drawing its plan binds, which a modifier naming that drawing asks for (`.reaches-way-back`); and `isolated`, true for the glyph of a rune's isolated cell ([`crate::surface::isolated_cell`]) and for the bare cmap glyph, the two glyphs a token's `.∅` accepts as the isolated form. A key is left out where its value is empty or false. The entries are, a later one under one name replacing an earlier one:
//!
//! - each settled cell's glyph: its stance's traits, its plan's drawing ([`crate::surface::resolve_cell`]), and whether it is its rune's isolated cell;
//! - each variation glyph: the same, its drawing from [`crate::surface::variation_plan`];
//! - each raw glyph, the bare cmap glyphs, then the copies, then the cosmetic copies: a cosmetic copy has its source cell's stance's traits alone; any other is named for a rune by its text before the first dot, which must be a modeled rune, and has that rune's isolated cell's traits and drawing, and `isolated` when it is the bare glyph;
//! - each of the namer dot's glyphs, with no fact, unless an entry already holds its name.
//!
//! The document is `{"format": "ams-glyph-facts/1", "glyphs": {name: entry}}`, its keys sorted at every level, indented by one space, with a trailing newline, as `json.dumps(…, indent=1, sort_keys=True)` writes it.
//!
//! The build writes the sidecar once the font is compiled, and first holds it to the font's glyph order (`glyph_facts.check_coverage`: a fact for every glyph of the font whose name up to its first dot is a rune, and none for a glyph the font lacks). That check is the compile's part, which this module does not make.

use std::collections::{BTreeMap, BTreeSet};

use ams_kernel::hash::HashMap;
use ams_kernel::model::Stance;

use crate::mint::Minted;
use crate::pyjson::{Json, indented};
use crate::surface::{isolated_cell, resolve_cell, variation_plan};
use crate::view::{Cell, View};

/// `glyph_facts.GLYPH_FACTS_FORMAT`.
pub const FORMAT: &str = "ams-glyph-facts/1";

#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Entry {
    traits: Vec<String>,
    bitmap: Option<String>,
    isolated: bool,
}

fn entry(view: View<'_>, stance: &Stance, bitmap: Option<&str>, isolated: bool) -> Entry {
    let traits: BTreeSet<&str> = stance.traits.iter().map(|name| view.text(*name)).collect();
    Entry {
        traits: traits.into_iter().map(str::to_owned).collect(),
        bitmap: bitmap.filter(|name| !name.is_empty()).map(str::to_owned),
        isolated,
    }
}

fn stance_of<'s>(view: View<'s>, cell: &Cell) -> Result<&'s Stance, String> {
    view.rune(&cell.rune)
        .and_then(|rune| view.stance(rune, &cell.stance))
        .ok_or_else(|| format!("{}.{} is no stance of the spec", cell.rune, cell.stance))
}

/// The sidecar's text over the minted glyphs, as the module docstring says.
pub fn document(view: View<'_>, minted: &Minted) -> Result<String, String> {
    let mut isolated: HashMap<&str, Cell> = HashMap::default();
    let mut isolated_bitmaps: HashMap<&str, Option<&str>> = HashMap::default();
    for (rune, _) in view.runes() {
        let cell = isolated_cell(view, rune)?;
        isolated_bitmaps.insert(rune, resolve_cell(view, &cell)?.bitmap);
        isolated.insert(rune, cell);
    }
    let mut glyphs: BTreeMap<String, Entry> = BTreeMap::new();
    for (cell, record) in &minted.cells {
        let plan = resolve_cell(view, cell)?;
        let is_isolated = isolated.get(cell.rune.as_str()) == Some(cell);
        glyphs.insert(
            record.name.clone(),
            entry(view, stance_of(view, cell)?, plan.bitmap, is_isolated),
        );
    }
    for (cell, record) in &minted.variation {
        let (plan, _) = variation_plan(view, cell);
        let is_isolated = isolated.get(cell.rune.as_str()) == Some(cell);
        glyphs.insert(
            record.name.clone(),
            entry(view, stance_of(view, cell)?, plan.bitmap, is_isolated),
        );
    }
    let cosmetic: HashMap<&str, &Cell> = minted
        .cosmetic_sources
        .iter()
        .map(|(copy, source)| (copy.as_str(), source))
        .collect();
    for (_, record) in minted
        .bare
        .iter()
        .chain(&minted.copies)
        .chain(&minted.cosmetic)
    {
        if let Some(source) = cosmetic.get(record.name.as_str()) {
            glyphs.insert(
                record.name.clone(),
                entry(view, stance_of(view, source)?, None, false),
            );
            continue;
        }
        let rune = record.name.split('.').next().unwrap_or_default();
        let (Some(cell), Some(bitmap)) = (isolated.get(rune), isolated_bitmaps.get(rune)) else {
            return Err(format!("raw glyph '{}' names no rune", record.name));
        };
        glyphs.insert(
            record.name.clone(),
            entry(view, stance_of(view, cell)?, *bitmap, record.name == rune),
        );
    }
    for (_, record) in &minted.dots {
        glyphs.entry(record.name.clone()).or_default();
    }
    let glyphs = Json::Object(
        glyphs
            .into_iter()
            .map(|(name, entry)| {
                let mut members = Vec::new();
                if let Some(bitmap) = entry.bitmap {
                    members.push(("bitmap".to_owned(), Json::Str(bitmap)));
                }
                if entry.isolated {
                    members.push(("isolated".to_owned(), Json::Bool(true)));
                }
                if !entry.traits.is_empty() {
                    members.push((
                        "traits".to_owned(),
                        Json::strs(entry.traits.iter().map(String::as_str)),
                    ));
                }
                (name, Json::Object(members))
            })
            .collect(),
    );
    let document = Json::Object(vec![
        ("format".to_owned(), Json::str(FORMAT)),
        ("glyphs".to_owned(), glyphs),
    ]);
    let mut text = indented(&document, 1);
    text.push('\n');
    Ok(text)
}
