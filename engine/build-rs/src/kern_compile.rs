//! The kern recompile: a font of this build, with its rune kern lookups replaced by those a new rune kern text compiles to, or a new resolution of the kern records, and every other table as its bytes stand, for a caller whose edit moved only runes' `kern:` blocks: the review app's kerning view, which shows an edit before a build makes it (a `--kern-only` build compiles whole). It is a request of `ams-build compile` ([`KERN_REQUEST_FORMAT`], the docs of [`crate::compile`] give the rest) and a library entry, [`recompile`], for a caller that holds the fonts and the text in its own process.
//!
//! # What it keeps and what it compiles
//!
//! A whole compile ([`crate::layout`]) writes the rune kern text last in the feature file, after the Latin features, the substitution text and the `curs` feature, so its lookups (one single positioning lookup a value, then the chained `kern` lookup that names them) are the GPOS lookups after the last one the `curs` feature names, the `kern` feature names them after its Latin lookups, and nothing before them names them. The recompile holds the font's GPOS to that shape and refuses any other: a font with no `curs` or `kern` feature; a lookup before the cut, or a feature but `kern`, that names a lookup after it; and a lookup after the cut that neither the `kern` feature nor a lookup it reaches names. The source may be any font of this build of that shape. It compiles the new text alone, through the same front end as a whole compile ([`crate::layout::front_end`], the refusals of [`crate::fea_guard`] among them), against the font's glyph order as its `CFF ` charset gives it: a text of glyph classes and of single, pair and chained positioning rules, in lookups and in the `kern` feature, which refuses any other statement by its line ([`crate::fea_guard::kern_alone`]): a substitution would be lost, since GSUB is kept, and so would a rule's registration under a `script` or `language` statement, since the script list is. The text may register only the `kern` feature and may not use a mark filtering set or a mark attachment class, whose numbers belong to the whole text's GDEF. Then it writes the font's GPOS, as read, with the lookups from the cut on replaced by the new ones (their nested lookup indices moved past the kept ones) and each `kern` feature record naming its kept lookups and then the new text's `kern` lookups, and the script list as it stands. GDEF and GSUB, which no kern text reaches, are kept as bytes, and so is every table but GPOS: `head` takes the checksum adjustment the new bytes call for, and `OS/2` a new `usMaxContext` when the new lookups change the longest context the tables read (the kept GSUB's longest context is read only when the old kern lookups held it). Regular and Bold carry one layout, so the GPOS is compiled once and goes into both, which must hold the same glyph order and GPOS. A kern text with no rule (no kerned pair) leaves the kept lookups alone.
//!
//! So the font it writes is the font a whole compile of the same inputs writes, as long as the font it reads is this crate's whole compile of the same inputs but the kern text: GPOS from the same text through the same compiler and serializer, the other tables untouched. `tests/compile.rs` holds the two byte for byte. Nothing here checks that the kept tables are current: the caller decides that the edit moved only kern blocks.
//!
//! # The request
//!
//! One JSON object, holding exactly these fields: `format` ([`KERN_REQUEST_FORMAT`]); `fonts`, `{"regular": {"source", "output"}, "bold": {"source", "output"} or null}`, each a font this crate compiled and the path to write its recompile at (the same path rewrites it); and `kern`, null for no kerned pair, the path of the new rune kern text ([`crate::emit`]'s `kern`), or the resolution of the kern records the text is written from, as a build writes it ([`crate::emit_gpos::kern_plan`], [`crate::emit_gpos::emit_kern`]), for a caller that holds the resolution and no text. A resolution is `{"classes", "anchors"}`: `kern-classes.json`'s document ([`crate::kern_stage`]), which gives each glyph its leading and its following side and each pair of facing sides its value in pixels (a pair it leaves out has no kern), and, for each settled cell's glyph with an anchor, `[entry, exit]`, each `[x, y]` in pixels or null, the entry live or coverage-only. A resolution whose lookup could move a join is refused with the plan's message. The fonts are written as a whole compile writes its files ([`crate::compile::write_files`]): their paths checked first (a regular file or one still to be made, no two naming one file), each written to a temporary file of its own beside its path, then all renamed over their paths once every write has succeeded, so a source rewritten in place is its old bytes or its new ones whole, and a request that fails replaces nothing unless the file system changes under the run. The answer is the compile's ([`crate::compile::answer`]), Regular first, and the feature compiler's warnings over the kern text go on stderr as a compile's do, each line counted in the kern text. With `--timings` the `[t]` lines are `compile_kern_read` (the request, the fonts and the plan and text of a resolution), `compile_kern_features` (the feature compiler over the kern text), `compile_kern_splice` (the GPOS read, spliced and serialized, and `usMaxContext`), `compile_kern_write` (the fonts' tables laid out) and `compile_total`.

use ams_kernel::hash::HashMap;
use std::collections::HashSet;
use std::time::Instant;

use read_fonts::{FontRef, TableProvider};
use serde_json::Value;
use write_fonts::FontBuilder;
use write_fonts::from_obj::ToOwnedTable;
use write_fonts::tables::gpos::{Gpos, PositionLookup};
use write_fonts::tables::gsub::Gsub;
use write_fonts::tables::layout::{
    ChainedSequenceContext, LookupFlag, SequenceContext, SequenceLookupRecord,
};
use write_fonts::types::Tag;

use crate::compile::{Font, Ran, Timings, answer, write_files};
use crate::emit_gpos::{Ends, emit_kern, kern_plan};
use crate::glyph_chain::{integer, list, mapping, object, shape};
use crate::kern_stage::{CLASSES_FORMAT, KernSides};
use crate::layout;

/// The value of a kern request's `format` key.
pub const KERN_REQUEST_FORMAT: &str = "ams-compile-kern-request/1";
const FIELDS: &[&str] = &["format", "fonts", "kern"];
const FONTS: &[&str] = &["regular", "bold"];
const PAIR: &[&str] = &["source", "output"];
const RESOLUTION: &[&str] = &["classes", "anchors"];
const CLASSES: &[&str] = &["format", "leading", "following", "values"];

/// Where a kern request's new rune kern text comes from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kern {
    /// No kerned pair.
    None,
    /// The text's path.
    Text(String),
    /// The resolution the text is written from.
    Resolution(Resolution),
}

/// A resolution of the kern records: each glyph's sides with each facing pair's value, and the settled cells' glyphs that have an anchor.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Resolution {
    pub sides: KernSides,
    pub ends: Vec<(String, Ends)>,
}

impl Resolution {
    /// The rune kern text a build writes for the resolution, or the message its plan is refused with.
    pub fn text(&self) -> Result<String, String> {
        let ends: HashMap<&str, Ends> = self
            .ends
            .iter()
            .map(|(glyph, ends)| (glyph.as_str(), *ends))
            .collect();
        Ok(emit_kern(&kern_plan(&self.sides, &ends)?))
    }
}

/// One parsed kern request: each style's source and output path, Regular first, and the kern.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernRequest {
    pub fonts: Vec<(&'static str, String, String)>,
    pub kern: Kern,
}

/// An anchor, `[x, y]` in pixels or null.
fn anchor(value: &Value, what: &str) -> Result<Option<(i64, i64)>, String> {
    if value.is_null() {
        return Ok(None);
    }
    match list(value, what)? {
        [x, y] => Ok(Some((
            integer(x, &format!("{what}[0]"))?,
            integer(y, &format!("{what}[1]"))?,
        ))),
        held => Err(format!(
            "{what} holds {} items, not an x and a y",
            held.len()
        )),
    }
}

/// The index in `sides` of the side `name` on the leading face or the following one, a new one the first time it is named.
fn side<'v>(
    sides: &mut KernSides,
    held: &mut HashMap<(bool, &'v str), usize>,
    leads: bool,
    name: &'v str,
) -> usize {
    *held.entry((leads, name)).or_insert_with(|| {
        sides.names.push(name.to_owned());
        sides.leading_face.push(leads);
        sides.names.len() - 1
    })
}

/// Parses a request's resolution. A side is named by its text on each face, so the leading and the following sides of one name are two.
fn resolution(value: &Value) -> Result<Resolution, String> {
    let top = object(value, "kern", RESOLUTION)?;
    let classes = object(&top["classes"], "kern.classes", CLASSES)?;
    if classes["format"].as_str() != Some(CLASSES_FORMAT) {
        return Err(format!(
            "kern.classes is not an {CLASSES_FORMAT} document: its format is {}",
            classes["format"]
        ));
    }
    let mut sides = KernSides::default();
    let mut held: HashMap<(bool, &str), usize> = HashMap::default();
    for (key, leads) in [("leading", true), ("following", false)] {
        let mut face = Vec::new();
        for (glyph, named) in mapping(&classes[key], &format!("kern.classes.{key}"))? {
            let named = text(named, &format!("kern.classes.{key}.{glyph}"))?;
            face.push((glyph.clone(), side(&mut sides, &mut held, leads, named)));
        }
        if leads {
            sides.leading = face;
        } else {
            sides.following = face;
        }
    }
    for (at, item) in list(&classes["values"], "kern.classes.values")?
        .iter()
        .enumerate()
    {
        let what = format!("kern.classes.values[{at}]");
        let [lead, follow, by] = list(item, &what)? else {
            return Err(format!(
                "{what} is not a leading side, a following side and a value"
            ));
        };
        let lead = side(&mut sides, &mut held, true, text(lead, &what)?);
        let follow = side(&mut sides, &mut held, false, text(follow, &what)?);
        let by = integer(by, &what)?;
        sides.pairs.push((lead, follow, by));
    }
    let mut ends = Vec::new();
    for (glyph, pair) in mapping(&top["anchors"], "kern.anchors")? {
        let what = format!("kern.anchors.{glyph}");
        let [entry, exit] = list(pair, &what)? else {
            return Err(format!("{what} is not an entry and an exit"));
        };
        ends.push((
            glyph.clone(),
            Ends {
                entry: anchor(entry, &format!("{what}[0]"))?,
                exit: anchor(exit, &format!("{what}[1]"))?,
            },
        ));
    }
    Ok(Resolution { sides, ends })
}

fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

/// Parses a kern request (the module docs' second section).
pub fn parse_request(value: &Value) -> Result<KernRequest, String> {
    let top = object(value, "the request", FIELDS)?;
    if top["format"].as_str() != Some(KERN_REQUEST_FORMAT) {
        return Err(format!(
            "not an {KERN_REQUEST_FORMAT} request: its format is {}",
            top["format"]
        ));
    }
    let fonts = object(&top["fonts"], "fonts", FONTS)?;
    let mut pairs = Vec::new();
    for style in ["regular", "bold"] {
        if style == "bold" && fonts[style].is_null() {
            continue;
        }
        let what = format!("fonts.{style}");
        let pair = object(&fonts[style], &what, PAIR)?;
        pairs.push((
            if style == "regular" {
                "Regular"
            } else {
                "Bold"
            },
            text(&pair["source"], &format!("{what}.source"))?.to_owned(),
            text(&pair["output"], &format!("{what}.output"))?.to_owned(),
        ));
    }
    if pairs.len() == 2 && pairs[0].2 == pairs[1].2 {
        return Err("fonts.regular.output and fonts.bold.output name one path".to_owned());
    }
    let kern = match &top["kern"] {
        Value::Null => Kern::None,
        Value::String(path) => Kern::Text(path.clone()),
        kern @ Value::Object(_) => Kern::Resolution(resolution(kern)?),
        kern => {
            return Err(format!(
                "kern is {}, not null, a path or a resolution",
                shape(kern)
            ));
        }
    };
    Ok(KernRequest { fonts: pairs, kern })
}

/// The lookup indices a lookup's contextual records name, an extension's among them.
fn named_lookups(lookup: &PositionLookup) -> Vec<u16> {
    use write_fonts::tables::gpos::ExtensionSubtable;
    let mut found = Vec::new();
    let mut each = |records: &[SequenceLookupRecord]| {
        found.extend(records.iter().map(|record| record.lookup_list_index));
    };
    match lookup {
        PositionLookup::Contextual(lookup) => {
            for subtable in &lookup.subtables {
                context_records(subtable, &mut each);
            }
        }
        PositionLookup::ChainContextual(lookup) => {
            for subtable in &lookup.subtables {
                chained_records(subtable, &mut each);
            }
        }
        PositionLookup::Extension(lookup) => {
            for subtable in &lookup.subtables {
                match &**subtable {
                    ExtensionSubtable::Contextual(table) => {
                        context_records(&table.extension, &mut each)
                    }
                    ExtensionSubtable::ChainContextual(table) => {
                        chained_records(&table.extension, &mut each)
                    }
                    _ => {}
                }
            }
        }
        _ => {}
    }
    found
}

fn context_records(table: &SequenceContext, each: &mut dyn FnMut(&[SequenceLookupRecord])) {
    match table {
        SequenceContext::Format1(table) => table
            .seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.seq_rules.iter())
            .for_each(|rule| each(&rule.seq_lookup_records)),
        SequenceContext::Format2(table) => table
            .class_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.class_seq_rules.iter())
            .for_each(|rule| each(&rule.seq_lookup_records)),
        SequenceContext::Format3(table) => each(&table.seq_lookup_records),
        _ => {}
    }
}

fn chained_records(table: &ChainedSequenceContext, each: &mut dyn FnMut(&[SequenceLookupRecord])) {
    match table {
        ChainedSequenceContext::Format1(table) => table
            .chained_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.chained_seq_rules.iter())
            .for_each(|rule| each(&rule.seq_lookup_records)),
        ChainedSequenceContext::Format2(table) => table
            .chained_class_seq_rule_sets
            .iter()
            .filter_map(|set| set.as_ref())
            .flat_map(|set| set.chained_class_seq_rules.iter())
            .for_each(|rule| each(&rule.seq_lookup_records)),
        ChainedSequenceContext::Format3(table) => each(&table.seq_lookup_records),
        _ => {}
    }
}

/// Moves every lookup index a lookup's contextual records name by `by`, refusing a lookup kind the kern text cannot hold.
fn shift(lookup: &mut PositionLookup, by: u16) -> Result<(), String> {
    let moved = |records: &mut Vec<SequenceLookupRecord>| {
        for record in records.iter_mut() {
            record.lookup_list_index += by;
        }
    };
    match lookup {
        PositionLookup::Single(_) | PositionLookup::Pair(_) => Ok(()),
        PositionLookup::ChainContextual(lookup) => {
            for subtable in lookup.subtables.iter_mut() {
                match &mut ***subtable {
                    ChainedSequenceContext::Format1(table) => {
                        for set in table.chained_seq_rule_sets.iter_mut() {
                            if let Some(set) = set.as_mut() {
                                for rule in set.chained_seq_rules.iter_mut() {
                                    moved(&mut rule.seq_lookup_records);
                                }
                            }
                        }
                    }
                    ChainedSequenceContext::Format2(table) => {
                        for set in table.chained_class_seq_rule_sets.iter_mut() {
                            if let Some(set) = set.as_mut() {
                                for rule in set.chained_class_seq_rules.iter_mut() {
                                    moved(&mut rule.seq_lookup_records);
                                }
                            }
                        }
                    }
                    ChainedSequenceContext::Format3(table) => moved(&mut table.seq_lookup_records),
                    _ => return Err("the kern text compiles to a chained positioning past format 3, which a kern recompile does not move".to_owned()),
                }
            }
            Ok(())
        }
        _ => Err("the kern text compiles to a lookup other than a single, pair or chained positioning, which a kern recompile does not splice".to_owned()),
    }
}

/// What a recompile made: each font's bytes, in the order given, the feature compiler's warnings, each one line, and the seconds of the feature compiler and of the splice.
pub struct Recompiled {
    pub fonts: Vec<Vec<u8>>,
    pub warnings: Vec<String>,
    pub features: f64,
    pub splice: f64,
}

/// The longest context the kept tables read but the kern lookups, from what the font says: its `usMaxContext` when the old kern lookups read less, and otherwise the kept GPOS lookups' and the GSUB's, read for the purpose.
fn kept_context(font: &FontRef, gpos: &Gpos, cut: usize, held: u16) -> Result<usize, String> {
    let lookups = &gpos.lookup_list.as_ref().expect("checked").lookups;
    let old = lookups[cut..]
        .iter()
        .map(|lookup| layout::gpos_length(lookup))
        .try_fold(0usize, |longest, length| {
            Ok::<_, String>(longest.max(length?))
        })?;
    if old < usize::from(held) {
        return Ok(usize::from(held));
    }
    let mut longest = 0usize;
    for lookup in &lookups[..cut] {
        longest = longest.max(layout::gpos_length(lookup)?);
    }
    if let Ok(gsub) = font.gsub() {
        let gsub: Gsub = gsub.to_owned_table();
        for lookup in gsub
            .lookup_list
            .as_ref()
            .map_or(&[][..], |list| &list.lookups[..])
        {
            longest = longest.max(layout::gsub_length(lookup)?);
        }
    }
    Ok(longest)
}

/// Recompiles the rune kern lookups of `sources` (Regular, then Bold if given), fonts this crate compiled, from the rune kern text `kern` (the module docs).
pub fn recompile(sources: &[&[u8]], kern: &str) -> Result<Recompiled, String> {
    let fonts: Vec<FontRef> = sources
        .iter()
        .map(|data| {
            FontRef::new(data).map_err(|error| format!("a source font does not read: {error}"))
        })
        .collect::<Result<_, _>>()?;
    let first = fonts.first().ok_or("a kern recompile takes a font")?;
    let names = crate::font_names::glyph_names(first)?;
    let gpos_tag = Tag::new(b"GPOS");
    for (at, font) in fonts.iter().enumerate().skip(1) {
        if crate::font_names::glyph_names(font)? != names
            || font
                .table_data(gpos_tag)
                .map(|data| data.as_bytes().to_vec())
                != first
                    .table_data(gpos_tag)
                    .map(|data| data.as_bytes().to_vec())
        {
            return Err(format!(
                "source font {at} does not hold the first's glyph order and GPOS, and a kern recompile splices one GPOS into every font"
            ));
        }
    }

    let start = Instant::now();
    let glyph_names: Vec<&str> = names.iter().map(String::as_str).collect();
    let mut warnings = Vec::new();
    let compiled = if kern.trim().is_empty() {
        None
    } else {
        let compilation = layout::front_end(&glyph_names, kern, true, &mut warnings)?;
        compilation.gpos
    };
    let features = start.elapsed().as_secs_f64();

    let splicing = Instant::now();
    if first.table_data(gpos_tag).is_none() {
        return Err(
            "the source font has no GPOS, whose rune kern lookups a kern recompile replaces"
                .to_owned(),
        );
    }
    let mut gpos: Gpos = first
        .gpos()
        .map_err(|error| format!("the source font's GPOS does not read: {error}"))?
        .to_owned_table();
    let kern_tag = Tag::new(b"kern");
    let curs_tag = Tag::new(b"curs");
    let curs = records(&gpos)
        .iter()
        .filter(|record| record.feature_tag == curs_tag)
        .flat_map(|record| record.feature.lookup_list_indices.iter().copied())
        .max()
        .ok_or("the source font's GPOS has no `curs` feature, after whose lookups the rune kern lookups sit")?;
    let cut = usize::from(curs) + 1;
    let list = gpos
        .lookup_list
        .as_mut()
        .ok_or("the source font's GPOS has no lookup list")?;
    if cut > list.lookups.len() {
        return Err(
            "the source font's `curs` feature names a lookup past its lookup list".to_owned(),
        );
    }
    for (index, lookup) in list.lookups[..cut].iter().enumerate() {
        if named_lookups(lookup)
            .iter()
            .any(|named| usize::from(*named) >= cut)
        {
            return Err(format!(
                "the source font's GPOS lookup {index} names a lookup after the `curs` lookups, where only the rune kern lookups sit"
            ));
        }
    }
    for record in records(&gpos) {
        if record.feature_tag != kern_tag
            && record
                .feature
                .lookup_list_indices
                .iter()
                .any(|index| usize::from(*index) >= cut)
        {
            return Err(format!(
                "the source font's `{}` feature names a lookup after the `curs` lookups, where only the rune kern lookups sit",
                record.feature_tag
            ));
        }
    }
    if !records(&gpos)
        .iter()
        .any(|record| record.feature_tag == kern_tag)
    {
        return Err(
            "the source font's GPOS has no `kern` feature for the rune kern lookups to join"
                .to_owned(),
        );
    }
    {
        let lookups = &gpos.lookup_list.as_ref().expect("checked").lookups;
        let mut reached: HashSet<usize> = records(&gpos)
            .iter()
            .filter(|record| record.feature_tag == kern_tag)
            .flat_map(|record| record.feature.lookup_list_indices.iter())
            .map(|index| usize::from(*index))
            .filter(|index| *index >= cut)
            .collect();
        let mut queue: Vec<usize> = reached.iter().copied().collect();
        while let Some(index) = queue.pop() {
            if let Some(lookup) = lookups.get(index) {
                for named in named_lookups(lookup) {
                    let named = usize::from(named);
                    if named >= cut && reached.insert(named) {
                        queue.push(named);
                    }
                }
            }
        }
        if let Some(stray) = (cut..lookups.len()).find(|index| !reached.contains(index)) {
            return Err(format!(
                "the source font's GPOS lookup {stray} sits after the `curs` lookups, where only the rune kern lookups sit, and neither the `kern` feature nor a kern lookup names it"
            ));
        }
    }
    let os2 = first
        .os2()
        .map_err(|error| format!("the source font's OS/2 does not read: {error}"))?;
    let held = os2
        .us_max_context()
        .ok_or("the source font's OS/2 has no usMaxContext")?;
    let max_context_bytes = os2.us_max_context_byte_range();
    let kept = kept_context(first, &gpos, cut, held)?;

    let mut added: Vec<PositionLookup> = Vec::new();
    let mut roots: Vec<u16> = Vec::new();
    if let Some(new) = compiled {
        for record in records(&new) {
            if record.feature_tag != kern_tag {
                return Err(format!(
                    "the kern text registers the feature `{}`, and a kern recompile splices the `kern` feature alone",
                    record.feature_tag
                ));
            }
            for index in &record.feature.lookup_list_indices {
                if !roots.contains(index) {
                    roots.push(*index);
                }
            }
        }
        if let Some(list) = new.lookup_list.into_inner() {
            for lookup in list.lookups {
                let mut lookup = lookup.into_inner();
                let flag = lookup_flag(&lookup);
                if flag.contains(LookupFlag::USE_MARK_FILTERING_SET)
                    || flag.mark_attachment_class().is_some()
                {
                    return Err("the kern text compiles to a lookup that uses a mark filtering set or a mark attachment class, which name GDEF's as the whole feature text numbers them".to_owned());
                }
                shift(&mut lookup, cut as u16)?;
                added.push(lookup);
            }
        }
    }
    let longest = added
        .iter()
        .map(layout::gpos_length)
        .try_fold(kept, |longest, length| {
            Ok::<_, String>(longest.max(length?))
        })?;
    let max_context = u16::try_from(longest)
        .map_err(|_| format!("a lookup reads a context of {longest} glyphs"))?;
    let list = gpos.lookup_list.as_mut().expect("checked");
    list.lookups.truncate(cut);
    list.lookups.extend(added.into_iter().map(Into::into));
    for record in gpos
        .feature_list
        .as_mut()
        .map_or(&mut [][..], |list| &mut list.feature_records[..])
    {
        if record.feature_tag == kern_tag {
            let indices = &mut record.feature.lookup_list_indices;
            indices.retain(|index| usize::from(*index) < cut);
            indices.extend(roots.iter().map(|root| root + cut as u16));
        }
    }
    if records(&gpos).iter().any(|record| {
        record.feature_tag == kern_tag && record.feature.lookup_list_indices.is_empty()
    }) {
        return Err("the recompile would leave the `kern` feature with no lookup, which a whole compile leaves out".to_owned());
    }
    let gpos_bytes = write_fonts::dump_table(&gpos).map_err(|error| {
        format!(
            "GPOS does not serialize: {}",
            error.to_string().replace('\n', " ")
        )
    })?;
    let splice = splicing.elapsed().as_secs_f64();

    let mut out = Vec::with_capacity(fonts.len());
    for font in &fonts {
        let mut builder = FontBuilder::new();
        for record in font.table_directory().table_records() {
            let tag = record.tag();
            let data = font
                .table_data(tag)
                .ok_or_else(|| format!("the source font's {tag} does not read"))?;
            let mut bytes = data.as_bytes().to_vec();
            if tag == gpos_tag {
                bytes = gpos_bytes.clone();
            } else if tag == Tag::new(b"OS/2") && max_context != held {
                bytes
                    .get_mut(max_context_bytes.clone())
                    .ok_or("the source font's OS/2 is too short to hold usMaxContext")?
                    .copy_from_slice(&max_context.to_be_bytes());
            }
            builder.add_raw(tag, bytes);
        }
        out.push(builder.build());
    }
    Ok(Recompiled {
        fonts: out,
        warnings,
        features,
        splice,
    })
}

/// The feature records of a GPOS, none when it has no feature list.
fn records(gpos: &Gpos) -> &[write_fonts::tables::layout::FeatureRecord] {
    gpos.feature_list
        .as_ref()
        .map_or(&[][..], |list| &list.feature_records[..])
}

fn lookup_flag(lookup: &PositionLookup) -> LookupFlag {
    match lookup {
        PositionLookup::Single(lookup) => lookup.lookup_flag,
        PositionLookup::Pair(lookup) => lookup.lookup_flag,
        PositionLookup::Cursive(lookup) => lookup.lookup_flag,
        PositionLookup::MarkToBase(lookup) => lookup.lookup_flag,
        PositionLookup::MarkToLig(lookup) => lookup.lookup_flag,
        PositionLookup::MarkToMark(lookup) => lookup.lookup_flag,
        PositionLookup::Contextual(lookup) => lookup.lookup_flag,
        PositionLookup::ChainContextual(lookup) => lookup.lookup_flag,
        PositionLookup::Extension(lookup) => lookup.lookup_flag,
    }
}

/// Runs a kern request: recompiles the fonts, writes them, and returns the answer line with the feature compiler's warnings.
pub fn run(value: &Value, timings: &mut Timings, start: Instant) -> Result<Ran, String> {
    let request = parse_request(value)?;
    let sources: Vec<Vec<u8>> = request
        .fonts
        .iter()
        .map(|(_, source, _)| std::fs::read(source).map_err(|error| format!("{source}: {error}")))
        .collect::<Result<_, _>>()?;
    let kern = match &request.kern {
        Kern::None => String::new(),
        Kern::Text(path) => {
            std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?
        }
        Kern::Resolution(resolution) => resolution.text()?,
    };
    timings.record("compile_kern_read", start);
    let views: Vec<&[u8]> = sources.iter().map(Vec::as_slice).collect();
    let recompiled = recompile(&views, &kern)?;
    timings.push("compile_kern_features", recompiled.features);
    timings.push("compile_kern_splice", recompiled.splice);
    let writing = Instant::now();
    let mut fonts = Vec::with_capacity(recompiled.fonts.len());
    for ((style, _, output), bytes) in request.fonts.iter().zip(recompiled.fonts) {
        let font = FontRef::new(&bytes).map_err(|error| error.to_string())?;
        let glyphs = font
            .maxp()
            .map(|maxp| usize::from(maxp.num_glyphs()))
            .unwrap_or(0);
        let tables = font
            .table_directory()
            .table_records()
            .iter()
            .map(|record| (record.tag(), record.length() as usize))
            .collect::<Vec<_>>();
        let mut ordered = tables.clone();
        ordered.sort_by_key(|(tag, _)| {
            font.table_directory()
                .table_records()
                .iter()
                .find(|record| record.tag() == *tag)
                .map_or(0, |record| record.offset())
        });
        fonts.push(Font {
            style,
            path: output.clone(),
            bytes,
            glyphs,
            tables: ordered,
        });
    }
    let files: Vec<(&str, &[u8])> = fonts
        .iter()
        .map(|font| (font.path.as_str(), font.bytes.as_slice()))
        .collect();
    write_files(&files)?;
    timings.record("compile_kern_write", writing);
    timings.record("compile_total", start);
    Ok(Ran {
        answer: answer(&fonts),
        warnings: recompiled.warnings,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::assembly::{RuneGlyph, Variant, assemble};
    use crate::font_data::parse_glyph_names;
    use crate::font_tables::{FontSpec, write_font};

    const LATIN: &str = "feature kern {\n    pos qsTea qsPea -20;\n} kern;";
    const CURSIVE: &str = "feature curs {\n    lookup qs_curs_0 {\n        pos cursive qsPea <anchor NULL> <anchor 150 0>;\n        pos cursive qsTea <anchor 0 0> <anchor NULL>;\n    } qs_curs_0;\n} curs;\n";
    const KERN: &str = "lookup qs_kern_value_m50 {\n    pos qsPea -50;\n} qs_kern_value_m50;\nlookup qs_kern {\n    pos qsPea' lookup qs_kern_value_m50 qsOy;\n    pos qsPea' lookup qs_kern_value_m50 uni200C qsOy;\n} qs_kern;\nfeature kern {\n    lookup qs_kern;\n} kern;\n";
    /// Another kern text: a value moved, a pair added, and no rule across a ZWNJ, so its longest context is two glyphs where `KERN`'s is three.
    const EDITED: &str = "lookup qs_kern_value_m100 {\n    pos qsPea -100;\n} qs_kern_value_m100;\nlookup qs_kern_value_m50 {\n    pos qsTea -50;\n} qs_kern_value_m50;\nlookup qs_kern {\n    pos qsPea' lookup qs_kern_value_m100 qsOy;\n    pos qsTea' lookup qs_kern_value_m50 qsOy;\n} qs_kern;\nfeature kern {\n    lookup qs_kern;\n} kern;\n";

    /// Regular and Bold of three runes, their layout compiled whole from `text`, as [`crate::compile`] compiles one.
    fn fonts(text: &str) -> Vec<Vec<u8>> {
        let runes: Vec<RuneGlyph> = [("qsPea", "#  "), ("qsTea", "###"), ("qsOy", "# #")]
            .into_iter()
            .map(|(name, row)| RuneGlyph {
                name: name.to_owned(),
                bitmap: vec![row.to_owned(); 6],
                y_offset: 0,
                advance_width: None,
            })
            .collect();
        let names =
            parse_glyph_names("space: 0x20\nqsPea: 0xE650\nqsTea: 0xE652\nqsOy: 0xE679\n").unwrap();
        let regular = assemble(Variant::Senior, &runes, None, &names, false, None).unwrap();
        let order: Vec<&str> = regular
            .glyphs
            .iter()
            .map(|glyph| glyph.name.as_str())
            .collect();
        let layout = layout::compile(&order, text).unwrap().layout;
        [false, true]
            .into_iter()
            .map(|bold| {
                let assembled =
                    assemble(Variant::Senior, &runes, None, &names, bold, None).unwrap();
                write_font(&FontSpec {
                    variant: Variant::Senior,
                    bold,
                    assembled: &assembled,
                    variation_sequences: &[],
                    layout: &layout,
                })
                .unwrap()
                .bytes
            })
            .collect()
    }

    fn whole(kern: &str) -> Vec<Vec<u8>> {
        fonts(&format!("{LATIN}\n\n{CURSIVE}\n{kern}"))
    }

    fn recompiled(sources: &[Vec<u8>], kern: &str) -> Result<Vec<Vec<u8>>, String> {
        let views: Vec<&[u8]> = sources.iter().map(Vec::as_slice).collect();
        recompile(&views, kern).map(|done| done.fonts)
    }

    fn max_context(font: &[u8]) -> u16 {
        FontRef::new(font)
            .unwrap()
            .os2()
            .unwrap()
            .us_max_context()
            .unwrap()
    }

    /// A recompile writes the fonts a whole compile of the new kern text writes, byte for byte: with the same text, the fonts it read; with another, the other's, `usMaxContext` falling from three to two with the rule across a ZWNJ gone; and with none, the fonts with the Latin kern lookup alone.
    #[test]
    fn a_recompile_writes_the_whole_compile_s_fonts() {
        let base = whole(KERN);
        assert_eq!(recompiled(&base, KERN).unwrap(), base);
        let edited = whole(EDITED);
        assert_eq!(max_context(&base[0]), 3);
        assert_eq!(max_context(&edited[0]), 2);
        assert_eq!(recompiled(&base, EDITED).unwrap(), edited);
        assert_eq!(recompiled(&edited, KERN).unwrap(), base);
        assert_eq!(recompiled(&base, "").unwrap(), whole(""));
        assert_eq!(recompiled(&base[..1], EDITED).unwrap(), edited[..1]);
        let tables = |font: &[u8]| -> Vec<(Tag, Vec<u8>)> {
            let font = FontRef::new(font).unwrap();
            font.table_directory()
                .table_records()
                .iter()
                .filter(|record| {
                    !matches!(&record.tag().to_be_bytes(), b"GPOS" | b"head" | b"OS/2")
                })
                .map(|record| {
                    (
                        record.tag(),
                        font.table_data(record.tag()).unwrap().as_bytes().to_vec(),
                    )
                })
                .collect()
        };
        assert_eq!(
            tables(&recompiled(&base, EDITED).unwrap()[0]),
            tables(&base[0])
        );
    }

    /// What the recompile does not splice is refused, each on one line.
    #[test]
    fn what_a_recompile_cannot_splice_is_refused() {
        let base = whole(KERN);
        let refused = |sources: &[Vec<u8>], kern: &str| recompiled(sources, kern).unwrap_err();
        assert_eq!(
            refused(&fonts(&format!("{LATIN}\n\n{KERN}")), KERN),
            "the source font's GPOS has no `curs` feature, after whose lookups the rune kern lookups sit"
        );
        assert_eq!(
            refused(&[base[0].clone(), whole(EDITED)[1].clone()], KERN),
            "source font 1 does not hold the first's glyph order and GPOS, and a kern recompile splices one GPOS into every font"
        );
        assert_eq!(
            refused(&base, "feature dist {\n    pos qsPea 10;\n} dist;\n"),
            "the kern text registers the feature `dist`, and a kern recompile splices the `kern` feature alone"
        );
        assert_eq!(
            refused(
                &base,
                "@marks = [qsOy];\nlookup qs_kern {\n    lookupflag UseMarkFilteringSet @marks;\n    pos qsPea qsTea -10;\n} qs_kern;\nfeature kern {\n    lookup qs_kern;\n} kern;\n"
            ),
            "the kern text compiles to a lookup that uses a mark filtering set or a mark attachment class, which name GDEF's as the whole feature text numbers them"
        );
        // A statement the splice would lose: its substitution, or its script and language.
        for (fea, line) in [
            (
                "feature ss01 {\n    sub qsPea by qsTea;\n} ss01;\n",
                "line 2, column 5 (`sub qsPea by qsTea;`)",
            ),
            (
                "feature kern {\n    script latn;\n    pos qsPea qsOy -50;\n} kern;\n",
                "line 2, column 5 (`script latn;`)",
            ),
            (
                "feature kern {\n    language TRK;\n    pos qsPea qsOy -50;\n} kern;\n",
                "line 2, column 5 (`language TRK;`)",
            ),
            (
                "languagesystem latn dflt;\nfeature kern {\n    pos qsPea qsOy -50;\n} kern;\n",
                "line 1, column 1 (`languagesystem latn dflt;`)",
            ),
            (
                "lookup x {\n    pos cursive qsPea <anchor NULL> <anchor 0 0>;\n} x;\n",
                "line 2, column 5 (`pos cursive qsPea <anchor NULL> <anchor 0 0>;`)",
            ),
        ] {
            assert_eq!(
                refused(&base, fea),
                format!(
                    "the feature text does not compile: {line}: a rune kern text holds glyph classes, and lookups of single, pair and chained positioning rules in the `kern` feature, and a kern recompile would leave this statement out of the font"
                )
            );
        }
        assert_eq!(
            refused(&base, "feature kern {\n    pos qsPea zed -10;\n} kern;\n"),
            "the feature text does not validate: line 2, column 15, at `zed` (`pos qsPea zed -10;`): glyph not in font"
        );
        assert_eq!(
            refused(&fonts(&format!("{CURSIVE}\n{KERN}")), ""),
            "the recompile would leave the `kern` feature with no lookup, which a whole compile leaves out"
        );
        assert_eq!(
            refused(
                &fonts(&format!(
                    "{LATIN}\n\n{CURSIVE}\nlookup stray {{\n    pos qsOy 7;\n}} stray;\n{KERN}"
                )),
                EDITED
            ),
            "the source font's GPOS lookup 2 sits after the `curs` lookups, where only the rune kern lookups sit, and neither the `kern` feature nor a kern lookup names it"
        );
    }

    /// The feature compiler's warnings over the kern text come back with the fonts, as a whole compile's do.
    #[test]
    fn a_recompile_returns_the_feature_compiler_s_warnings() {
        let base = whole(KERN);
        let views: Vec<&[u8]> = base.iter().map(Vec::as_slice).collect();
        let warned = recompile(
            &views,
            "@R = [qsTea];\n@R = [qsOy];\nfeature kern {\n    pos qsPea @R -50;\n} kern;\n",
        )
        .unwrap();
        assert_eq!(
            warned.warnings,
            ["line 2, column 1, at `@R` (`@R = [qsOy];`): duplicate glyph class definition"]
        );
        assert!(recompile(&views, KERN).unwrap().warnings.is_empty());
    }

    fn request(kern: Value) -> Value {
        serde_json::json!({
            "format": KERN_REQUEST_FORMAT,
            "fonts": {"regular": {"source": "R.otf", "output": "r.otf"}, "bold": null},
            "kern": kern,
        })
    }

    #[test]
    fn a_kern_request_names_its_fonts_and_its_text() {
        let parsed = parse_request(&request("kern.fea".into())).unwrap();
        assert_eq!(
            parsed,
            KernRequest {
                fonts: vec![("Regular", "R.otf".to_owned(), "r.otf".to_owned())],
                kern: Kern::Text("kern.fea".to_owned()),
            }
        );
        assert_eq!(
            parse_request(&request(Value::Null)).unwrap().kern,
            Kern::None
        );
        assert_eq!(
            parse_request(&request(7.into())).unwrap_err(),
            "kern is a number, not null, a path or a resolution"
        );
        let mut one_path = request(Value::Null);
        one_path["fonts"]["bold"] = serde_json::json!({"source": "B.otf", "output": "r.otf"});
        assert_eq!(
            parse_request(&one_path).unwrap_err(),
            "fonts.regular.output and fonts.bold.output name one path"
        );
        let mut none = request(Value::Null);
        none["fonts"]["regular"] = Value::Null;
        assert!(
            parse_request(&none)
                .unwrap_err()
                .starts_with("fonts.regular is")
        );
    }

    /// A resolution of ·Pea before ·Oy by one pixel less and ·Tea by nothing, `qsPea` a side on both faces, and no anchor.
    fn kerned() -> Value {
        serde_json::json!({
            "classes": {
                "format": CLASSES_FORMAT,
                "leading": {"qsPea": "qsPea", "qsTea": "qsTea"},
                "following": {"qsOy": "qsOy", "qsPea": "qsPea"},
                "values": [["qsPea", "qsOy", -1], ["qsTea", "qsOy", 0]],
            },
            "anchors": {},
        })
    }

    fn text_of(kern: Value) -> Result<String, String> {
        match parse_request(&request(kern))?.kern {
            Kern::Resolution(resolution) => resolution.text(),
            other => panic!("{other:?} is no resolution"),
        }
    }

    /// The text a resolution gives is the one the build's own planner and writer give the same sides, a side of one name on each face two sides, and a recompile takes it.
    #[test]
    fn a_resolution_gives_the_text_a_build_writes() {
        let sides = KernSides {
            names: ["qsPea", "qsTea", "qsOy", "qsPea"]
                .map(str::to_owned)
                .to_vec(),
            leading_face: vec![true, true, false, false],
            leading: vec![("qsPea".to_owned(), 0), ("qsTea".to_owned(), 1)],
            following: vec![("qsOy".to_owned(), 2), ("qsPea".to_owned(), 3)],
            pairs: vec![(0, 2, -1), (1, 2, 0)],
        };
        let built = emit_kern(&kern_plan(&sides, &HashMap::default()).unwrap());
        let text = text_of(kerned()).unwrap();
        assert_eq!(text, built);
        assert!(text.contains("pos [qsPea] <0 0 -50 0>;"), "{text}");
        assert_eq!(recompiled(&whole(KERN), &text).unwrap(), whole(&text));
        let mut nothing = kerned();
        nothing["classes"]["values"] = serde_json::json!([]);
        assert_eq!(text_of(nothing).unwrap(), "");
    }

    /// A resolution whose lookup could move a join is refused with the plan's message, and an anchor on a glyph no kerned pair meets that way is let be.
    #[test]
    fn a_resolution_that_could_move_a_join_is_refused() {
        let anchored = |glyph: &str, ends: Value| {
            let mut kern = kerned();
            kern["anchors"][glyph] = ends;
            text_of(kern)
        };
        assert!(
            anchored("qsOy", serde_json::json!([[0, 5], null]))
                .unwrap_err()
                .starts_with("qsOy carries a cursive entry anchor at (0, 5) but follows")
        );
        assert!(
            anchored("qsPea", serde_json::json!([null, [3, 0]]))
                .unwrap_err()
                .starts_with("qsPea exits at (3, 0) but a kern record adjusts it")
        );
        for (glyph, ends) in [
            ("qsOy", serde_json::json!([null, [3, 0]])),
            ("qsPea", serde_json::json!([[0, 5], null])),
            ("qsTea", serde_json::json!([[0, 5], [3, 0]])),
        ] {
            assert_eq!(anchored(glyph, ends), text_of(kerned()), "{glyph}");
        }
    }

    #[test]
    fn a_resolution_out_of_shape_is_refused() {
        type Edit = fn(&mut Value);
        let cases: [(Edit, &str); 7] = [
            (
                |kern| kern["classes"]["format"] = "ams-kern-classes/1".into(),
                "kern.classes is not an ams-kern-classes/2 document: its format is \"ams-kern-classes/1\"",
            ),
            (|kern| kern["extra"] = Value::Null, "kern holds the fields"),
            (
                |kern| kern["classes"]["leading"]["qsPea"] = 1.into(),
                "kern.classes.leading.qsPea is a number",
            ),
            (
                |kern| kern["classes"]["values"][0] = serde_json::json!(["qsPea", "qsOy"]),
                "kern.classes.values[0] is not a leading side, a following side and a value",
            ),
            (
                |kern| kern["classes"]["values"][1][2] = 0.5.into(),
                "kern.classes.values[1]",
            ),
            (
                |kern| kern["anchors"]["qsPea"] = serde_json::json!([null]),
                "kern.anchors.qsPea is not an entry and an exit",
            ),
            (
                |kern| kern["anchors"]["qsPea"] = serde_json::json!([[1], null]),
                "kern.anchors.qsPea[0] holds 1 items, not an x and a y",
            ),
        ];
        for (edit, message) in cases {
            let mut kern = kerned();
            edit(&mut kern);
            let refusal = text_of(kern).unwrap_err();
            assert!(refusal.starts_with(message), "{refusal}");
        }
    }
}
