//! `ams-build readback`: read-back, the check that the font a build compiled holds exactly what its emission planned. A build runs the check inside `ams-build after-tables` ([`crate::after_tables`]), and a scratch build (`engine/tools/scratch_build.py`) and the tests that compile a font of their own run this subcommand, through `engine/pipeline/readback_exec.py`. It re-parses the compiled Regular ([`crate::otf`] reads the table directory, the layout tables, GDEF, the cmap and the metrics through read-fonts, and [`crate::cff`] the glyph order and the outlines), compares every planned stage with the emission's plan (`ams-emit-plan/1`, which [`crate::emit`] specifies), checks the lookups the plan does not own and the variation sequences, holds the font's glyphs, ink, Latin features, cmap, GDEF and other tables to the build's intent ([`crate::readback_intent`]), checks Bold against Regular, and answers with the report the build writes to `readback_summary.json`. It also holds the glyph-facts sidecar to the compiled font's glyph order ([`crate::readback_bold`]). [`verify`] is the check itself, over fonts it reads from their files and a plan it reads from a file or takes as the text the emission serialized ([`PlanSource`]); `ams-build after-tables` calls it with that text after it has compiled the fonts in the same process ([`crate::after_tables`]'s read-back module, which keeps the two apart).
//!
//! # What it checks
//!
//! Between the feature text and the written font lie the feature compiler's parse and its choice of lookup and subtable formats (`fea-rs`, [`crate::layout`]), the dispatch of the settlement lookup on the glyph after the input ([`crate::pack_gsub`]), the serialization, and the re-parse. The conformance sweep checks through HarfBuzz that the font shapes what settlement says, but only over the texts it reaches, and cannot see a rule that is present but never fires, a feature registered under the wrong tag, or a lookupFlag that skips a class no text probes. Read-back is a structural comparison with the plan instead and simulates no shaping: every planned lookup's decoded content equals the plan, the settlement lookup's read through its dispatch; every feature and script registration is the one the plan implies; the lookup list's order, which sets application order across features, is the emission's definition order; and every lookupFlag is zero. Ordered rules are compared per input glyph for settlement and per lead glyph for formation, because first-match-wins orders only the rules that share one, and the feature compiler may regroup the others and write a chained-context ruleset in another format, so the guarded formation is format 1 in a small font and format 3 in the shipped one, and the settlement dispatch's lookups arrive as format 2, with a format-3 subtable for each rule the packer keeps whole.
//!
//! The checks run in this order. On GSUB: the offset budget, the script list, the lookup flags, the boundary glyphs, the feature list and the definition order, the ss10 input and the overlay's isolation, the marker and cosmetic lookups, then each `calt` stage in the plan's order: the guarded and plain formation, the ZWNJ lock, settlement with the largest packed group, and the namer dot. On GPOS: the script list, the lookup flags, the cursive registrations, the kern lookup, the anchorless copies and the cosmetic registrations. Then the foreign lookups and the variation sequences ([`crate::readback_gpos`]), then the build's intent: the glyphs and their advances, the cmap, GDEF, the ink, the Latin features and the other tables ([`crate::readback_intent`]), then Bold ([`crate::readback_bold`]).
//!
//! - Every `calt` stage the plan names has a check here, and every stage the plan has rows for is named: a stage this module does not know is a divergence, as is a row of the plan under no stage.
//! - A guarded formation row forms its own ligature and no other: the ligature lookup it invokes, which the feature compiler shares between the guarded ligatures and a shaper does not hold to the glyphs the row matched, holds no longer ligature whose components begin with the row's sequence.
//! - The boundary glyphs are inert on the written bytes: no substituted position of any lookup admits `uni200C` or `space`, `uni200C` advances 0, and neither draws ink. A format-2 class 0 is every glyph its ClassDef does not class, so a rule that reaches a slot through class 0 is caught. The conformance sweep relies on this check and does not test the ZWNJ's advance or outline in each shaped text.
//! - The ss10 overlay is isolated: the ss10 input substitution covers every letter cmap glyph, and no `.ss10` copy has a cmap entry of its own, appears in any formation sequence, marker line, ZWNJ lock class or settlement input, or carries a cursive anchor. So under ss10 nothing forms, settles or attaches, which is why the overlay needs no settlement table and why the conformance sweep covers it with texts of at most two letters.
//! - Each cosmetic set's lookup is registered under its set alone, after every lookup another feature registers, and substitutes exactly the planned unjoined cell glyphs by their same-advance copies, with no cursive anchor on either and each copy covered by the cursive lookups that cover its cell.
//! - The `kern` feature holds no lookup after the `curs` lookups when the plan has no kern rule and the plan's one lookup there otherwise; its adjacent rules and its one-ZWNJ rules each give exactly the plan's (first glyph, second glyph) to value relation; and no glyph it adjusts has an exit anchor and no glyph it reads after one has an entry anchor, so it cannot move a join.
//! - The full font carries features the plan does not own, from glyph_data/ ([`FOREIGN_GSUB_FEATURES`], [`FOREIGN_GPOS_FEATURES`]): GSUB's `ccmp`, and GPOS's `mark` and the Latin lookups of `kern`. Each table's lookups split cleanly into those the planned features reach and those the foreign ones reach, every foreign lookup defined first, as the compile writes them ([`crate::latin_fea::assemble`]); no foreign lookup substitutes a rune-owned glyph (every `qs` glyph, the boundary glyphs and the namer dot pair), and none positions a pair of two, though one may move a rune glyph before a non-rune glyph, as the Latin rule that kerns every glyph before `j` does. A foreign lookup may be of any type a feature compiler writes for a feature file but GSUB's reverse chaining: a contextual lookup is read as the chained-context lookup of no backtrack and no lookahead, and its rules' lookups are foreign lookups too.
//! - The variation sequences: the cmap's format-14 subtable maps exactly those the glyph chain minted and holds no default sequence, which the build never writes, and no settlement class or outcome, no other stage of the plan and no cursive lookup names a glyph one selects.
//! - The build's intent, when the request carries it ([`crate::readback_intent`]). The font holds exactly the glyphs the build makes, each with the advance the build intends, read from `hmtx` through `hhea`'s count of long metrics, which sets the advance of every glyph past it, as a shaper reads them. The cmap maps exactly the code points the build maps, each to the glyph it intends; the reader holds every BMP and every full Unicode subtable to one another and the BMP ones to the full ones' BMP part, so this holds each subtable a shaper may choose. GDEF gives every glyph the glyph class the build intends, so no rune glyph is a mark, which a shaper gives no advance and skips where a lookup ignores marks, and holds no mark attachment class and no mark glyph set, since the build's lookups all carry flag 0 and so declare none. The intent is computed apart from the font and its compile, by [`crate::readback_intent`] from the sources a request carries: every glyph's advance and code point from the glyph chain's minted records and the glyph files by the rules the compile follows, restated, the runes' code points from their rune files, and the glyph classes from the glyph data's marks and mark anchors, never from the feature compiler's inference. Every build's read-back and every scratch build's request has one; a request whose `intent` is null checks none of these, as the tests that compile a font of their own read back. The report's `checked.intent_divergences` counts the divergences these checks found, listed or not, so the build's red line can name the files that state the rules (`after_tables/read_back.rs`'s `INTENT_NOTE`).
//! - What a request's `intent_sources` say past the intent, which a request that carries the `intent` itself does not check. Each glyph's ink is its bitmap's, a pixel to each `#`, at its `y_offset` and where its advance puts it, a composite's its base's and its accents' ([`crate::readback_intent::ink`]). The Latin lookups kern exactly the pairs the glyph files' kern rules name, each by their value, take the dot from exactly the letters before a top mark, and attach each combining mark to exactly the bases that carry an anchor of its side, at the two anchors ([`crate::readback_intent::latin`]); a font whose plan has no kern rule and no cursive lookup has only Latin kern lookups. And each font holds every table the compile always writes, and in `head`, `hhea`, `OS/2`, `post`, `name`, `gasp`, the cmap's encoding records, `hmtx`'s side bearings and the CFF's top DICT and charstring widths, the values the metadata, the glyphs and the lookups give ([`crate::readback_intent::face`]), Bold's as Regular's but for its style and its wider ink.
//! - Bold, when the build writes one, holds Regular's layout tables (GDEF among them) and cmap byte for byte, its `usMaxContext`, glyph order and advances, and draws every outline as Regular's widened by the overstrike, so every check above holds for Bold too, the intent's among them.
//! - Settlement ([`crate::readback_settle`]) is read through the dispatch ([`crate::pack_gsub`]): each input glyph's outer rules and buckets are held to the rules the plan emitted for it, the rules a follower allows derived from the plan alone, never from the packer's buckets; a lookup too small to dispatch is compared as one lookup, and `checked.settle_dispatched` records which form the font holds.
//!
//! A planned stage's lookup is read the same way. A stage written as a contextual lookup (GSUB type 5) is read through the same rows as a chained-context lookup of empty context, so it diverges where the plan's rows have a backtrack or a lookahead and matches the plan where they have none, where it shapes the same; settlement's dispatch is the exception, since the dispatch's reader reads only chained-context lookups, so a dispatch written as type 5 diverges. A stage written as a multiple substitution (GSUB type 2) holds none of the substitutions a stage plans, so it diverges. The namer dot's mid-word row and the lowering row after a ZWNJ that comes with it are checked with the namer-dot stage, and so is its guard row, which keeps a dot before a ZWNJ from lowering whatever comes before the dot.
//!
//! # What it does not check
//!
//! Read-back holds Senior Regular and Senior Bold, and no other font: Senior Mono and Junior are not read back, and what holds them is the compile's own tests and the tests in `test/` that shape the shipped fonts. Of the Seniors it does not hold:
//!
//! - The records the intent is computed from: a glyph the glyph chain mints or a glyph file draws wrongly reaches the intent and the font alike, and is the kern stage's, the defect gates' and the conformance sweep's to catch.
//! - How an outline draws its ink: a glyph's contours may be cut and ordered in any way that fills the pixels it should.
//! - The fields whose value the compile alone states, `OS/2`'s Unicode ranges, and the table directory's and `head`'s checksums. [`crate::otf_tables`] lists them.
//!
//! A divergence is collected, not raised: the report's `divergences` lists the first [`MAX_DIVERGENCES`] messages and a line counting the rest, and `divergence_count` counts them all. The GSUB offset budget is reported the same way: the headroom under the uint16 offsets of the lookup list's lookups and of the lookups' subtables, which the dispatch's nested lookups add to, either under [`SUBTABLE_OFFSET_HEADROOM_FLOOR`] a divergence. An offset that overflows cannot ship, because no serializer can write one, so the floor is an early warning. It has twice caught a font that would have saved without error: the depth-4 rules, which led `qs_settle` to use Extension, and the simulated-prospect table, which led to `pack_gsub`. How the headroom is read depends on how the table was laid ([`readback_settle::gsub_offset_budget`]). write-fonts first lays a table out lookup by lookup, each lookup followed by its subtables and the tables those point to, and keeps that layout whenever no 16-bit offset overflows, at any size; it repacks only a table that overflows so laid, putting every lookup right after the lookup list, then every lookup's direct subtables (an Extension lookup's 8-byte Extension subtables) in one block the lookups share, and the tables those point to after that. A table overflows only past [`readback_settle::FORECAST_GSUB_BYTES`], so read-back takes a table as repacked when it is larger than that, two lookups or more hold subtables, and every lookup lies before every subtable, and reads its offsets as written. Any other table's offsets as written say nothing about its limits, since a table laid lookup by lookup has its farthest lookup most of the table away from the list, past the size as under it, so read-back forecasts what the repacked layout would hold: the lookup list and every lookup but the largest before the farthest lookup, and the whole block of lookups and direct subtables between a lookup and its farthest subtable. It is a forecast: built through the compile in several shapes, each grown until write-fonts repacked it (many small Extension lookups, many small lookups that share subtables, the same with large subtables, one lookup of many Extension subtables, one of many plain ones, and the dispatch of a kit alphabet grown family by family), the subtable forecast for the last table laid lookup by lookup never stood above the written figure of the first repacked one by more than the growth between the two, and stood under it by at most the bytes of the lookups the repacker puts ahead of the one whose subtables come last; the lookup-list forecast stood above it by at most a hundred bytes more than that growth. With write-fonts the subtable limit is that block, which the lookups share, not one lookup's offset array: each Extension subtable costs its lookup a 2-byte offset and the block an 8-byte Extension subtable, so the 16,384-byte floor sits about 1,600 Extension subtables of all the lookups together short of the overflow. The measures leave out what no font of this project reaches, each shown on a table built to reach it: the lookup-list forecast leaves out the Feature and Script tables a repack lays between the list and the lookups, which matter only with many lookups; a repack that extends a lookup writes an Extension subtable for each reference to a subtable, not for each subtable, so lookups that share subtables can overflow where both measures read room, and read-back reports a repeated subtable reference of a lookup that is not an Extension lookup as a divergence, since no compile here writes one; and offsets inside one subtable are not budgeted, but for the dispatch's format-2 groups (below). The offsets as written can read low where the writer leaves lookups unextended in a repacked table: their subtables and the tables under them fill the block, and the writer extends more lookups only when it must, so a table of plain lookups alone past the 16-bit range reads under the floor well before it fails. Senior's settlement lookups are Extension lookups, and its offsets as written are its limit; the measure is to be revisited if plain lookups come to fill a repacked table. The same parse measures the rule bytes of each format-2 subtable of the settlement dispatch's outer and nested lookups, since no repacker splits a chained-context subtable, and reports the largest past [`GROUP_RULE_BYTES_CEILING`], 65,535 less the floor, which keeps the floor's margin and sits well under the largest group that serialized; the packer caps its own groups under it ([`crate::pack_gsub::GROUP_RULE_BYTES_CAP`]). The widest offset inside a packed subtable is not gated: the repacker fills a region of tables shared across Extension subtables up to the uint16 limit and then splits it, so that offset can lie anywhere under 65,535.
//!
//! The messages write Python's text for the shapes read-back reports: a glyph name list's and a tag list's `repr`, an integer list's, a record list's (`[(0, 5)]`), an anchor pair's, a mapping's (`{'a': 'b'}`, `{65024: {57344: 'g'}}`), and integers with thousands separators.
//!
//! # The request
//!
//! `ams-build readback <request>` reads one JSON object, [`REQUEST_FORMAT`], holding exactly these fields, of `intent` and `intent_sources` exactly one, with no object in it, at any depth, holding a key twice:
//!
//! - `font`: the path of the compiled Senior Regular, which the report's `font` names as given.
//! - `bold`: the path of the Bold beside it, or null for none.
//! - `plan`: the path of the emission's plan, `ams-emit-plan/1`, as [`crate::emit`] writes it. It carries the cursive registrations and the kern plan; a kern plan with no rule plans no kern lookup.
//! - `variation_sequences`: the glyph chain's variation sequences, `[[selector, [[code point, glyph], …]], …]` in the order the chain answers them, which the report's message about them keeps.
//! - `coverage`: null, or `{"facts", "runes"}`: the glyph-facts sidecar's text as the glyph chain answers it, and the spec's runes, with which read-back holds the sidecar's `glyphs` (a mapping's keys or a list of names) to the font's glyph order: every glyph whose name up to its first dot is a rune has facts, and no glyph the font lacks does. A sidecar that names a glyph past U+00FF, which no rune file spells and whose `repr` would need Python's Unicode database, is refused.
//! - `intent`: null, or `{"advances", "cmap", "glyph_classes"}`, an intent for the font given as it is, which only the crate's own tests give: `advances` maps every glyph the build makes to its advance in font units, from 0 to 65,535; `cmap` lists `[code point, glyph]` for every code point the build maps, in ascending code point order, each once, none past U+10FFFF; and `glyph_classes` maps each glyph the build gives a GDEF glyph class to that class, from 1 to 4, a glyph it leaves out having none. A glyph name past U+00FF is refused, as the plan's are.
//! - `intent_sources`: in `intent`'s place, what read-back computes the intent from ([`crate::readback_intent`], whose modules give the rules, how the files are read and what is refused), `{"glyphs", "rune_codepoints", "glyph_files", "glyph_names", "root"}`: `glyphs` lists the records the glyph chain minted, each `{"name", "bitmap", "y_offset", "advance_width"}` as a compile request carries them (`compile_exec.glyph_entries`); `rune_codepoints` maps each modeled rune's name to its rune file's code point, or null for a rune of none; `glyph_files` lists the glyph files' paths in the order they merge (`font_sources.font_data_paths`), or is null for a font of runes alone; `glyph_names` is the glyph-name map's path; and `root` is the checkout the glyph files lie under, which a refusal names a glyph file relative to. The intent is computed before the font is read, and is then read and checked as a given `intent` is.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-readback/2", "summary", "coverage"}` ([`ANSWER_FORMAT`]): `summary` is the text of `readback_summary.json` (the report, indented by two spaces, with a trailing newline), and `coverage` is the message `glyph_facts.GlyphFactsError` carries when the sidecar does not cover the font, or null when it does or the request asks for no check. A request that carries `intent_sources` is answered a fourth field after them, `intent`: the intent read-back computed, in the request's `intent` form, its mappings in the records' order. A divergence is part of the report, not an error: the report's `pass` is false and `divergence_count` counts the divergences, and a build raises `readback.ReadbackError` once it has written the summary.
//!
//! # Errors
//!
//! A request or a plan that is not what these docs describe, a file that cannot be read, glyph files or a glyph-name map the intent cannot be computed from ([`crate::readback_intent`]'s modules list them, with their messages), a font the reader refuses ([`crate::otf`] and [`crate::cff`] list what they refuse: what a shaper would read otherwise than the reader does, and what the font compile and its feature compiler do not write for these fonts, but for a few parts a feature compiler could write and the Latin features do not ask for, a reverse chaining lookup and a device or variation-index table among them), a boundary glyph drawn with a curve, whose bounds `BoundsPen` takes from the curve's extrema and which no pixel outline draws, and a settlement rule matching more than 2^128 contexts exit 1 with `ams-build: ` and a one-line message on stderr and nothing on stdout, and the build writes in the report's place a summary that does not pass and names the refusal (`readback_exec.failure_summary`). So do a font and a plan read-back cannot hold to each other as a build's, so the build stops red either way: a feature that registers a lookup past the lookup list where read-back indexes it, and a `qs_namer_dot_word_start` stage with no namer dot in the plan. A stage's lookup that holds a subtable of another kind than the stage's, a settlement lookup's among them, is a divergence.

use std::rc::Rc;

use ams_kernel::hash::{HashMap, HashSet};
use serde_json::{Map, Value};

use crate::cff::Cff;
use crate::otf::{self, Glyphs, Layout, Lookup, Record, Subtable, Sym, Table};
use crate::otf_tables::Tables;
use crate::pyjson::{Json, indented, push_compact, push_string, repr_list, repr_pairs, repr_text};
use crate::readback_bold::{self, Bold};
use crate::readback_gpos;
use crate::readback_intent::{self, Details, Intent, IntentSources, RawIntent, Style};
use crate::readback_settle;

/// The request's `format`.
pub const REQUEST_FORMAT: &str = "ams-readback/2";
/// The answer's `format`.
pub const ANSWER_FORMAT: &str = "ams-readback/2";
/// The plan's `format`, the one [`crate::emit`] writes.
pub const PLAN_FORMAT: &str = "ams-emit-plan/1";
/// The request's fields but the one that carries the intent or its sources.
const REQUEST_FIELDS: [&str; 6] = [
    "format",
    "font",
    "bold",
    "plan",
    "variation_sequences",
    "coverage",
];
/// The request's field that carries the build's intent, and the one that carries what read-back computes it from: a request holds exactly one of the two.
const INTENT_FIELD: &str = "intent";
const INTENT_SOURCES_FIELD: &str = "intent_sources";
const PLAN_FIELDS: [&str; 5] = ["format", "classes", "gsub", "cursive", "kern"];
/// The plan's `gsub` fields, each of which [`decode_plan`] reads but `marker_glyphs`, which says again, by copy, what `marker_lines` says by set.
const GSUB_FIELDS: [&str; 13] = [
    "rule_count",
    "marker_glyphs",
    "locked_glyphs",
    "named_glyphs",
    "ss10_input",
    "formation_guarded_rows",
    "formation_plain",
    "marker_lines",
    "settle_rules",
    "namer_dot_stage",
    "namer_midword",
    "calt_stages",
    "cosmetic_lines",
];
/// How many divergences the report lists before the line that counts the rest.
pub const MAX_DIVERGENCES: usize = 50;
pub const BOUNDARY_GLYPHS: [&str; 2] = ["uni200C", "space"];
pub const NAMER_DOT_GLYPHS: [&str; 2] = ["periodcentered", "periodcentered.lowered"];
pub const ZWNJ_GLYPH: &str = "uni200C";
pub const SUBTABLE_OFFSET_HEADROOM_FLOOR: i64 = 16_384;
pub const GROUP_RULE_BYTES_CEILING: i64 = 65_535 - SUBTABLE_OFFSET_HEADROOM_FLOOR;
const NO_REQUIRED_FEATURE: u16 = 0xFFFF;
/// The features the rune pipeline does not plan, which the full font carries from glyph_data/.
pub const FOREIGN_GSUB_FEATURES: [&str; 1] = ["ccmp"];
pub const FOREIGN_GPOS_FEATURES: [&str; 2] = ["kern", "mark"];
pub const KERN_FEATURE: &str = "kern";
pub const PIXEL: i64 = 50;

/// A mapping with a Python dict's semantics, which the plan's and the request's mappings were written with: a key given twice keeps its first place and its last value.
pub fn keep_last<K: Clone + Eq + std::hash::Hash, V>(
    pairs: impl IntoIterator<Item = (K, V)>,
) -> Vec<(K, V)> {
    let mut place: HashMap<K, usize> = HashMap::default();
    let mut kept: Vec<(K, V)> = Vec::new();
    for (key, value) in pairs {
        if let Some(&at) = place.get(&key) {
            kept[at].1 = value;
        } else {
            place.insert(key.clone(), kept.len());
            kept.push((key, value));
        }
    }
    kept
}

/// A glyph set: an index into [`Sets`], equal for equal sets.
pub type SetId = u32;

/// The glyph sets read-back compares, interned, each a sorted run of distinct glyphs, so two sets are equal exactly when their ids are.
#[derive(Default)]
pub struct Sets {
    members: Vec<Rc<[Sym]>>,
    index: HashMap<Rc<[Sym]>, SetId>,
}

impl Sets {
    pub fn intern(&mut self, mut glyphs: Vec<Sym>) -> SetId {
        glyphs.sort_unstable();
        glyphs.dedup();
        if let Some(&id) = self.index.get(glyphs.as_slice()) {
            return id;
        }
        let id = SetId::try_from(self.members.len()).expect("fewer than 2^32 glyph sets");
        let members: Rc<[Sym]> = glyphs.into();
        self.index.insert(Rc::clone(&members), id);
        self.members.push(members);
        id
    }

    pub fn get(&self, id: SetId) -> &[Sym] {
        &self.members[id as usize]
    }

    pub fn len(&self, id: SetId) -> usize {
        self.get(id).len()
    }

    pub fn contains(&self, id: SetId, glyph: Sym) -> bool {
        self.get(id).binary_search(&glyph).is_ok()
    }

    /// Whether every glyph of `part` is in `whole`.
    pub fn subset(&self, part: SetId, whole: SetId) -> bool {
        if part == whole {
            return true;
        }
        let whole = self.get(whole);
        self.get(part)
            .iter()
            .all(|glyph| whole.binary_search(glyph).is_ok())
    }

    pub fn disjoint(&self, one: SetId, other: SetId) -> bool {
        intersect(self.get(one), self.get(other)).is_empty()
    }
}

/// The glyphs of two sorted runs both hold, sorted.
pub fn intersect(one: &[Sym], other: &[Sym]) -> Vec<Sym> {
    let (small, large) = if one.len() <= other.len() {
        (one, other)
    } else {
        (other, one)
    };
    small
        .iter()
        .copied()
        .filter(|glyph| large.binary_search(glyph).is_ok())
        .collect()
}

/// The glyphs of a sorted run that another lacks, sorted.
pub fn difference(one: &[Sym], other: &[Sym]) -> Vec<Sym> {
    one.iter()
        .copied()
        .filter(|glyph| other.binary_search(glyph).is_err())
        .collect()
}

/// What every check reads and writes: the glyph names and their message order, the glyph sets, the font's glyph order as a set, and the divergences found so far.
pub struct Ctx {
    pub glyphs: Glyphs,
    ranks: Vec<u32>,
    pub sets: Sets,
    /// Every glyph of the font's glyph order.
    pub all: SetId,
    /// `uni200C`, interned whether or not the font holds it.
    pub zwnj: Sym,
    pub divergences: Vec<String>,
}

impl Ctx {
    /// A context over `glyphs`, with `uni200C` interned before the glyphs' message order is fixed.
    pub fn new(mut glyphs: Glyphs, sets: Sets, all: SetId) -> Self {
        let zwnj = glyphs.intern(ZWNJ_GLYPH);
        let ranks = glyphs.ranks();
        Self {
            glyphs,
            ranks,
            sets,
            all,
            zwnj,
            divergences: Vec::new(),
        }
    }

    pub fn diverge(&mut self, message: String) {
        self.divergences.push(message);
    }

    pub fn name(&self, glyph: Sym) -> &str {
        self.glyphs.name(glyph)
    }

    /// The glyph a name names, if read-back met it.
    pub fn find(&self, name: &str) -> Option<Sym> {
        self.glyphs.find(name)
    }

    /// Glyphs in the order Python's `sorted` gives their names.
    pub fn sorted(&self, glyphs: impl IntoIterator<Item = Sym>) -> Vec<Sym> {
        let mut found: Vec<Sym> = glyphs.into_iter().collect();
        found.sort_unstable_by_key(|glyph| self.ranks[*glyph as usize]);
        found.dedup();
        found
    }

    /// The `repr` of the names of `glyphs`, a list in the order given.
    pub fn names(&self, glyphs: &[Sym]) -> String {
        let names: Vec<&str> = glyphs.iter().map(|glyph| self.name(*glyph)).collect();
        repr_list(&names)
    }

    /// `repr(sorted(glyphs)[:limit])`.
    pub fn sorted_names(&self, glyphs: impl IntoIterator<Item = Sym>, limit: usize) -> String {
        let sorted = self.sorted(glyphs);
        self.names(&sorted[..sorted.len().min(limit)])
    }

    /// Each slot's names sorted and joined by spaces in braces, the slots in brackets.
    pub fn slots_text(&self, slots: &[SetId]) -> String {
        let parts: Vec<String> = slots
            .iter()
            .map(|slot| {
                let names: Vec<&str> = self
                    .sorted(self.sets.get(*slot).iter().copied())
                    .into_iter()
                    .map(|glyph| self.name(glyph))
                    .collect();
                format!("{{{}}}", names.join(" "))
            })
            .collect();
        format!("[{}]", parts.join(", "))
    }

    pub fn singleton(&mut self, glyph: Sym) -> SetId {
        self.sets.intern(vec![glyph])
    }
}

/// An integer with thousands separators, as Python's `{:,}` writes it.
pub fn thousands(value: impl std::fmt::Display) -> String {
    let digits = value.to_string();
    let (sign, digits) = digits
        .strip_prefix('-')
        .map_or(("", digits.as_str()), |rest| ("-", rest));
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at) % 3 == 0 {
            out.push(',');
        }
        out.push(digit);
    }
    format!("{sign}{out}")
}

/// `repr` of a list of integers.
pub fn int_list<T: std::fmt::Display>(values: &[T]) -> String {
    let items: Vec<String> = values.iter().map(ToString::to_string).collect();
    format!("[{}]", items.join(", "))
}

/// `repr(list(row.records))`.
pub fn records_repr(records: &[Record]) -> String {
    let pairs: Vec<(i64, i64)> = records
        .iter()
        .map(|(sequence, lookup)| (i64::from(*sequence), i64::from(*lookup)))
        .collect();
    repr_pairs(&pairs)
}

/// A chained-context rule decompiled to slot glyph sets: the backtrack nearest first, the input slots, the lookahead, and the records.
#[derive(Clone, Debug)]
pub struct ChainRow {
    pub backtrack: Vec<SetId>,
    pub input: Vec<SetId>,
    pub lookahead: Vec<SetId>,
    pub records: Vec<Record>,
}

/// A planned settlement rule.
#[derive(Debug)]
pub struct SettleRule {
    pub input: Sym,
    pub backtrack: Option<SetId>,
    pub lookahead: Vec<SetId>,
    pub outcome: Sym,
}

/// A guarded formation row: its sequence, its lookahead slots and its ligature, or none for a guard.
#[derive(Debug)]
pub struct GuardedRow {
    pub sequence: Vec<Sym>,
    pub lookahead: Vec<SetId>,
    pub ligature: Option<Sym>,
}

/// An anchor in font units.
pub type Point = (i64, i64);
/// A glyph's cursive registration at one height: its entry and exit anchors.
pub type Registration = (Option<Point>, Option<Point>);

/// A rule pair of the kern plan.
#[derive(Debug)]
pub struct KernRule {
    pub lead: Vec<Sym>,
    pub follow: Vec<Sym>,
    pub value: i64,
}

/// The emission's plan, decoded from `ams-emit-plan/1` into what read-back reads of it.
#[derive(Debug, Default)]
pub struct Plan {
    pub rule_count: i64,
    pub locked_glyphs: Vec<(Sym, Sym)>,
    pub named_glyphs: HashSet<Sym>,
    pub ss10_input: Vec<(Sym, Sym)>,
    pub formation_guarded_rows: Vec<GuardedRow>,
    pub formation_plain: Vec<(Vec<Sym>, Sym)>,
    /// Each marker set's substitutions, the sets in name order.
    pub marker_lines: FeatureMaps,
    pub settle_rules: Vec<SettleRule>,
    pub namer_dot_stage: Option<(Sym, Sym, SetId)>,
    pub namer_midword: Option<SetId>,
    pub calt_stages: Vec<String>,
    /// Each cosmetic set's substitutions, the sets in name order.
    pub cosmetic_lines: FeatureMaps,
    /// Each height's registrations, `{y: {glyph: (entry, exit)}}`.
    pub cursive: Vec<(i64, Vec<(Sym, Registration)>)>,
    pub kern: Vec<KernRule>,
}

impl Plan {
    /// Whether the plan has a namer dot's mid-word glyphs (`plan.namer_midword` is not empty).
    pub fn has_midword(&self, ctx: &Ctx) -> bool {
        self.namer_midword.is_some_and(|set| ctx.sets.len(set) > 0)
    }

    /// `KernPlan.relation()`: each (first glyph, second glyph) with the value its first rule gives it.
    pub fn kern_relation(&self) -> HashMap<(Sym, Sym), i64> {
        let mut pairs: HashMap<(Sym, Sym), i64> = HashMap::default();
        for rule in &self.kern {
            for lead in &rule.lead {
                for follow in &rule.follow {
                    pairs.entry((*lead, *follow)).or_insert(rule.value);
                }
            }
        }
        pairs
    }

    /// `KernPlan.values`: the distinct values, ascending.
    pub fn kern_values(&self) -> Vec<i64> {
        let mut values: Vec<i64> = self.kern.iter().map(|rule| rule.value).collect();
        values.sort_unstable();
        values.dedup();
        values
    }
}

fn shape(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "a list",
        Value::Object(_) => "an object",
    }
}

pub fn fields<'v>(
    value: &'v Value,
    what: &str,
    wanted: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    let mut held: Vec<&str> = map.keys().map(String::as_str).collect();
    held.sort_unstable();
    let mut sorted = wanted.to_vec();
    sorted.sort_unstable();
    if held != sorted {
        return Err(format!(
            "{what} holds the fields {held:?}, where it holds exactly {sorted:?}"
        ));
    }
    Ok(map)
}

pub fn list<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    match value {
        Value::Array(items) => Ok(items),
        other => Err(format!("{what} is {}, not a list", shape(other))),
    }
}

pub fn mapping<'v>(value: &'v Value, what: &str) -> Result<&'v Map<String, Value>, String> {
    match value {
        Value::Object(map) => Ok(map),
        other => Err(format!("{what} is {}, not an object", shape(other))),
    }
}

pub fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

pub fn integer(value: &Value, what: &str) -> Result<i64, String> {
    value
        .as_i64()
        .ok_or_else(|| format!("{what} is {}, not an integer within 64 bits", shape(value)))
}

/// A glyph name of the plan or the request, interned; refused past U+00FF, which no rune file spells and whose `repr` would need Python's Unicode database.
pub fn glyph(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Sym, String> {
    let name = text(value, what)?;
    if name.chars().any(|character| character > '\u{ff}') {
        return Err(format!(
            "{what} {name:?} holds a character past U+00FF, which no rune file spells"
        ));
    }
    Ok(glyphs.intern(name))
}

fn glyph_list(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Vec<Sym>, String> {
    list(value, what)?
        .iter()
        .enumerate()
        .map(|(at, item)| glyph(item, &format!("{what}[{at}]"), glyphs))
        .collect()
}

fn glyph_set(
    value: &Value,
    what: &str,
    glyphs: &mut Glyphs,
    sets: &mut Sets,
) -> Result<SetId, String> {
    Ok(sets.intern(glyph_list(value, what, glyphs)?))
}

fn glyph_map(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Vec<(Sym, Sym)>, String> {
    mapping(value, what)?
        .iter()
        .map(|(key, item)| {
            let from = glyph(&Value::String(key.clone()), what, glyphs)?;
            Ok((from, glyph(item, &format!("{what}[{key:?}]"), glyphs)?))
        })
        .collect()
}

/// Each stylistic set's substitutions, the sets in name order.
type FeatureMaps = Vec<(String, Vec<(Sym, Sym)>)>;

fn feature_maps(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<FeatureMaps, String> {
    let mut found: FeatureMaps = mapping(value, what)?
        .iter()
        .map(|(feature, pairs)| {
            Ok((
                feature.clone(),
                glyph_map(pairs, &format!("{what}[{feature:?}]"), glyphs)?,
            ))
        })
        .collect::<Result<_, String>>()?;
    found.sort_by(|one, other| one.0.cmp(&other.0));
    Ok(found)
}

fn anchor(value: &Value, what: &str) -> Result<Option<Point>, String> {
    if value.is_null() {
        return Ok(None);
    }
    match list(value, what)? {
        [x, y] => Ok(Some((integer(x, what)?, integer(y, what)?))),
        _ => Err(format!("{what} is not an anchor [x, y]")),
    }
}

/// Reads the plan text [`crate::emit`] specifies, refusing one of another shape.
pub fn decode_plan(text_in: &str, glyphs: &mut Glyphs, sets: &mut Sets) -> Result<Plan, String> {
    let document: Value =
        serde_json::from_str(text_in).map_err(|error| format!("not an emission plan: {error}"))?;
    let top = fields(&document, "the plan", &PLAN_FIELDS)?;
    if top["format"].as_str() != Some(PLAN_FORMAT) {
        return Err(format!("a plan of format {}", top["format"]));
    }
    let classes: Vec<SetId> = list(&top["classes"], "the plan's classes")?
        .iter()
        .enumerate()
        .map(|(at, members)| glyph_set(members, &format!("classes[{at}]"), glyphs, sets))
        .collect::<Result<_, _>>()?;
    let class = |value: &Value, what: &str| -> Result<SetId, String> {
        let at = integer(value, what)?;
        usize::try_from(at)
            .ok()
            .and_then(|at| classes.get(at).copied())
            .ok_or_else(|| format!("{what} names class {at}, which the plan does not list"))
    };
    let gsub = fields(&top["gsub"], "the plan's gsub", &GSUB_FIELDS)?;
    let mut plan = Plan {
        rule_count: integer(&gsub["rule_count"], "rule_count")?,
        locked_glyphs: glyph_map(&gsub["locked_glyphs"], "locked_glyphs", glyphs)?,
        named_glyphs: glyph_list(&gsub["named_glyphs"], "named_glyphs", glyphs)?
            .into_iter()
            .collect(),
        ss10_input: glyph_map(&gsub["ss10_input"], "ss10_input", glyphs)?,
        marker_lines: feature_maps(&gsub["marker_lines"], "marker_lines", glyphs)?,
        cosmetic_lines: feature_maps(&gsub["cosmetic_lines"], "cosmetic_lines", glyphs)?,
        ..Plan::default()
    };
    for (at, row) in list(&gsub["formation_guarded_rows"], "formation_guarded_rows")?
        .iter()
        .enumerate()
    {
        let what = format!("formation_guarded_rows[{at}]");
        let [sequence, lookahead, ligature] = list(row, &what)? else {
            return Err(format!("{what} is not [sequence, lookahead, ligature]"));
        };
        let sequence = glyph_list(sequence, &what, glyphs)?;
        if sequence.is_empty() {
            return Err(format!("{what} forms an empty sequence"));
        }
        let lookahead = list(lookahead, &what)?
            .iter()
            .map(|slot| glyph_set(slot, &what, glyphs, sets))
            .collect::<Result<_, _>>()?;
        let ligature = if ligature.is_null() {
            None
        } else {
            Some(glyph(ligature, &what, glyphs)?)
        };
        plan.formation_guarded_rows.push(GuardedRow {
            sequence,
            lookahead,
            ligature,
        });
    }
    for (at, row) in list(&gsub["formation_plain"], "formation_plain")?
        .iter()
        .enumerate()
    {
        let what = format!("formation_plain[{at}]");
        let [components, ligature] = list(row, &what)? else {
            return Err(format!("{what} is not [components, ligature]"));
        };
        plan.formation_plain.push((
            glyph_list(components, &what, glyphs)?,
            glyph(ligature, &what, glyphs)?,
        ));
    }
    for (at, row) in list(&gsub["settle_rules"], "settle_rules")?
        .iter()
        .enumerate()
    {
        let what = format!("settle_rules[{at}]");
        let [input, backtrack, lookahead, outcome, sources] = list(row, &what)? else {
            return Err(format!(
                "{what} is not [input, backtrack, lookahead, outcome, sources]"
            ));
        };
        list(sources, &what)?;
        plan.settle_rules.push(SettleRule {
            input: glyph(input, &what, glyphs)?,
            backtrack: if backtrack.is_null() {
                None
            } else {
                Some(class(backtrack, &what)?)
            },
            lookahead: list(lookahead, &what)?
                .iter()
                .map(|slot| class(slot, &what))
                .collect::<Result<_, _>>()?,
            outcome: glyph(outcome, &what, glyphs)?,
        });
    }
    let stage = &gsub["namer_dot_stage"];
    if !stage.is_null() {
        let [dot, lowered, followers] = list(stage, "namer_dot_stage")? else {
            return Err("namer_dot_stage is not [dot, lowered, followers]".to_owned());
        };
        plan.namer_dot_stage = Some((
            glyph(dot, "namer_dot_stage", glyphs)?,
            glyph(lowered, "namer_dot_stage", glyphs)?,
            glyph_set(followers, "namer_dot_stage", glyphs, sets)?,
        ));
    }
    plan.namer_midword = Some(glyph_set(
        &gsub["namer_midword"],
        "namer_midword",
        glyphs,
        sets,
    )?);
    plan.calt_stages = list(&gsub["calt_stages"], "calt_stages")?
        .iter()
        .map(|item| text(item, "calt_stages").map(str::to_owned))
        .collect::<Result<_, _>>()?;
    for (at, height) in list(&top["cursive"], "the plan's cursive")?
        .iter()
        .enumerate()
    {
        let what = format!("cursive[{at}]");
        let [y, registrations] = list(height, &what)? else {
            return Err(format!("{what} is not [y, registrations]"));
        };
        let y = integer(y, &what)?;
        let mut found: Vec<(Sym, Registration)> = Vec::new();
        for registration in list(registrations, &what)? {
            let [name, entry, exit] = list(registration, &what)? else {
                return Err(format!(
                    "{what} holds a registration other than [glyph, entry, exit]"
                ));
            };
            let name = glyph(name, &what, glyphs)?;
            found.push((name, (anchor(entry, &what)?, anchor(exit, &what)?)));
        }
        plan.cursive.push((y, keep_last(found)));
    }
    plan.cursive = keep_last(std::mem::take(&mut plan.cursive));
    for (at, rule) in list(&top["kern"], "the plan's kern")?.iter().enumerate() {
        let what = format!("kern[{at}]");
        let [lead_class, lead, follow_class, follow, value] = list(rule, &what)? else {
            return Err(format!(
                "{what} is not [lead class, lead, follow class, follow, value]"
            ));
        };
        text(lead_class, &what)?;
        text(follow_class, &what)?;
        plan.kern.push(KernRule {
            lead: glyph_list(lead, &what, glyphs)?,
            follow: glyph_list(follow, &what, glyphs)?,
            value: integer(value, &what)?,
        });
    }
    Ok(plan)
}

/// A parsed request.
#[derive(Debug)]
pub struct Request {
    pub font: String,
    pub bold: Option<String>,
    pub plan: String,
    pub variation_sequences: Vec<(i64, Vec<(i64, String)>)>,
    pub coverage: Option<(Vec<String>, Vec<String>)>,
    pub intent: Option<RawIntent>,
    pub intent_sources: Option<IntentSources>,
}

/// Any JSON value, each object in it holding every key once: `serde_json::Value` keeps the last of a key written twice, so a later one would replace a field before the request's checks read it.
struct Distinct;

impl<'de> serde::Deserialize<'de> for Distinct {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_any(Distinct)
    }
}

impl<'de> serde::de::Visitor<'de> for Distinct {
    type Value = Distinct;

    fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("a JSON value")
    }

    fn visit_bool<E: serde::de::Error>(self, _: bool) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_i64<E: serde::de::Error>(self, _: i64) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_u64<E: serde::de::Error>(self, _: u64) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_f64<E: serde::de::Error>(self, _: f64) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_str<E: serde::de::Error>(self, _: &str) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_unit<E: serde::de::Error>(self) -> Result<Distinct, E> {
        Ok(Distinct)
    }

    fn visit_seq<A: serde::de::SeqAccess<'de>>(self, mut seq: A) -> Result<Distinct, A::Error> {
        while seq.next_element::<Distinct>()?.is_some() {}
        Ok(Distinct)
    }

    fn visit_map<A: serde::de::MapAccess<'de>>(self, mut map: A) -> Result<Distinct, A::Error> {
        let mut keys: HashSet<String> = HashSet::default();
        while let Some(key) = map.next_key::<String>()? {
            if !keys.insert(key.clone()) {
                return Err(serde::de::Error::custom(format!(
                    "an object holds {key:?} twice"
                )));
            }
            map.next_value::<Distinct>()?;
        }
        Ok(Distinct)
    }
}

/// Reads the request, as the module docs say, refusing first a request that does not parse or whose objects hold a key twice, at any depth.
pub fn parse_request(input: &str) -> Result<Request, String> {
    let mut reader = serde_json::Deserializer::from_str(input);
    serde::Deserializer::deserialize_any(&mut reader, Distinct)
        .and_then(|_| reader.end())
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let value: Value = serde_json::from_str(input)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let holds = |field: &str| value.get(field).is_some();
    let carried = match (holds(INTENT_FIELD), holds(INTENT_SOURCES_FIELD)) {
        (true, true) => {
            return Err(format!(
                "the request holds both `{INTENT_FIELD}` and `{INTENT_SOURCES_FIELD}`, where it holds one of them"
            ));
        }
        (false, false) if value.is_object() => {
            return Err(format!(
                "the request holds neither `{INTENT_FIELD}` nor `{INTENT_SOURCES_FIELD}`, where it holds one of them"
            ));
        }
        (_, true) => INTENT_SOURCES_FIELD,
        _ => INTENT_FIELD,
    };
    let mut wanted = REQUEST_FIELDS.to_vec();
    wanted.push(carried);
    let top = fields(&value, "the request", &wanted)?;
    if top["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top["format"]
        ));
    }
    let bold = &top["bold"];
    let mut variation_sequences = Vec::new();
    for (at, selector) in list(&top["variation_sequences"], "variation_sequences")?
        .iter()
        .enumerate()
    {
        let what = format!("variation_sequences[{at}]");
        let [code, sequences] = list(selector, &what)? else {
            return Err(format!("{what} is not [selector, sequences]"));
        };
        let mut found = Vec::new();
        for sequence in list(sequences, &what)? {
            let [base, name] = list(sequence, &what)? else {
                return Err(format!(
                    "{what} holds a sequence other than [code point, glyph]"
                ));
            };
            found.push((integer(base, &what)?, text(name, &what)?.to_owned()));
        }
        variation_sequences.push((integer(code, &what)?, found));
    }
    let coverage = &top["coverage"];
    let coverage = if coverage.is_null() {
        None
    } else {
        let held = fields(coverage, "coverage", &["facts", "runes"])?;
        let named = sidecar_glyphs(text(&held["facts"], "coverage.facts")?)?;
        let runes = list(&held["runes"], "coverage.runes")?
            .iter()
            .map(|rune| text(rune, "coverage.runes").map(str::to_owned))
            .collect::<Result<_, _>>()?;
        Some((named, runes))
    };
    Ok(Request {
        font: text(&top["font"], "font")?.to_owned(),
        bold: if bold.is_null() {
            None
        } else {
            Some(text(bold, "bold")?.to_owned())
        },
        plan: text(&top["plan"], "plan")?.to_owned(),
        variation_sequences,
        coverage,
        intent: match top.get(INTENT_FIELD) {
            None | Some(Value::Null) => None,
            Some(intent) => Some(RawIntent::parse(intent)?),
        },
        intent_sources: top
            .get(INTENT_SOURCES_FIELD)
            .map(IntentSources::parse)
            .transpose()?,
    })
}

/// The glyphs a glyph-facts sidecar's text names, as the coverage check reads them: its `glyphs`, a mapping's keys or a list of names. A text that is not JSON, glyphs of another shape and a name past U+00FF are refused.
pub fn sidecar_glyphs(facts: &str) -> Result<Vec<String>, String> {
    let facts: Value = serde_json::from_str(facts)
        .map_err(|error| format!("the glyph-facts sidecar is not JSON: {error}"))?;
    let named: Vec<String> = match facts.get("glyphs") {
        Some(Value::Object(map)) => map.keys().cloned().collect(),
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| text(item, "a glyph-facts sidecar's glyph").map(str::to_owned))
            .collect::<Result<_, _>>()?,
        _ => {
            return Err(
                "the glyph-facts sidecar's glyphs are neither a mapping nor a list of names"
                    .to_owned(),
            );
        }
    };
    if let Some(name) = named
        .iter()
        .find(|name| name.chars().any(|character| character > '\u{ff}'))
    {
        return Err(format!(
            "the glyph-facts sidecar names {name:?}, which holds a character past U+00FF, which no rune file spells and whose repr read-back does not write"
        ));
    }
    Ok(named)
}

/// A compiled font as read-back reads it.
pub struct Font<'a> {
    pub gsub: Option<Layout>,
    pub gsub_bytes: Option<&'a [u8]>,
    pub gpos: Option<Layout>,
    pub cmap: otf::CmapRead,
    pub advances: Vec<u16>,
    pub gdef: Option<otf::Gdef>,
    pub cff: Cff<'a>,
}

/// Holds the fonts to the details of the build's intent ([`readback_intent::check_details`]).
fn check_details(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    intended: &Intended<'_>,
    details: &Details,
    bold: Option<&Bold<'_>>,
    sequences: bool,
) -> Result<Vec<(String, Json)>, String> {
    let read = |data: &[u8]| Tables::read(&otf::Sfnt::parse(data)?, ctx.glyphs.order_len());
    let tables = read(intended.regular)?;
    let bold_tables = intended.bold.map(read).transpose()?;
    let regular = Style {
        name: "Regular",
        tables: &tables,
        advances: &font.advances,
        cff: &font.cff,
    };
    let bold = bold.zip(bold_tables.as_ref()).map(|(bold, tables)| Style {
        name: "Bold",
        tables,
        advances: bold.advances(),
        cff: bold.cff(),
    });
    readback_intent::check_details(ctx, font, plan, &regular, bold.as_ref(), details, sequences)
}

/// Reads the font at `data` into `glyphs`, whose order it sets.
fn read_font<'a>(data: &'a [u8], glyphs: &mut Glyphs) -> Result<Font<'a>, String> {
    let sfnt = otf::Sfnt::parse(data)?;
    let cff = Cff::parse(sfnt.required(b"CFF ")?)?;
    *glyphs = Glyphs::new(cff.glyph_order().to_vec())?;
    let advances = otf::advances(sfnt.font())?;
    if advances.len() != glyphs.order_len() {
        return Err(format!(
            "its maxp counts {} glyphs where its CFF table holds {}",
            advances.len(),
            glyphs.order_len()
        ));
    }
    let gsub_bytes = sfnt.table(b"GSUB");
    let gsub = gsub_bytes
        .map(|bytes| otf::layout(Table::Gsub, bytes, glyphs))
        .transpose()?;
    let gpos = sfnt
        .table(b"GPOS")
        .map(|bytes| otf::layout(Table::Gpos, bytes, glyphs))
        .transpose()?;
    let cmap = otf::cmap(sfnt.font(), glyphs)?;
    otf::max_context(sfnt.font())?;
    let gdef = sfnt
        .table(b"GDEF")
        .map(|bytes| otf::gdef(bytes, glyphs))
        .transpose()?;
    Ok(Font {
        gsub,
        gsub_bytes,
        gpos,
        cmap,
        advances,
        gdef,
        cff,
    })
}

fn read_file(path: &str) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|error| format!("{path}: {error}"))
}

/// Where a read-back takes the plan from: the file at a path, read once the font is, or the text a caller holds, the serialized plan as the emission wrote it, with the name an error of the plan carries.
#[derive(Clone, Copy)]
pub enum PlanSource<'a> {
    File(&'a str),
    Text { text: &'a str, name: &'a str },
}

/// What one read-back reads: the compiled Regular's path, which the report names as given, and Bold's, if any, both read from their files; the plan; the variation sequences in the chain's order; for the coverage check, the glyphs the sidecar names ([`sidecar_glyphs`]) and the spec's runes; the intent, if any; and the details its sources give, if it was computed from them.
pub struct Subject<'a> {
    pub font: &'a str,
    pub bold: Option<&'a str>,
    pub plan: PlanSource<'a>,
    pub variation_sequences: &'a [(i64, Vec<(i64, String)>)],
    pub coverage: Option<(&'a [String], &'a [String])>,
    pub intent: Option<&'a RawIntent>,
    pub details: Option<&'a Details>,
}

/// What the build intends the fonts to hold, with the bytes of the fonts the details are held against.
struct Intended<'s> {
    intent: Option<&'s Intent>,
    details: Option<&'s Details>,
    regular: &'s [u8],
    bold: Option<&'s [u8]>,
}

/// What one read-back answers: the report, and the coverage check's message, `None` when the sidecar covers the font or no check was asked for.
pub struct Verdict {
    pub report: Json,
    pub coverage: Option<String>,
}

/// Runs read-back over the request at `request_path` and returns the answer line.
pub fn run(request_path: &str) -> Result<String, String> {
    let request = parse_request(
        &std::fs::read_to_string(request_path)
            .map_err(|error| format!("{request_path}: {error}"))?,
    )?;
    let computed = request
        .intent_sources
        .as_ref()
        .map(IntentSources::computed)
        .transpose()?;
    let own = computed
        .as_ref()
        .map(readback_intent::Computed::intent)
        .transpose()?;
    let verdict = verify(&Subject {
        font: &request.font,
        bold: request.bold.as_deref(),
        plan: PlanSource::File(&request.plan),
        variation_sequences: &request.variation_sequences,
        coverage: request
            .coverage
            .as_ref()
            .map(|(named, runes)| (named.as_slice(), runes.as_slice())),
        intent: request.intent.as_ref().or(own.as_ref()),
        details: computed.as_ref().map(|computed| &computed.details),
    })?;
    let mut out = String::new();
    out.push_str("{\"format\":");
    push_string(&mut out, ANSWER_FORMAT);
    out.push_str(",\"summary\":");
    push_string(&mut out, &format!("{}\n", indented(&verdict.report, 2)));
    out.push_str(",\"coverage\":");
    push_compact(&mut out, &verdict.coverage.map_or(Json::Null, Json::Str));
    if let Some(computed) = &own {
        out.push_str(",\"intent\":");
        push_compact(&mut out, &computed.document());
    }
    out.push_str("}\n");
    Ok(out)
}

/// Reads `subject`'s fonts from their files and holds Regular to the plan, the intent and Bold, and the sidecar to its glyph order, as the module docs say. An error is a refusal of the font, the plan or the intent, as the module docs' **Errors** list them.
pub fn verify(subject: &Subject<'_>) -> Result<Verdict, String> {
    let data = read_file(subject.font)?;
    let mut glyphs = Glyphs::default();
    let font =
        read_font(&data, &mut glyphs).map_err(|error| format!("{}: {error}", subject.font))?;
    let mut sets = Sets::default();
    let read;
    let (plan_text, plan_name) = match subject.plan {
        PlanSource::File(path) => {
            read = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
            (read.as_str(), path)
        }
        PlanSource::Text { text, name } => (text, name),
    };
    let plan = decode_plan(plan_text, &mut glyphs, &mut sets)
        .map_err(|error| format!("{plan_name}: {error}"))?;
    let mut variation: Vec<(i64, Vec<(i64, Sym)>)> = Vec::new();
    for (selector, sequences) in subject.variation_sequences {
        let mut found = Vec::new();
        for (base, name) in sequences {
            found.push((
                *base,
                glyph(
                    &Value::String(name.clone()),
                    "a variation glyph",
                    &mut glyphs,
                )?,
            ));
        }
        variation.push((*selector, found));
    }
    let intent = subject
        .intent
        .map(|raw| raw.intern(&mut glyphs))
        .transpose()?;
    let bold_data = subject.bold.map(read_file).transpose()?;
    let bold = match (&subject.bold, &bold_data) {
        (Some(path), Some(data)) => {
            Some(Bold::read(data).map_err(|error| format!("{path}: {error}"))?)
        }
        _ => None,
    };
    let all = sets
        .intern((0..Sym::try_from(glyphs.order_len()).expect("fewer than 2^32 glyphs")).collect());
    let mut ctx = Ctx::new(glyphs, sets, all);
    let regular = bold
        .as_ref()
        .map(|_| Bold::read(&data))
        .transpose()
        .map_err(|error| format!("{}: {error}", subject.font))?;
    let intended = Intended {
        intent: intent.as_ref(),
        details: subject.details,
        regular: &data,
        bold: bold_data.as_deref(),
    };
    let report = verify_font(
        &mut ctx,
        subject.font,
        &font,
        &plan,
        &variation,
        &intended,
        regular.as_ref().zip(bold.as_ref()),
    )
    .map_err(|error| format!("{}: {error}", subject.font))?;
    let coverage = subject.coverage.and_then(|(named, runes)| {
        readback_bold::check_coverage(font.cff.glyph_order(), named, runes)
    });
    Ok(Verdict { report, coverage })
}

/// Every check, in the order the module docs give, and the report.
fn verify_font(
    ctx: &mut Ctx,
    named: &str,
    font: &Font<'_>,
    plan: &Plan,
    variation: &[(i64, Vec<(i64, Sym)>)],
    intended: &Intended<'_>,
    bolds: Option<(&Bold, &Bold)>,
) -> Result<Json, String> {
    let mut checked: Vec<(String, Json)> = Vec::new();
    match (&font.gsub, font.gsub_bytes) {
        (Some(gsub), Some(bytes)) => verify_gsub(ctx, font, gsub, bytes, plan, &mut checked)?,
        _ => ctx.diverge("feature list: the font carries no GSUB table".to_owned()),
    }
    match &font.gpos {
        None => ctx.diverge("feature list: the font carries no GPOS table".to_owned()),
        Some(gpos) => {
            check_script_list(ctx, gpos, "GPOS");
            checked.push(("gpos_features".into(), Json::count(gpos.features.len())));
            checked.push((
                "gpos_lookups_flag_checked".into(),
                Json::count(check_lookup_flags(ctx, gpos, "GPOS")),
            ));
            let cursive = readback_gpos::check_cursive(ctx, gpos, plan)?;
            checked.push(("cursive_anchors".into(), cursive));
            let kern = readback_gpos::check_kern(ctx, gpos, plan)?;
            checked.push(("kern".into(), kern));
            if !plan.ss10_input.is_empty() {
                let copies: Vec<Sym> = plan.ss10_input.iter().map(|(_, copy)| *copy).collect();
                let anchorless = readback_gpos::check_anchorless_copies(ctx, gpos, &copies);
                checked.push(("anchorless_copies".into(), Json::count(anchorless)));
            }
            if !plan.cosmetic_lines.is_empty() {
                let count = readback_gpos::check_cosmetic_registrations(ctx, gpos, plan)?;
                checked.push(("cosmetic_registrations".into(), Json::count(count)));
            }
        }
    }
    let foreign = readback_gpos::check_foreign(ctx, font, plan)?;
    checked.push(("foreign_lookups".into(), foreign));
    let sequences = readback_gpos::check_variation_glyphs(ctx, font, plan, variation)?;
    checked.push(("variation_sequences".into(), sequences));
    if let Some(intent) = intended.intent {
        let before = ctx.divergences.len();
        let glyphs = readback_intent::check_glyphs(ctx, &font.advances, intent);
        checked.push(("advances".into(), glyphs));
        let cmap = readback_intent::check_cmap(ctx, &font.cmap, intent);
        checked.push(("cmap".into(), cmap));
        let classes = readback_intent::check_gdef(ctx, font.gdef.as_ref(), intent);
        checked.push(("glyph_classes".into(), classes));
        if let Some(details) = intended.details {
            let sequences = variation.iter().any(|(_, bases)| !bases.is_empty());
            checked.extend(check_details(
                ctx,
                font,
                plan,
                intended,
                details,
                bolds.map(|(_, bold)| bold),
                sequences,
            )?);
        }
        let diverged = ctx.divergences.len() - before;
        checked.push(("intent_divergences".into(), Json::count(diverged)));
    }
    if let Some((regular, bold)) = bolds {
        checked.push((
            "bold".into(),
            readback_bold::verify_bold(ctx, regular, bold)?,
        ));
    }
    let count = ctx.divergences.len();
    let mut reported: Vec<Json> = ctx
        .divergences
        .iter()
        .take(MAX_DIVERGENCES)
        .map(|line| Json::str(line))
        .collect();
    if count > MAX_DIVERGENCES {
        reported.push(Json::Str(format!(
            "\u{2026} and {} more",
            count - MAX_DIVERGENCES
        )));
    }
    Ok(Json::Object(vec![
        ("pass".into(), Json::Bool(count == 0)),
        ("font".into(), Json::str(named)),
        ("checked".into(), Json::Object(checked)),
        ("divergences".into(), Json::List(reported)),
        ("divergence_count".into(), Json::count(count)),
    ]))
}

/// The GSUB half of `verify_font`.
fn verify_gsub(
    ctx: &mut Ctx,
    font: &Font<'_>,
    gsub: &Layout,
    bytes: &[u8],
    plan: &Plan,
    checked: &mut Vec<(String, Json)>,
) -> Result<(), String> {
    let mut budget = readback_settle::gsub_offset_budget(bytes)?;
    for line in readback_settle::budget_divergences(&budget, SUBTABLE_OFFSET_HEADROOM_FLOOR) {
        ctx.diverge(line);
    }
    checked.push(("gsub_budget".into(), Json::Null));
    let lookups = &gsub.lookups;
    check_script_list(ctx, gsub, "GSUB");
    checked.push(("gsub_features".into(), Json::count(gsub.features.len())));
    checked.push((
        "gsub_lookups_flag_checked".into(),
        Json::count(check_lookup_flags(ctx, gsub, "GSUB")),
    ));
    let boundary = check_boundary_glyphs(ctx, font, gsub)?;
    checked.push(("boundary_glyphs".into(), boundary));
    if let Some(indices) = check_feature_list(ctx, plan, gsub) {
        let stages = check_definition_order(ctx, plan, &indices);
        if !plan.ss10_input.is_empty() {
            let index = indices.get("ss10")[0];
            if stage_lookup(ctx, lookups, index, "ss10 input substitution").is_some() {
                let count = check_single_stage(
                    ctx,
                    "ss10 input substitution",
                    &lookups[usize::from(index)],
                    &plan.ss10_input,
                );
                checked.push(("ss10_substitutions".into(), Json::count(count)));
                let exempt: Vec<u16> = stages
                    .iter()
                    .filter(|(name, _)| name == "qs_namer_dot_word_start")
                    .map(|(_, index)| *index)
                    .collect();
                let isolation =
                    check_isolation(ctx, font, plan, gsub, usize::from(index), &exempt)?;
                checked.push(("isolation".into(), isolation));
            }
        }
        let mut marker_substitutions = 0;
        for (feature, lines) in &plan.marker_lines {
            let index = indices.get(feature)[0];
            let stage = format!("marker {feature}");
            if stage_lookup(ctx, lookups, index, &stage).is_some() {
                marker_substitutions +=
                    check_single_stage(ctx, &stage, &lookups[usize::from(index)], lines);
            }
        }
        checked.push((
            "marker_substitutions".into(),
            Json::count(marker_substitutions),
        ));
        if !plan.cosmetic_lines.is_empty() {
            let count = check_cosmetic(ctx, font, plan, gsub, &indices);
            checked.push(("cosmetic_substitutions".into(), Json::count(count)));
        }
        for (stage_name, stage_index) in &stages {
            if stage_lookup(ctx, lookups, *stage_index, stage_name).is_none() {
                continue;
            }
            let index = usize::from(*stage_index);
            let lookup = &lookups[index];
            match stage_name.as_str() {
                "qs_formation_guarded" => {
                    let rows = check_guarded_formation(ctx, plan, lookup, lookups)?;
                    checked.push(("guarded_rows".into(), Json::count(rows)));
                }
                "qs_formation" => {
                    let count = check_plain_formation(ctx, plan, lookup);
                    checked.push(("plain_ligatures".into(), Json::count(count)));
                }
                "qs_zwnj" => {
                    let count = check_zwnj_lock(ctx, plan, lookup, lookups)?;
                    checked.push(("zwnj_lock_members".into(), Json::count(count)));
                }
                "qs_settle" => {
                    let settled = readback_settle::check_settle(ctx, plan, index, gsub)?;
                    checked.extend(settled.checked(lookups, index));
                    let (bytes, subtable, lookup) = settled.largest_group(lookups, index);
                    budget.largest_group = Some((bytes, subtable, lookup));
                    if bytes > GROUP_RULE_BYTES_CEILING {
                        ctx.diverge(format!(
                            "gsub budget: subtable {} of settlement lookup {} holds {} bytes of format-2 rules, over the {}-byte ceiling",
                            subtable.map_or_else(|| "None".to_owned(), |at| at.to_string()),
                            lookup.map_or_else(|| "None".to_owned(), |at| at.to_string()),
                            thousands(bytes),
                            thousands(GROUP_RULE_BYTES_CEILING)
                        ));
                    }
                }
                "qs_namer_dot_word_start" => {
                    let rows = check_namer_dot(ctx, plan, lookup, lookups)?;
                    checked.push(("namer_rows".into(), Json::count(rows)));
                }
                _ => ctx.diverge(format!(
                    "calt stage {stage_name}: read-back knows no such stage, so nothing holds its lookup to the plan"
                )),
            }
        }
        for stage in unnamed_stages(plan) {
            ctx.diverge(format!(
                "calt stage {stage}: the plan has rows for it and does not name it among its stages {}",
                repr_list(&plan.calt_stages)
            ));
        }
    }
    let slot = checked
        .iter_mut()
        .find(|(key, _)| key == "gsub_budget")
        .expect("the budget's place");
    slot.1 = budget.json();
    Ok(())
}

/// The script list: `DFLT` alone, with a default language system and no other, no required feature, registering every feature of the list.
fn check_script_list(ctx: &mut Ctx, table: &Layout, label: &str) {
    let tags: Vec<&str> = table
        .scripts
        .iter()
        .map(|script| script.tag.as_str())
        .collect();
    if tags != ["DFLT"] {
        ctx.diverge(format!(
            "script list ({label}): scripts are {}, expected exactly DFLT",
            repr_list(&tags)
        ));
        return;
    }
    let script = &table.scripts[0];
    let Some(default) = &script.default else {
        ctx.diverge(format!(
            "script list ({label}): DFLT carries no DefaultLangSys"
        ));
        return;
    };
    if script.lang_sys_count != 0 {
        ctx.diverge(format!(
            "script list ({label}): DFLT carries {} language systems, expected none",
            script.lang_sys_count
        ));
    }
    if default.required != NO_REQUIRED_FEATURE {
        ctx.diverge(format!(
            "script list ({label}): ReqFeatureIndex is {}, expected 0xFFFF",
            default.required
        ));
    }
    let mut registered = default.features.clone();
    registered.sort_unstable();
    registered.dedup();
    let listed: Vec<u16> = (0..table.features.len())
        .map(|index| u16::try_from(index).expect("a feature count fits u16"))
        .collect();
    if registered != listed {
        ctx.diverge(format!(
            "script list ({label}): DefaultLangSys registers features {}, but the feature list holds {}",
            int_list(&registered),
            int_list(&listed)
        ));
    }
}

/// Every lookup's flag is 0; returns how many lookups it checked.
fn check_lookup_flags(ctx: &mut Ctx, table: &Layout, label: &str) -> usize {
    for (index, lookup) in table.lookups.iter().enumerate() {
        if lookup.flag != 0 {
            ctx.diverge(format!(
                "lookupFlag: {label} lookup {index} carries LookupFlag {}, expected 0",
                lookup.flag
            ));
        }
        if let Some(set) = lookup.mark_filtering_set
            && set != 0
        {
            ctx.diverge(format!(
                "lookupFlag: {label} lookup {index} carries MarkFilteringSet {set}, expected none"
            ));
        }
    }
    table.lookups.len()
}

/// The lookup at `index`, if the list holds it.
pub fn lookup_at(lookups: &[Lookup], index: i64) -> Option<&Lookup> {
    usize::try_from(index).ok().and_then(|at| lookups.get(at))
}

/// The lookup at a stage's index, a divergence naming the stage when the index lies past the lookup list.
fn stage_lookup<'l>(
    ctx: &mut Ctx,
    lookups: &'l [Lookup],
    index: u16,
    stage: &str,
) -> Option<&'l Lookup> {
    let found = lookups.get(usize::from(index));
    if found.is_none() {
        ctx.diverge(format!(
            "{stage}: registered as lookup {index}, which the lookup list does not hold"
        ));
    }
    found
}

/// The lookup's single substitutions, or none unless every subtable is one; the reader refuses a glyph two subtables cover, so each glyph has one substitute.
pub fn single_mapping(lookup: &Lookup) -> Option<Vec<(Sym, Sym)>> {
    if lookup.subtables.is_empty() {
        return None;
    }
    let mut mapping: Vec<(Sym, Sym)> = Vec::new();
    for subtable in &lookup.subtables {
        let Subtable::SingleSubst(pairs) = subtable else {
            return None;
        };
        mapping.extend(pairs);
    }
    Some(keep_last(mapping))
}

/// The lookup's ligatures keyed by their whole sequence, or none unless every subtable is a ligature substitution; the reader refuses a sequence given twice, across the subtables too, and a ligature listed after one whose components are a prefix of its own, so every ligature here is one a shaper forms.
fn ligature_map(lookup: &Lookup) -> Option<HashMap<Vec<Sym>, Sym>> {
    if lookup.subtables.is_empty() {
        return None;
    }
    let mut formed: HashMap<Vec<Sym>, Sym> = HashMap::default();
    for subtable in &lookup.subtables {
        let Subtable::LigatureSubst(sets) = subtable else {
            return None;
        };
        for (first, ligatures) in sets {
            for ligature in ligatures {
                let mut sequence = vec![*first];
                sequence.extend(&ligature.components);
                formed.insert(sequence, ligature.glyph);
            }
        }
    }
    Some(formed)
}

/// The ClassDef's classes as glyph sets, with class 0 the glyphs of `all` it does not class when `complete`, as the boundary and settlement checks read a rule's slots, and left out otherwise.
pub fn class_sets(ctx: &mut Ctx, def: &otf::ClassDef, all: Option<SetId>) -> HashMap<u16, SetId> {
    let mut by_class: HashMap<u16, Vec<Sym>> = HashMap::default();
    for (glyph, class) in &def.0 {
        by_class.entry(*class).or_default().push(*glyph);
    }
    let mut found: HashMap<u16, SetId> = by_class
        .into_iter()
        .map(|(class, glyphs)| (class, ctx.sets.intern(glyphs)))
        .collect();
    if let Some(all) = all {
        let mut classed: Vec<Sym> = def.0.iter().map(|(glyph, _)| *glyph).collect();
        classed.sort_unstable();
        let rest = difference(ctx.sets.get(all), &classed);
        let zero = found
            .get(&0)
            .map(|set| ctx.sets.get(*set).to_vec())
            .unwrap_or_default();
        let mut merged = rest;
        merged.extend(zero);
        let zero = ctx.sets.intern(merged);
        found.insert(0, zero);
    }
    found
}

/// Every contextual or chained-context rule of the lookup, from any of the three formats, a format-2 class 0 resolved to the glyphs its ClassDef does not class, and a problem for each subtable that is neither.
pub fn chain_rows(ctx: &mut Ctx, lookup: &Lookup) -> Result<(Vec<ChainRow>, Vec<String>), String> {
    let mut rows: Vec<ChainRow> = Vec::new();
    let mut problems: Vec<String> = Vec::new();
    for (index, subtable) in lookup.subtables.iter().enumerate() {
        let Some(chain) = subtable.chain() else {
            match subtable.format() {
                None => problems.push(format!(
                    "subtable {index} is {} format None, which no stage emits",
                    subtable.kind()
                )),
                Some(format) => problems.push(format!(
                    "subtable {index} is {} format {format}, which no stage emits",
                    subtable.kind()
                )),
            }
            continue;
        };
        match chain {
            otf::Chain::Coverages {
                backtrack,
                input,
                lookahead,
                records,
            } => {
                let mut intern = |slots: &[Vec<Sym>]| -> Vec<SetId> {
                    slots
                        .iter()
                        .map(|slot| ctx.sets.intern(slot.clone()))
                        .collect()
                };
                rows.push(ChainRow {
                    backtrack: intern(backtrack),
                    input: intern(input),
                    lookahead: intern(lookahead),
                    records: records.clone(),
                });
            }
            otf::Chain::Glyphs { coverage, sets } => {
                for (position, set) in sets.iter().enumerate() {
                    let Some(rules) = set else { continue };
                    let lead = ctx.singleton(coverage[position]);
                    for rule in rules {
                        let mut singles = |glyphs: &[Sym]| -> Vec<SetId> {
                            glyphs.iter().map(|glyph| ctx.singleton(*glyph)).collect()
                        };
                        let backtrack = singles(&rule.backtrack);
                        let mut input = vec![lead];
                        input.extend(singles(&rule.input));
                        let lookahead = singles(&rule.lookahead);
                        rows.push(ChainRow {
                            backtrack,
                            input,
                            lookahead,
                            records: rule.records.clone(),
                        });
                    }
                }
            }
            otf::Chain::Classes {
                coverage,
                backtrack,
                input,
                lookahead,
                sets,
            } => {
                let all = Some(ctx.all);
                let covered = ctx.sets.intern(coverage.clone());
                let backtrack_sets = class_sets(ctx, backtrack, all);
                let input_sets = class_sets(ctx, input, all);
                let lookahead_sets = class_sets(ctx, lookahead, all);
                let empty = ctx.sets.intern(Vec::new());
                let class =
                    |sets: &HashMap<u16, SetId>, class: &u16| *sets.get(class).unwrap_or(&empty);
                for (input_class, set) in sets.iter().enumerate() {
                    let Some(rules) = set else { continue };
                    let class_glyphs = input_sets
                        .get(&u16::try_from(input_class).expect("a class count fits u16"))
                        .map_or_else(Vec::new, |set| ctx.sets.get(*set).to_vec());
                    let lead = ctx
                        .sets
                        .intern(intersect(&class_glyphs, ctx.sets.get(covered)));
                    for rule in rules {
                        let mut slots = vec![lead];
                        slots.extend(rule.input.iter().map(|klass| class(&input_sets, klass)));
                        rows.push(ChainRow {
                            backtrack: rule
                                .backtrack
                                .iter()
                                .map(|klass| class(&backtrack_sets, klass))
                                .collect(),
                            input: slots,
                            lookahead: rule
                                .lookahead
                                .iter()
                                .map(|klass| class(&lookahead_sets, klass))
                                .collect(),
                            records: rule.records.clone(),
                        });
                    }
                }
            }
        }
    }
    Ok((rows, problems))
}

/// The boundary glyphs are inert: no substituted position of any lookup admits `uni200C` or `space`, `uni200C` advances 0, and neither draws ink.
fn check_boundary_glyphs(ctx: &mut Ctx, font: &Font<'_>, gsub: &Layout) -> Result<Json, String> {
    let stage = "boundary glyphs";
    let boundary: Vec<Sym> = ctx.sorted(BOUNDARY_GLYPHS.iter().filter_map(|name| ctx.find(name)));
    let mut positions: usize = 0;
    for (index, lookup) in gsub.lookups.iter().enumerate() {
        if lookup.subtables.first().and_then(Subtable::chain).is_some() {
            let (rows, problems) = chain_rows(ctx, lookup)?;
            for problem in problems {
                ctx.diverge(format!("{stage}: lookup {index} {problem}"));
            }
            for (row_index, row) in rows.iter().enumerate() {
                for (sequence, _) in &row.records {
                    positions += 1;
                    let sequence = usize::from(*sequence);
                    if sequence >= row.input.len() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} row {row_index} substitutes sequence index {sequence} past its {} input slots",
                            row.input.len()
                        ));
                        continue;
                    }
                    let slot = row.input[sequence];
                    let hit: Vec<Sym> = boundary
                        .iter()
                        .copied()
                        .filter(|glyph| ctx.sets.contains(slot, *glyph))
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} row {row_index} substitutes input slot {sequence}, whose class admits {}",
                            ctx.sorted_names(hit, usize::MAX)
                        ));
                    }
                }
            }
            continue;
        }
        for (position, subtable) in lookup.subtables.iter().enumerate() {
            match subtable {
                Subtable::SingleSubst(mapping) => {
                    positions += mapping.len();
                    let hit = mapping
                        .iter()
                        .map(|(from, _)| *from)
                        .filter(|glyph| boundary.contains(glyph));
                    let hit = ctx.sorted(hit);
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes {} itself",
                            ctx.names(&hit)
                        ));
                    }
                }
                Subtable::MultipleSubst(sequences) => {
                    positions += sequences.len();
                    let hit = sequences
                        .iter()
                        .map(|(from, _)| *from)
                        .filter(|glyph| boundary.contains(glyph));
                    let hit = ctx.sorted(hit);
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes {} itself",
                            ctx.names(&hit)
                        ));
                    }
                }
                Subtable::LigatureSubst(sets) => {
                    for (first, ligatures) in sets {
                        for ligature in ligatures {
                            positions += 1;
                            let mut sequence = vec![*first];
                            sequence.extend(&ligature.components);
                            let hit = ctx.sorted(
                                sequence
                                    .iter()
                                    .copied()
                                    .filter(|glyph| boundary.contains(glyph)),
                            );
                            if !hit.is_empty() {
                                let joined: Vec<&str> =
                                    sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} forms {}, whose input admits {}",
                                    joined.join(" "),
                                    ctx.names(&hit)
                                ));
                            }
                        }
                    }
                }
                other => ctx.diverge(format!(
                    "{stage}: lookup {index} subtable {position} is {}, which no stage emits",
                    other.kind()
                )),
            }
        }
    }
    let mut members = vec![("substituted_positions".to_owned(), Json::count(positions))];
    for name in BOUNDARY_GLYPHS {
        let glyph = ctx
            .find(name)
            .filter(|glyph| (*glyph as usize) < ctx.glyphs.order_len());
        let Some(glyph) = glyph else {
            ctx.diverge(format!("{stage}: the font carries no {name}"));
            members.push((name.to_owned(), Json::Null));
            continue;
        };
        let advance = i64::from(font.advances[glyph as usize]);
        let bounds = readback_bold::bounds(&font.cff, glyph as usize)?;
        members.push((
            name.to_owned(),
            Json::Object(vec![
                ("advance".into(), Json::Int(advance)),
                ("inked".into(), Json::Bool(bounds.is_some())),
            ]),
        ));
        if name == ZWNJ_GLYPH && advance != 0 {
            ctx.diverge(format!(
                "{stage}: {name} carries an advance of {advance}, expected 0"
            ));
        }
        if let Some((x_min, y_min, x_max, y_max)) = bounds {
            ctx.diverge(format!(
                "{stage}: {name} draws ink over ({x_min}, {y_min}, {x_max}, {y_max}), expected an empty outline"
            ));
        }
    }
    Ok(Json::Object(members))
}

/// The GSUB half of the overlay's isolation: the ss10 input substitution covers every letter cmap glyph, and no copy has a cmap entry of its own or appears in any other GSUB lookup but the namer dot's.
fn check_isolation(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    gsub: &Layout,
    ss10_input: usize,
    exempt: &[u16],
) -> Result<Json, String> {
    let stage = "isolation";
    let mut boundary: Vec<Sym> = BOUNDARY_GLYPHS
        .iter()
        .filter_map(|name| ctx.find(name))
        .collect();
    if let Some((dot, _, _)) = plan.namer_dot_stage {
        boundary.push(dot);
    }
    let cmap: Vec<Sym> = font.cmap.best.clone().unwrap_or_default();
    let mut letters: Vec<Sym> = cmap
        .iter()
        .copied()
        .filter(|glyph| plan.named_glyphs.contains(glyph) && !boundary.contains(glyph))
        .collect();
    letters.sort_unstable();
    letters.dedup();
    let Some(mapping) = single_mapping(&gsub.lookups[ss10_input]) else {
        ctx.diverge(format!(
            "{stage}: the ss10 input substitution holds no single substitutions"
        ));
        return Ok(Json::Object(vec![
            ("cmap_letters".into(), Json::count(letters.len())),
            ("copies".into(), Json::count(0)),
            ("positions_checked".into(), Json::count(0)),
        ]));
    };
    let mut sources: Vec<Sym> = mapping.iter().map(|(from, _)| *from).collect();
    sources.sort_unstable();
    sources.dedup();
    let uncovered = ctx.sorted(difference(&letters, &sources));
    if !uncovered.is_empty() {
        ctx.diverge(format!(
            "{stage}: {} letter cmap glyphs stay in the join pipeline under ss10: {}",
            uncovered.len(),
            ctx.names(&uncovered[..uncovered.len().min(5)])
        ));
    }
    let stray = difference(&sources, &letters);
    if !stray.is_empty() {
        ctx.diverge(format!(
            "{stage}: the ss10 input substitution replaces {}, which no codepoint reaches",
            ctx.sorted_names(stray, 5)
        ));
    }
    let copies = ctx.sets.intern(mapping.iter().map(|(_, to)| *to).collect());
    let mut mapped = cmap.clone();
    mapped.sort_unstable();
    mapped.dedup();
    let encoded = intersect(ctx.sets.get(copies), &mapped);
    if !encoded.is_empty() {
        ctx.diverge(format!(
            "{stage}: copies {} carry cmap entries of their own",
            ctx.sorted_names(encoded, 5)
        ));
    }
    let mut positions = 0usize;
    for (index, lookup) in gsub.lookups.iter().enumerate() {
        if index == ss10_input || exempt.iter().any(|exempt| usize::from(*exempt) == index) {
            continue;
        }
        for subtable in &lookup.subtables {
            match subtable {
                Subtable::MultipleSubst(sequences) => {
                    positions += sequences.len();
                    let touched: Vec<Sym> = sequences
                        .iter()
                        .flat_map(|(from, to)| std::iter::once(*from).chain(to.iter().copied()))
                        .collect();
                    let hit: Vec<Sym> = touched
                        .into_iter()
                        .filter(|glyph| ctx.sets.contains(copies, *glyph))
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes a copy ({})",
                            ctx.sorted_names(hit, 5)
                        ));
                    }
                }
                Subtable::SingleSubst(pairs) => {
                    positions += pairs.len();
                    let touched: Vec<Sym> =
                        pairs.iter().flat_map(|(from, to)| [*from, *to]).collect();
                    let hit: Vec<Sym> = touched
                        .into_iter()
                        .filter(|glyph| ctx.sets.contains(copies, *glyph))
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes a copy ({})",
                            ctx.sorted_names(hit, 5)
                        ));
                    }
                }
                Subtable::LigatureSubst(sets) => {
                    for (first, ligatures) in sets {
                        for ligature in ligatures {
                            positions += 1;
                            let mut touched = vec![*first];
                            touched.extend(&ligature.components);
                            let sequence: Vec<&str> =
                                touched.iter().map(|glyph| ctx.name(*glyph)).collect();
                            let sequence = sequence.join(" ");
                            touched.push(ligature.glyph);
                            let hit: Vec<Sym> = touched
                                .into_iter()
                                .filter(|glyph| ctx.sets.contains(copies, *glyph))
                                .collect();
                            if !hit.is_empty() {
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} forms {sequence} -> {}, which names a copy ({})",
                                    ctx.name(ligature.glyph),
                                    ctx.sorted_names(hit, 5)
                                ));
                            }
                        }
                    }
                }
                Subtable::ContextSubst(_) | Subtable::ChainSubst(_) => {
                    let (rows, problems) = chain_rows(ctx, lookup)?;
                    for problem in problems {
                        ctx.diverge(format!("{stage}: lookup {index} {problem}"));
                    }
                    for (row_index, row) in rows.iter().enumerate() {
                        for (slot_index, slot) in row.input.iter().enumerate() {
                            positions += 1;
                            let hit = intersect(ctx.sets.get(*slot), ctx.sets.get(copies));
                            if !hit.is_empty() {
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} row {row_index} input slot {slot_index} admits a copy ({})",
                                    ctx.sorted_names(hit, 5)
                                ));
                            }
                        }
                    }
                    break;
                }
                _ => {}
            }
        }
    }
    Ok(Json::Object(vec![
        ("cmap_letters".into(), Json::count(letters.len())),
        ("copies".into(), Json::count(ctx.sets.len(copies))),
        ("positions_checked".into(), Json::count(positions)),
    ]))
}

/// Each feature tag's lookup indices, records of one tag joined in record order.
pub struct Indices(Vec<(String, Vec<u16>)>);

impl Indices {
    pub fn of(table: &Layout) -> Self {
        let mut found: Vec<(String, Vec<u16>)> = Vec::new();
        for feature in &table.features {
            match found.iter_mut().find(|(tag, _)| *tag == feature.tag) {
                Some((_, lookups)) => lookups.extend(&feature.lookups),
                None => found.push((feature.tag.clone(), feature.lookups.clone())),
            }
        }
        Self(found)
    }

    /// The lookups `tag` registers, empty when no record has the tag.
    pub fn get(&self, tag: &str) -> &[u16] {
        self.0
            .iter()
            .find(|(held, _)| held == tag)
            .map_or(&[], |(_, lookups)| lookups.as_slice())
    }

    pub fn has(&self, tag: &str) -> bool {
        self.0.iter().any(|(held, _)| held == tag)
    }

    pub fn iter(&self) -> impl Iterator<Item = &(String, Vec<u16>)> {
        self.0.iter()
    }
}

/// The GSUB feature tags the plan registers, sorted.
pub fn plan_gsub_tags(plan: &Plan) -> Vec<String> {
    let mut tags = vec!["calt".to_owned()];
    tags.extend(plan.marker_lines.iter().map(|(feature, _)| feature.clone()));
    tags.extend(
        plan.cosmetic_lines
            .iter()
            .map(|(feature, _)| feature.clone()),
    );
    if !plan.ss10_input.is_empty() {
        tags.push("ss10".to_owned());
    }
    tags.sort();
    tags
}

/// The GSUB feature list registers exactly the plan's features beside the foreign ones, each planned one but `calt` with exactly one lookup; returns each tag's lookup indices.
fn check_feature_list(ctx: &mut Ctx, plan: &Plan, gsub: &Layout) -> Option<Indices> {
    let tags: Vec<&str> = gsub
        .features
        .iter()
        .map(|feature| feature.tag.as_str())
        .collect();
    let expected = plan_gsub_tags(plan);
    let mut planned: Vec<&str> = tags
        .iter()
        .copied()
        .filter(|tag| !FOREIGN_GSUB_FEATURES.contains(tag))
        .collect();
    planned.sort_unstable();
    let mut sorted_tags = tags.clone();
    sorted_tags.sort_unstable();
    if planned != expected {
        ctx.diverge(format!(
            "feature list: GSUB registers {}, expected {} and any of {}",
            repr_list(&sorted_tags),
            repr_list(&expected),
            repr_list(&FOREIGN_GSUB_FEATURES)
        ));
        return None;
    }
    if tags != sorted_tags {
        ctx.diverge(format!(
            "feature list: GSUB feature records are ordered {}, expected them sorted",
            repr_list(&tags)
        ));
    }
    let indices = Indices::of(gsub);
    let calt = indices.get("calt");
    if calt.len() != plan.calt_stages.len() {
        ctx.diverge(format!(
            "calt registration: calt carries {} lookups {}, expected {} for stages {}",
            calt.len(),
            int_list(calt),
            plan.calt_stages.len(),
            repr_list(&plan.calt_stages)
        ));
        return None;
    }
    for tag in &expected {
        if tag != "calt" && indices.get(tag).len() != 1 {
            ctx.diverge(format!(
                "feature list: {tag} carries lookups {}, expected exactly one",
                int_list(indices.get(tag))
            ));
            return None;
        }
    }
    Some(indices)
}

/// The `calt` stages the plan has rows for and does not name, which nothing would hold the font to.
fn unnamed_stages(plan: &Plan) -> Vec<&'static str> {
    [
        (
            "qs_formation_guarded",
            !plan.formation_guarded_rows.is_empty(),
        ),
        ("qs_formation", !plan.formation_plain.is_empty()),
        ("qs_zwnj", !plan.locked_glyphs.is_empty()),
        ("qs_settle", !plan.settle_rules.is_empty()),
        ("qs_namer_dot_word_start", plan.namer_dot_stage.is_some()),
    ]
    .into_iter()
    .filter(|(stage, planned)| *planned && !plan.calt_stages.iter().any(|name| name == stage))
    .map(|(stage, _)| stage)
    .collect()
}

/// Each calt stage's lookup index, in the plan's order with a stage named twice kept at its first place with its last index, as `dict(zip(…))` keeps it.
fn check_definition_order(ctx: &mut Ctx, plan: &Plan, indices: &Indices) -> Vec<(String, u16)> {
    let stages: Vec<(String, u16)> = keep_last(
        plan.calt_stages
            .iter()
            .cloned()
            .zip(indices.get("calt").iter().copied()),
    );
    let stage_index = |name: &str| {
        stages
            .iter()
            .find(|(held, _)| held == name)
            .map(|(_, index)| *index)
    };
    let mut chain: Vec<(String, u16)> = Vec::new();
    if !plan.ss10_input.is_empty() {
        chain.push(("qs_ss10_isolated_input".into(), indices.get("ss10")[0]));
    }
    for name in &plan.calt_stages {
        if name == "qs_zwnj" {
            for (feature, _) in &plan.marker_lines {
                chain.push((format!("qs_{feature}_marker"), indices.get(feature)[0]));
            }
        }
        chain.push((
            name.clone(),
            stage_index(name).expect("every stage is kept"),
        ));
    }
    for (feature, _) in &plan.cosmetic_lines {
        chain.push((format!("qs_{feature}_cosmetic"), indices.get(feature)[0]));
    }
    for pair in chain.windows(2) {
        let ((earlier, earlier_index), (later, later_index)) = (&pair[0], &pair[1]);
        if earlier_index >= later_index {
            ctx.diverge(format!(
                "lookup order: {earlier} is lookup {earlier_index} but {later} is lookup {later_index}, so the stages do not run in definition order"
            ));
        }
    }
    stages
}

/// A stage's lookup holds exactly the plan's single substitutions; returns how many it checked.
fn check_single_stage(
    ctx: &mut Ctx,
    stage: &str,
    lookup: &Lookup,
    expected: &[(Sym, Sym)],
) -> usize {
    let Some(mapping) = single_mapping(lookup) else {
        ctx.diverge(format!("{stage}: the lookup holds no single substitutions"));
        return 0;
    };
    let have: HashMap<Sym, Sym> = mapping.iter().copied().collect();
    let want: HashMap<Sym, Sym> = expected.iter().copied().collect();
    if have != want {
        let missing = ctx.sorted(
            want.keys()
                .copied()
                .filter(|glyph| !have.contains_key(glyph)),
        );
        let extra = ctx.sorted(
            have.keys()
                .copied()
                .filter(|glyph| !want.contains_key(glyph)),
        );
        let mut wrong: Vec<String> = have
            .iter()
            .filter(|(glyph, target)| want.get(glyph).is_some_and(|wanted| wanted != *target))
            .map(|(glyph, target)| {
                format!(
                    "{} -> {} (expected {})",
                    ctx.name(*glyph),
                    ctx.name(*target),
                    ctx.name(want[glyph])
                )
            })
            .collect();
        wrong.sort();
        ctx.diverge(format!(
            "{stage}: {} substitutions, expected {}; missing {}, unplanned {}, retargeted {}",
            have.len(),
            want.len(),
            ctx.names(&missing[..missing.len().min(5)]),
            ctx.names(&extra[..extra.len().min(5)]),
            repr_list(&wrong[..wrong.len().min(5)])
        ));
    }
    have.len()
}

/// A formation row as `compare_rows` compares them: the sequence, the lookahead slots and the ligature.
type Row = (Vec<Sym>, Vec<SetId>, Option<Sym>);

fn row_text(ctx: &Ctx, row: &Row) -> String {
    let sequence: Vec<&str> = row.0.iter().map(|glyph| ctx.name(*glyph)).collect();
    format!(
        "{} before {} -> {}",
        sequence.join(" "),
        ctx.slots_text(&row.1),
        row.2.map_or("None", |glyph| ctx.name(glyph))
    )
}

/// The two row lists compared per lead glyph.
fn compare_rows(ctx: &mut Ctx, stage: &str, expected: &[Row], got: &[Row]) {
    let mut by_lead: HashMap<Sym, (Vec<&Row>, Vec<&Row>)> = HashMap::default();
    for row in expected {
        by_lead.entry(row.0[0]).or_default().0.push(row);
    }
    for row in got {
        by_lead.entry(row.0[0]).or_default().1.push(row);
    }
    for lead in ctx.sorted(by_lead.keys().copied()) {
        let (want, have) = &by_lead[&lead];
        if want.len() != have.len() {
            ctx.diverge(format!(
                "{stage}: {} carries {} rows, expected {}",
                ctx.name(lead),
                have.len(),
                want.len()
            ));
            continue;
        }
        for (index, (one, other)) in want.iter().zip(have).enumerate() {
            if one != other {
                ctx.diverge(format!(
                    "{stage}: {} row {index} is {}, expected {}",
                    ctx.name(lead),
                    row_text(ctx, other),
                    row_text(ctx, one)
                ));
            }
        }
    }
}

/// The guarded formation lookup holds exactly the plan's guarded rows, per lead glyph, in order.
fn check_guarded_formation(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "formation guarded";
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    let mut got: Vec<Row> = Vec::new();
    for (index, row) in rows.iter().enumerate() {
        if !row.backtrack.is_empty() {
            ctx.diverge(format!(
                "{stage}: row {index} carries a backtrack slot, which no formation row emits"
            ));
            continue;
        }
        let sequence: Vec<Sym> = row
            .input
            .iter()
            .filter(|slot| ctx.sets.len(**slot) == 1)
            .map(|slot| ctx.sets.get(*slot)[0])
            .collect();
        if sequence.is_empty() || sequence.len() != row.input.len() {
            ctx.diverge(format!(
                "{stage}: row {index} has a non-singleton input slot {}",
                ctx.slots_text(&row.input)
            ));
            continue;
        }
        let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
        let joined = names.join(" ");
        let mut ligature = None;
        if !row.records.is_empty() {
            if row.records.len() != 1 || row.records[0].0 != 0 {
                ctx.diverge(format!(
                    "{stage}: row {index} ({joined}) carries substitutions {}, expected one at sequence index 0",
                    records_repr(&row.records)
                ));
                continue;
            }
            let target = row.records[0].1;
            let formed = lookup_at(lookups, i64::from(target)).and_then(ligature_map);
            // The nested lookup is not held to the glyphs the row matched, and its ligature set tries the longest first, so a longer ligature there forms in the row's place wherever its other components follow.
            let mut longer: Vec<&Vec<Sym>> = formed
                .iter()
                .flat_map(HashMap::keys)
                .filter(|held| held.len() > sequence.len() && held.starts_with(&sequence))
                .collect();
            longer.sort_unstable();
            for held in longer {
                let held: Vec<&str> = held.iter().map(|glyph| ctx.name(*glyph)).collect();
                let line = format!(
                    "{stage}: row {index} ({joined}) resolves through lookup {target}, which also forms {}, a ligature a shaper takes in the row's place",
                    held.join(" ")
                );
                ctx.diverge(line);
            }
            match formed.as_ref().and_then(|formed| formed.get(&sequence)) {
                Some(glyph) => ligature = Some(*glyph),
                None => {
                    ctx.diverge(format!(
                        "{stage}: row {index} ({joined}) resolves through lookup {target}, which forms no ligature for that sequence"
                    ));
                    continue;
                }
            }
        }
        got.push((sequence, row.lookahead.clone(), ligature));
    }
    let expected: Vec<Row> = plan
        .formation_guarded_rows
        .iter()
        .map(|row| (row.sequence.clone(), row.lookahead.clone(), row.ligature))
        .collect();
    compare_rows(ctx, stage, &expected, &got);
    Ok(got.len())
}

/// The plain formation lookup holds exactly the plan's ligatures.
fn check_plain_formation(ctx: &mut Ctx, plan: &Plan, lookup: &Lookup) -> usize {
    let stage = "formation plain";
    let Some(formed) = ligature_map(lookup) else {
        ctx.diverge(format!(
            "{stage}: the lookup holds no ligature substitutions"
        ));
        return 0;
    };
    let mut expected: HashMap<Vec<Sym>, Sym> = HashMap::default();
    for (sequence, name) in &plan.formation_plain {
        if expected.contains_key(sequence) {
            let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
            ctx.diverge(format!("{stage}: the plan forms {} twice", names.join(" ")));
        }
        expected.insert(sequence.clone(), *name);
    }
    if formed != expected {
        let joined = |sequence: &Vec<Sym>| -> String {
            let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
            names.join(" ")
        };
        let mut missing: Vec<String> = expected
            .keys()
            .filter(|sequence| !formed.contains_key(*sequence))
            .map(joined)
            .collect();
        missing.sort();
        let mut extra: Vec<String> = formed
            .keys()
            .filter(|sequence| !expected.contains_key(*sequence))
            .map(joined)
            .collect();
        extra.sort();
        let mut wrong: Vec<String> = formed
            .iter()
            .filter(|(sequence, glyph)| {
                expected
                    .get(*sequence)
                    .is_some_and(|wanted| wanted != *glyph)
            })
            .map(|(sequence, glyph)| {
                format!(
                    "{} -> {} (expected {})",
                    joined(sequence),
                    ctx.name(*glyph),
                    ctx.name(expected[sequence])
                )
            })
            .collect();
        wrong.sort();
        ctx.diverge(format!(
            "{stage}: {} ligatures, expected {}; missing {}, unplanned {}, retargeted {}",
            formed.len(),
            expected.len(),
            repr_list(&missing[..missing.len().min(5)]),
            repr_list(&extra[..extra.len().min(5)]),
            repr_list(&wrong[..wrong.len().min(5)])
        ));
    }
    formed.len()
}

/// The ZWNJ lock locks exactly the glyphs the plan locks, through a lock rule its input class and outputs match.
fn check_zwnj_lock(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "zwnj lock";
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    if rows.len() != 1 {
        ctx.diverge(format!(
            "{stage}: {} rows, expected exactly one",
            rows.len()
        ));
        return Ok(0);
    }
    let row = &rows[0];
    let expected_input = ctx
        .sets
        .intern(plan.locked_glyphs.iter().map(|(_, raw)| *raw).collect());
    let zwnj_slot = ctx.singleton(ctx.zwnj);
    if row.backtrack != [zwnj_slot] {
        ctx.diverge(format!(
            "{stage}: backtrack is {}, expected [{{uni200C}}]",
            ctx.slots_text(&row.backtrack)
        ));
    }
    if !row.lookahead.is_empty() {
        ctx.diverge(format!(
            "{stage}: lookahead is {}, expected none",
            ctx.slots_text(&row.lookahead)
        ));
    }
    if row.input.len() != 1 || row.input[0] != expected_input {
        let held = if row.input.len() == 1 {
            ctx.sorted_names(ctx.sets.get(row.input[0]).to_vec(), usize::MAX)
        } else {
            ctx.slots_text(&row.input)
        };
        ctx.diverge(format!(
            "{stage}: the input class holds {held}, expected the {} lock inputs",
            ctx.sets.len(expected_input)
        ));
        return Ok(0);
    }
    if row.records.len() != 1 || row.records[0].0 != 0 {
        ctx.diverge(format!(
            "{stage}: substitutions are {}, expected one at sequence index 0",
            records_repr(&row.records)
        ));
        return Ok(0);
    }
    let Some(inner) = lookup_at(lookups, i64::from(row.records[0].1)) else {
        ctx.diverge(format!(
            "{stage}: substitution names lookup {}, which does not exist",
            row.records[0].1
        ));
        return Ok(0);
    };
    let expected_mapping = keep_last(
        plan.locked_glyphs
            .iter()
            .map(|(locked, raw)| (*raw, *locked)),
    );
    Ok(check_single_stage(ctx, stage, inner, &expected_mapping))
}

/// `model.cosmetic_copy_name`.
fn cosmetic_copy_name(glyph: &str, feature: &str) -> String {
    format!("{glyph}.{feature}")
}

/// Each cosmetic set's lookup is registered under its set alone, after every lookup another feature registers, and substitutes exactly the planned unjoined cell glyphs by same-advance copies.
fn check_cosmetic(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    gsub: &Layout,
    indices: &Indices,
) -> usize {
    let stage = "cosmetic";
    let others: Vec<u16> = indices
        .iter()
        .filter(|(tag, _)| {
            !plan
                .cosmetic_lines
                .iter()
                .any(|(feature, _)| feature == tag)
        })
        .flat_map(|(_, listed)| listed.iter().copied())
        .collect();
    let latest = others.iter().max().copied();
    let mut count = 0;
    for (feature, pairs) in &plan.cosmetic_lines {
        let index = indices.get(feature)[0];
        if let Some(latest) = latest
            && index <= latest
        {
            ctx.diverge(format!(
                "{stage}: {feature}'s lookup {index} runs before lookup {latest} of another feature, so a later lookup could read its copies"
            ));
        }
        let label = format!("cosmetic {feature}");
        if stage_lookup(ctx, &gsub.lookups, index, &label).is_none() {
            continue;
        }
        count += check_single_stage(ctx, &label, &gsub.lookups[usize::from(index)], pairs);
        let mut sorted: Vec<(Sym, Sym)> = pairs.clone();
        sorted.sort_by_key(|(source, _)| ctx.ranks[*source as usize]);
        for (source, copy) in sorted {
            let wanted = cosmetic_copy_name(ctx.name(source), feature);
            if ctx.name(copy) != wanted {
                ctx.diverge(format!(
                    "{stage}: {} is redrawn as {}, not {wanted}",
                    ctx.name(source),
                    ctx.name(copy)
                ));
            }
            let order = ctx.glyphs.order_len();
            if source as usize >= order || copy as usize >= order {
                ctx.diverge(format!(
                    "{stage}: {} or {} is missing from hmtx",
                    ctx.name(source),
                    ctx.name(copy)
                ));
            } else {
                let (source_advance, copy_advance) =
                    (font.advances[source as usize], font.advances[copy as usize]);
                if source_advance != copy_advance {
                    ctx.diverge(format!(
                        "{stage}: {} advances {copy_advance} but {} advances {source_advance}, so the set would move the letters after it",
                        ctx.name(copy),
                        ctx.name(source)
                    ));
                }
            }
        }
    }
    count
}

/// The namer dot's lookup holds the guard row, the mid-word row with its class and the lowering row the plan's stage names, in order.
fn check_namer_dot(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "namer dot";
    let Some((dot, _lowered, followers)) = plan.namer_dot_stage else {
        return Err(
            "the plan's calt stages name qs_namer_dot_word_start, but it has no namer dot stage"
                .to_owned(),
        );
    };
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    let midword = plan.has_midword(ctx);
    let expected_rows = if midword { 4 } else { 2 };
    if rows.len() != expected_rows {
        ctx.diverge(format!(
            "{stage}: {} rows, expected the guard row, {}and the lowering row",
            rows.len(),
            if midword {
                "the lowering row after a ZWNJ, the mid-word row, "
            } else {
                ""
            }
        ));
        return Ok(rows.len());
    }
    let dot_slot = ctx.singleton(dot);
    let zwnj_slot = ctx.singleton(ctx.zwnj);
    let guard = &rows[0];
    if !guard.backtrack.is_empty() {
        ctx.diverge(format!(
            "{stage}: the guard row holds only after {}, expected no backtrack",
            ctx.slots_text(&guard.backtrack)
        ));
    }
    if guard.input != [dot_slot] || guard.lookahead != [zwnj_slot] || !guard.records.is_empty() {
        ctx.diverge(format!(
            "{stage}: the guard row is {} before {} with substitutions {}, expected [{{{}}}] before [{{uni200C}}] with none",
            ctx.slots_text(&guard.input),
            ctx.slots_text(&guard.lookahead),
            records_repr(&guard.records),
            ctx.name(dot)
        ));
    }
    if midword {
        let (after_zwnj, row) = (&rows[1], &rows[2]);
        check_namer_lowering_row(
            ctx,
            stage,
            "the lowering row after a ZWNJ",
            after_zwnj,
            &[zwnj_slot],
            plan,
            lookups,
        );
        let midword = plan.namer_midword.expect("a mid-word class");
        if row.backtrack != [midword]
            || row.input != [dot_slot]
            || row.lookahead != [followers]
            || !row.records.is_empty()
        {
            ctx.diverge(format!(
                "{stage}: the mid-word row is {} backtrack glyphs and {} before a {}-glyph class with substitutions {}, expected the plan's {} mid-word glyphs and [{{{}}}] before the plan's {} followers with none",
                row.backtrack.first().map_or(0, |slot| ctx.sets.len(*slot)),
                ctx.slots_text(&row.input),
                row.lookahead.first().map_or(0, |slot| ctx.sets.len(*slot)),
                records_repr(&row.records),
                ctx.sets.len(midword),
                ctx.name(dot),
                ctx.sets.len(followers)
            ));
        }
    }
    let lower = &rows[rows.len() - 1];
    check_namer_lowering_row(ctx, stage, "the lowering row", lower, &[], plan, lookups);
    Ok(rows.len())
}

/// The namer dot's lowering row lowers the dot before exactly the plan's followers.
fn check_namer_lowering_row(
    ctx: &mut Ctx,
    stage: &str,
    label: &str,
    row: &ChainRow,
    backtrack: &[SetId],
    plan: &Plan,
    lookups: &[Lookup],
) {
    let (dot, lowered, followers) = plan.namer_dot_stage.expect("a namer dot stage");
    let dot_slot = ctx.singleton(dot);
    if row.backtrack != backtrack || row.input != [dot_slot] || row.lookahead != [followers] {
        ctx.diverge(format!(
            "{stage}: {label} is {} then {} before a {}-glyph follower class, expected {} then [{{{}}}] before the plan's {} followers",
            ctx.slots_text(&row.backtrack),
            ctx.slots_text(&row.input),
            row.lookahead.first().map_or(0, |slot| ctx.sets.len(*slot)),
            ctx.slots_text(backtrack),
            ctx.name(dot),
            ctx.sets.len(followers)
        ));
    }
    if row.records.len() != 1 || row.records[0].0 != 0 {
        ctx.diverge(format!(
            "{stage}: {label} carries substitutions {}, expected one at sequence index 0",
            records_repr(&row.records)
        ));
        return;
    }
    let target = row.records[0].1;
    let mapping = lookup_at(lookups, i64::from(target)).and_then(single_mapping);
    if mapping.as_deref() != Some(&[(dot, lowered)][..]) {
        let shown = match &mapping {
            None => "None".to_owned(),
            Some(pairs) => {
                let items: Vec<String> = pairs
                    .iter()
                    .map(|(from, to)| {
                        format!(
                            "{}: {}",
                            repr_text(ctx.name(*from)),
                            repr_text(ctx.name(*to))
                        )
                    })
                    .collect();
                format!("{{{}}}", items.join(", "))
            }
        };
        ctx.diverge(format!(
            "{stage}: {label} resolves through lookup {target} with mapping {shown}, expected {{{}: {}}}",
            repr_text(ctx.name(dot)),
            repr_text(ctx.name(lowered))
        ));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A fixture font of the readback store, unpacked.
    fn stored(digest: &str, kind: &str) -> Vec<u8> {
        let path = format!(
            "{}/tests/fixtures/readback/store/{digest}.{kind}.gz",
            env!("CARGO_MANIFEST_DIR")
        );
        crate::gzip::gunzip(&std::fs::read(&path).expect("the store holds it")).expect("gzipped")
    }

    /// A case of `tests/fixtures/readback/cases.json` by name.
    fn case(name: &str) -> Value {
        let path = format!(
            "{}/tests/fixtures/readback/cases.json",
            env!("CARGO_MANIFEST_DIR")
        );
        let cases: Value = serde_json::from_str(&std::fs::read_to_string(&path).expect("readable"))
            .expect("the cases are JSON");
        cases
            .as_array()
            .expect("a list")
            .iter()
            .find(|case| case["name"] == name)
            .cloned()
            .expect("the case")
    }

    /// Reads back `count` byte-level mutations of a case's font against its plan, and its intent when it has one, in process: truncations, bit flips, and edits of the words at the head of a table and of the table directory, each in a table drawn from the font's, or with `focus` from those tags half the time, from a fixed seed. Returns how many were refused and how many reported, each refusal a one-line message.
    fn mutate_and_read(name: &str, count: usize, focus: &[&[u8; 4]]) -> (usize, usize) {
        let held = case(name);
        let text = |key: &str| held[key].as_str().expect("a hash").to_owned();
        let font = stored(&text("font"), "otf");
        let directory = format!(
            "{}/target/test-scratch/readback-mutations/{name}",
            env!("CARGO_MANIFEST_DIR")
        );
        std::fs::create_dir_all(&directory).expect("makeable");
        let plan = format!("{directory}/plan.json");
        std::fs::write(&plan, stored(&text("plan"), "json")).expect("writable");
        let intent: Value = match held.get("intent") {
            Some(Value::String(digest)) => {
                serde_json::from_slice(&stored(digest, "json")).expect("an intent is JSON")
            }
            _ => Value::Null,
        };
        let tables: Vec<([u8; 4], usize, usize)> =
            (0..usize::from(u16::from_be_bytes([font[4], font[5]])))
                .map(|index| {
                    let record = &font[12 + 16 * index..28 + 16 * index];
                    let word = |at: usize| {
                        u32::from_be_bytes(record[at..at + 4].try_into().unwrap()) as usize
                    };
                    (record[..4].try_into().unwrap(), word(8), word(12))
                })
                .collect();
        let focused: Vec<usize> = (0..tables.len())
            .filter(|at| focus.contains(&&tables[*at].0))
            .collect();
        let mut state: u64 = 0x005E_ED0F_FACE;
        let mut next = |bound: usize| -> usize {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            (state % bound as u64) as usize
        };
        let (mut refused, mut reported) = (0, 0);
        for case in 0..count {
            let mut mutated = font.clone();
            let pick = if focused.is_empty() || next(2) == 0 {
                next(tables.len())
            } else {
                focused[next(focused.len())]
            };
            let (_, start, length) = tables[pick];
            match case % 4 {
                0 => mutated.truncate(next(font.len())),
                1 => mutated[start + next(length)] ^= 1 << next(8),
                2 => {
                    let at = start + 2 * next(length.min(256) / 2);
                    let value = [0u16, 1, 0xFFFF, 0x8000, 3][next(5)];
                    mutated[at..at + 2].copy_from_slice(&value.to_be_bytes());
                }
                _ => {
                    let at = 12 + 16 * next(tables.len()) + 4 * (2 + next(2));
                    let value = [0u32, 1, u32::MAX, font.len() as u32][next(4)];
                    mutated[at..at + 4].copy_from_slice(&value.to_be_bytes());
                }
            }
            let path = format!("{directory}/font.otf");
            std::fs::write(&path, &mutated).expect("writable");
            let request = format!("{directory}/request.json");
            std::fs::write(
                &request,
                serde_json::json!({
                    "format": REQUEST_FORMAT,
                    "font": path,
                    "bold": null,
                    "plan": plan,
                    "variation_sequences": held["variation_sequences"],
                    "coverage": null,
                    "intent": intent,
                })
                .to_string(),
            )
            .expect("writable");
            match run(&request) {
                Ok(answer) => {
                    let answer: Value = serde_json::from_str(&answer).expect("the answer is JSON");
                    assert!(answer["summary"].is_string(), "{name} case {case}");
                    reported += 1;
                }
                Err(message) => {
                    assert!(
                        !message.is_empty() && !message.contains('\n'),
                        "{name} case {case}: {message}"
                    );
                    refused += 1;
                }
            }
        }
        (refused, reported)
    }

    /// Deterministic samples of byte-level mutations read back in process: of the undispatched fixture font, which holds no GDEF, against its plan alone, and of the full one, which holds the Latin features' GDEF, against its plan and the build's intent, half its mutations in GDEF, the cmap, `hmtx` and `hhea`. They guarantee that read-back neither panics nor overflows on any of them: each is refused with a message or answered with a report. They do not bound a read's time or memory, which a watchdog outside the process must measure, and they shape nothing, so they cannot tell a report that passes a font a shaper reads otherwise from one that should pass: a campaign that compares read-back's answers with HarfBuzz's shaping over mutated fonts does that, and no test here runs one.
    #[test]
    fn mutated_fonts_are_refused_or_reported() {
        let (refused, reported) = mutate_and_read("undispatched", 400, &[]);
        assert!(
            refused > 100 && reported > 50,
            "undispatched: {refused} refused, {reported} reported"
        );
        let (refused, reported) =
            mutate_and_read("full-intent", 200, &[b"GDEF", b"cmap", b"hmtx", b"hhea"]);
        assert!(
            refused > 50 && reported > 25,
            "full-intent: {refused} refused, {reported} reported"
        );
    }

    /// Thousands separators go every three digits from the right, after any sign.
    #[test]
    fn integers_take_thousands_separators_as_python_writes_them() {
        assert_eq!(thousands(0), "0");
        assert_eq!(thousands(999), "999");
        assert_eq!(thousands(16_384), "16,384");
        assert_eq!(thousands(1_234_567_u128), "1,234,567");
        assert_eq!(thousands(-49_151), "-49,151");
    }

    /// A set interns once, sorted and without repeats, and the set operations read the sorted runs.
    #[test]
    fn sets_intern_once_and_compare_by_id() {
        let mut sets = Sets::default();
        let one = sets.intern(vec![3, 1, 3]);
        assert_eq!(sets.get(one), [1, 3]);
        assert_eq!(sets.intern(vec![1, 3]), one);
        let other = sets.intern(vec![1, 2, 3]);
        assert!(sets.subset(one, other) && !sets.subset(other, one));
        assert!(!sets.disjoint(one, other));
        assert_eq!(difference(&[1, 2, 3], &[2]), [1, 3]);
    }

    /// The plan is read strictly: an unknown field, a class index past the list and a name past U+00FF are refused.
    #[test]
    fn the_plan_reads_strictly() {
        let base = serde_json::json!({
            "format": PLAN_FORMAT,
            "classes": [["b"]],
            "gsub": {
                "rule_count": 1, "marker_glyphs": {}, "locked_glyphs": {"a.noentry": "a"},
                "named_glyphs": ["a"], "ss10_input": {}, "formation_guarded_rows": [],
                "formation_plain": [[["a", "b"], "a_b"]], "marker_lines": {"ss02": {"a": "a.ss02"}},
                "settle_rules": [["a", null, [0], "a.x", [["default", 3]]]],
                "namer_dot_stage": null, "namer_midword": [], "calt_stages": ["qs_settle"],
                "cosmetic_lines": {}
            },
            "cursive": [[0, [["a", [1, 2], null]]]],
            "kern": [["@l", ["a"], "@f", ["b"], -50]]
        });
        let mut glyphs = Glyphs::new(vec!["a".into(), "b".into()]).unwrap();
        let mut sets = Sets::default();
        let plan = decode_plan(&base.to_string(), &mut glyphs, &mut sets).unwrap();
        assert_eq!(plan.settle_rules[0].lookahead, [sets.intern(vec![1])]);
        assert_eq!(plan.cursive[0].1[0].1, (Some((1, 2)), None));
        assert_eq!(plan.kern_values(), [-50]);
        let mut broken = base.clone();
        broken["gsub"]["settle_rules"][0][2] = serde_json::json!([4]);
        assert!(
            decode_plan(&broken.to_string(), &mut glyphs, &mut sets)
                .unwrap_err()
                .contains("names class 4")
        );
        let mut broken = base.clone();
        broken["extra"] = serde_json::json!(1);
        assert!(decode_plan(&broken.to_string(), &mut glyphs, &mut sets).is_err());
        let mut broken = base;
        broken["gsub"]["named_glyphs"] = serde_json::json!(["\u{3b1}"]);
        assert!(
            decode_plan(&broken.to_string(), &mut glyphs, &mut sets)
                .unwrap_err()
                .contains("past U+00FF")
        );
    }

    /// A request whose objects hold a key twice, at any depth, is refused before its fields are read, so a later key cannot replace an earlier one: a valid `intent` followed by `"intent": null`, a second `glyphs` in `intent_sources`, and a key written twice inside the intent or inside a list's object. The same request with every key once reads.
    #[test]
    fn a_key_written_twice_anywhere_in_the_request_is_refused() {
        let head = r#"{"format": "ams-readback/2", "font": "a.otf", "bold": null, "plan": "plan.json", "variation_sequences": [], "coverage": null, "#;
        let intent = r#""intent": {"advances": {".notdef": 350}, "cmap": [[32, "space"]], "glyph_classes": {}}"#;
        let sources = r##""intent_sources": {"glyphs": [{"name": "qsPea", "bitmap": ["#"], "y_offset": 0, "advance_width": null}], "rune_codepoints": {}, "glyph_files": null, "glyph_names": "names.yaml", "root": "/checkout"}"##;
        let request = parse_request(&format!("{head}{intent}}}")).unwrap();
        assert_eq!(
            request.intent.unwrap().advances,
            [(".notdef".to_owned(), 350)]
        );
        assert!(
            parse_request(&format!("{head}{sources}}}"))
                .unwrap()
                .intent_sources
                .is_some()
        );
        for (text, key) in [
            (format!("{head}{intent}, \"intent\": null}}"), "intent"),
            (
                format!(
                    "{head}{}, \"glyphs\": []}}}}",
                    sources.strip_suffix('}').unwrap()
                ),
                "glyphs",
            ),
            (
                format!(
                    "{head}{}",
                    intent.replace("{\".notdef\": 350}", "{\".notdef\": 350, \".notdef\": 0}")
                ) + "}",
                ".notdef",
            ),
            (
                format!(
                    "{head}{}}}",
                    sources.replace("\"y_offset\": 0,", "\"y_offset\": 0, \"y_offset\": 0,")
                ),
                "y_offset",
            ),
        ] {
            let error = parse_request(&text).unwrap_err();
            assert!(
                error.starts_with(&format!(
                    "not an ams-readback/2 request: an object holds {key:?} twice"
                )),
                "{key}: {error}"
            );
        }
    }
}
