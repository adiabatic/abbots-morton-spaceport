//! The resolved spec, field for field as `engine/pipeline/model.py` declares the dataclasses `spec_load` rebuilds from the loader's answer: a mapping is an [`OrderedMap`] in the order Python's dict keeps, a membership set a [`BTreeSet`] (the dump writes it sorted), and an integer a Python [`Int`], so a value past `i64` dumps as Python prints it.
//!
//! The fields `model.py` marks `KERNEL_FIELD: False` are here too: `Rune::cosmetic`, `Rune::kern`, `ScriptRegistry::variation_sequences` and `kern_glyphs`, and `ResolvedSpec::kern_glyphs`, `kern_groups` and `narrowed`. The dump leaves them out; `dump::kern_payload_json` and `dump::extras_json` write them.

use std::collections::BTreeSet;

use crate::ordered::OrderedMap;
use crate::pyvalue::{Int, Value};

#[derive(Clone, Debug, PartialEq)]
pub struct Provenance {
    pub file: String,
    pub path: String,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Condition {
    pub family: Vec<String>,
    pub klass: Vec<String>,
    pub stance: Vec<String>,
    pub joined_at: Option<String>,
    pub stroke: Option<String>,
    pub is_token: Option<String>,
    pub except: Vec<Condition>,
    pub then: Option<Box<Condition>>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct When {
    pub left: Option<Condition>,
    pub right: Option<Condition>,
    pub self_entry: Option<String>,
    pub self_exit: Option<String>,
    pub word: Option<String>,
    pub feature: Option<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Stub {
    pub cols: Vec<Int>,
    pub inks_when: String,
}

#[derive(Clone, Debug, PartialEq)]
pub struct SurfaceRow {
    pub height: String,
    pub x: Int,
    pub stroke: Option<String>,
    pub joined: Option<String>,
    pub joined_x: Option<Int>,
    pub unjoined: Option<String>,
    pub stub: Option<Stub>,
    pub scope: Vec<Condition>,
    pub selectable: bool,
    pub ink_y: Option<Int>,
    pub x_off_convention: bool,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Pairing {
    pub entry: String,
    pub exit: String,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Pairings {
    pub never: Vec<Pairing>,
    pub only: Option<Vec<Pairing>>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct CellBinding {
    pub entry: String,
    pub exit: String,
    pub bitmap: String,
    pub entry_x: Option<Int>,
    pub exit_x: Option<Int>,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Unlock {
    pub feature: String,
    pub entry: Option<String>,
    pub exit: Option<String>,
    pub pairing: Option<Pairing>,
    pub when: Option<When>,
    pub why: Option<String>,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Surface {
    pub entries: OrderedMap<SurfaceRow>,
    pub exits: OrderedMap<SurfaceRow>,
    pub pairings: Pairings,
    pub cells: Vec<CellBinding>,
    pub unlocks: Vec<Unlock>,
    pub require: Vec<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Bitmap {
    pub rows: Vec<String>,
    pub y_offset: Int,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Stance {
    pub name: String,
    pub motion: String,
    pub traits: Vec<String>,
    pub bitmap: Bitmap,
    pub bitmaps: OrderedMap<Bitmap>,
    pub surface: Surface,
}

/// A policy record. `cell`, `over` and `pick` keep the raw mapping (`pick` is any mapping the schema allows; the dump refuses a value that is not a string, as `kernel_io` does).
#[derive(Clone, Debug, Default)]
pub struct PolicyRecord {
    pub kind: String,
    pub when: When,
    pub id: Option<String>,
    pub stance: Option<String>,
    pub entry: Option<String>,
    pub exit: Option<String>,
    pub cell: Option<OrderedMap<String>>,
    pub over: Option<OrderedMap<String>>,
    pub mode: Option<String>,
    pub by: Option<Int>,
    pub ok: Option<(Int, Int)>,
    pub bind: Option<String>,
    pub trim: Option<Int>,
    pub against: Option<(String, Option<String>)>,
    pub pick: Option<Vec<(String, Value)>>,
    pub why: Option<String>,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, Default)]
pub struct Policy {
    pub order: Vec<String>,
    pub refuse: Vec<PolicyRecord>,
    pub prefer: Vec<PolicyRecord>,
    pub extend: Vec<PolicyRecord>,
    pub contract: Vec<PolicyRecord>,
    pub resolve: Vec<PolicyRecord>,
    pub groups: OrderedMap<BTreeSet<String>>,
}

impl Policy {
    /// The records of one kind, by the name `getattr(policy, kind)` takes.
    pub fn records(&self, kind: &str) -> &Vec<PolicyRecord> {
        match kind {
            "refuse" => &self.refuse,
            "prefer" => &self.prefer,
            "extend" => &self.extend,
            "contract" => &self.contract,
            _ => &self.resolve,
        }
    }

    pub fn records_mut(&mut self, kind: &str) -> &mut Vec<PolicyRecord> {
        match kind {
            "refuse" => &mut self.refuse,
            "prefer" => &mut self.prefer,
            "extend" => &mut self.extend,
            "contract" => &mut self.contract,
            _ => &mut self.resolve,
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct KernFollower {
    pub family: Vec<String>,
    pub klass: Option<String>,
    pub stance: Option<String>,
    pub exit: Option<String>,
    pub bitmap: Option<String>,
    pub except: Vec<KernFollower>,
    pub glyph: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct KernRecord {
    pub rune: String,
    pub right: KernFollower,
    pub by: Int,
    pub stance: Option<String>,
    pub entry: Option<String>,
    pub bitmap: Option<String>,
    pub why: Option<String>,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, Default)]
pub struct KernBlock {
    pub records: Vec<KernRecord>,
    pub inherits: OrderedMap<String>,
}

#[derive(Clone, Debug)]
pub struct CosmeticRecord {
    pub rune: String,
    pub feature: String,
    pub stance: String,
    pub bitmap: Bitmap,
    pub provenance: Option<Provenance>,
}

#[derive(Clone, Debug, Default)]
pub struct Rune {
    pub name: String,
    pub codepoint: Option<Int>,
    pub sequence: Option<Vec<String>>,
    pub ductus: OrderedMap<String>,
    pub notes: Option<String>,
    pub mono: Option<Bitmap>,
    pub stances: OrderedMap<Stance>,
    pub policy: Policy,
    pub cosmetic: Vec<CosmeticRecord>,
    pub kern: KernBlock,
}

#[derive(Clone, Debug)]
pub struct BoundaryToken {
    pub codepoint: Int,
    pub splits_runs: bool,
}

#[derive(Clone, Debug)]
pub struct FeatureInfo {
    pub kind: String,
    pub description: String,
    pub overlay: Option<String>,
}

#[derive(Clone, Debug)]
pub struct FamilyInfo {
    pub codepoint: Option<Int>,
    pub sequence: Option<Vec<String>>,
}

#[derive(Clone, Debug)]
pub struct VariationSelector {
    pub fonts: Vec<String>,
    pub runes: OrderedMap<String>,
}

#[derive(Clone, Debug, Default)]
pub struct ScriptRegistry {
    pub heights: OrderedMap<Int>,
    pub boundary_tokens: OrderedMap<BoundaryToken>,
    pub features: OrderedMap<FeatureInfo>,
    pub interactions: Vec<Vec<String>>,
    pub predicate_classes: OrderedMap<BTreeSet<String>>,
    pub families: OrderedMap<FamilyInfo>,
    pub variation_sequences: Vec<(Int, VariationSelector)>,
    pub kern_glyphs: Vec<String>,
}

/// A kern glyph's compiled record. `y_offset` keeps the glyph file's raw value, which nothing checks before the kern payload's codec refuses one that is not an integer, as `kernel_io` does.
#[derive(Clone, Debug)]
pub struct GlyphRecord {
    pub name: String,
    pub bitmap: Vec<String>,
    pub y_offset: Value,
    pub advance_width: Int,
    pub provenance: String,
}

#[derive(Clone, Debug)]
pub struct KernGlyph {
    pub name: String,
    pub record: GlyphRecord,
    pub kern: KernBlock,
}

#[derive(Clone, Debug)]
pub struct KernGroup {
    pub name: String,
    pub glyphs: Vec<String>,
    pub kern: KernBlock,
}

#[derive(Clone, Debug, Default)]
pub struct ResolvedSpec {
    pub runes: OrderedMap<Rune>,
    pub registry: ScriptRegistry,
    pub kern_glyphs: OrderedMap<KernGlyph>,
    pub kern_groups: OrderedMap<KernGroup>,
    pub narrowed: bool,
}
