//! The `ams-spec/1` dump and the two documents beside it, byte for byte as `engine/pipeline/kernel_io.py` writes them: every dataclass field in declaration order with `None` as `null`, mappings in their order, membership sets sorted, a provenance as `[file, path]`, compact ASCII JSON.
//!
//! - [`spec_bytes`] is `kernel_io.spec_bytes`: the fields the crate processes read, without the ones `model.py` marks `KERNEL_FIELD: False`.
//! - [`kern_payload_json`] is `json.dumps(kernel_io.kern_payload(spec), separators=(",", ":"))`: `narrowed`, each rune's `KernBlock`, the kern glyphs and the kern groups.
//! - [`extras_json`] writes the rest of the non-dump fields through the same codec: each rune's `cosmetic` records, the registry's `variation_sequences` (as `[selector, VariationSelector]` pairs, since the codec has no rule for an integer-keyed mapping) and its `kern_glyphs`.
//! - [`load_document`] writes the `ams-spec-load/1` document a Python caller reads one load from: `{"format": "ams-spec-load/1", "warnings": [...], "spec": <dump>, "kern": <kern payload>, "extras": <extras>, "error": null}` for a load, and the same with the three documents null and `"error": {"kind": <class>, "message": <str(error)>, "issues": [{"file", "path", "line", "message"}, ...] or null}` for a refusal, `issues` set for a `SpecError` alone.
//!
//! Like `kernel_io._encode`, the codec refuses a value whose runtime type does not fit its declared type with the same `TypeError` text: a `pick:` value that is not a string, or a kern glyph's `y_offset` that is not an integer.

use crate::json::Writer;
use crate::load::SpecLoadError;
use crate::model::*;
use crate::ordered::OrderedMap;
use crate::pyvalue::{Int, PyErr, Value};

pub const SPEC_FORMAT: &str = "ams-spec/1";
pub const LOAD_FORMAT: &str = "ams-spec-load/1";

fn mismatch(value: &Value, declared: &str) -> PyErr {
    PyErr::type_error(format!(
        "kernel_io: a {} does not fit the declared <class '{declared}'>",
        value.type_name()
    ))
}

/// `kernel_io.spec_bytes(spec)`.
pub fn spec_bytes(spec: &ResolvedSpec) -> Result<String, PyErr> {
    let mut w = Writer::new();
    w.begin_object();
    w.key("format");
    w.str(SPEC_FORMAT);
    w.key("runes");
    w.begin_object();
    for (name, rune) in spec.runes.iter() {
        w.key(name);
        rune_json(&mut w, rune)?;
    }
    w.end_object();
    w.key("registry");
    registry_json(&mut w, &spec.registry);
    w.end_object();
    w.out.push('\n');
    Ok(w.out)
}

/// `json.dumps(kernel_io.kern_payload(spec), separators=(",", ":"))`, with a trailing newline.
pub fn kern_payload_json(spec: &ResolvedSpec) -> Result<String, PyErr> {
    let mut w = Writer::new();
    w.begin_object();
    w.key("narrowed");
    w.bool(spec.narrowed);
    w.key("runes");
    w.begin_object();
    for (name, rune) in spec.runes.iter() {
        w.key(name);
        kern_block_json(&mut w, &rune.kern);
    }
    w.end_object();
    w.key("kern_glyphs");
    w.begin_object();
    for (name, glyph) in spec.kern_glyphs.iter() {
        w.key(name);
        w.begin_object();
        w.key("name");
        w.str(&glyph.name);
        w.key("record");
        glyph_record_json(&mut w, &glyph.record)?;
        w.key("kern");
        kern_block_json(&mut w, &glyph.kern);
        w.end_object();
    }
    w.end_object();
    w.key("kern_groups");
    w.begin_object();
    for (name, group) in spec.kern_groups.iter() {
        w.key(name);
        w.begin_object();
        w.key("name");
        w.str(&group.name);
        w.key("glyphs");
        w.str_array(&group.glyphs);
        w.key("kern");
        kern_block_json(&mut w, &group.kern);
        w.end_object();
    }
    w.end_object();
    w.end_object();
    w.out.push('\n');
    Ok(w.out)
}

/// The non-dump fields the kern payload does not carry: `{"cosmetic": {rune: [CosmeticRecord, ...]}, "variation_sequences": [[selector, VariationSelector], ...], "kern_glyphs": [...]}`, with a trailing newline.
pub fn extras_json(spec: &ResolvedSpec) -> String {
    let mut w = Writer::new();
    w.begin_object();
    w.key("cosmetic");
    w.begin_object();
    for (name, rune) in spec.runes.iter() {
        w.key(name);
        w.begin_array();
        for record in &rune.cosmetic {
            w.begin_object();
            w.key("rune");
            w.str(&record.rune);
            w.key("feature");
            w.str(&record.feature);
            w.key("stance");
            w.str(&record.stance);
            w.key("bitmap");
            bitmap_json(&mut w, &record.bitmap);
            w.key("provenance");
            provenance_json(&mut w, &record.provenance);
            w.end_object();
        }
        w.end_array();
    }
    w.end_object();
    w.key("variation_sequences");
    w.begin_array();
    for (selector, sequences) in &spec.registry.variation_sequences {
        w.begin_array();
        w.int(selector);
        w.begin_object();
        w.key("fonts");
        w.str_array(&sequences.fonts);
        w.key("runes");
        str_map_json(&mut w, &sequences.runes);
        w.end_object();
        w.end_array();
    }
    w.end_array();
    w.key("kern_glyphs");
    w.str_array(&spec.registry.kern_glyphs);
    w.end_object();
    w.out.push('\n');
    w.out
}

fn str_map_json(w: &mut Writer, map: &OrderedMap<String>) {
    w.begin_object();
    for (key, value) in map.iter() {
        w.key(key);
        w.str(value);
    }
    w.end_object();
}

fn provenance_json(w: &mut Writer, provenance: &Option<Provenance>) {
    match provenance {
        None => w.null(),
        Some(provenance) => w.str_array(&[&provenance.file, &provenance.path]),
    }
}

fn int_array(w: &mut Writer, items: &[Int]) {
    w.begin_array();
    for item in items {
        w.int(item);
    }
    w.end_array();
}

fn bitmap_json(w: &mut Writer, bitmap: &Bitmap) {
    w.begin_object();
    w.key("rows");
    w.str_array(&bitmap.rows);
    w.key("y_offset");
    w.int(bitmap.y_offset);
    w.end_object();
}

fn rune_json(w: &mut Writer, rune: &Rune) -> Result<(), PyErr> {
    w.begin_object();
    w.key("name");
    w.str(&rune.name);
    w.key("codepoint");
    w.opt_int(rune.codepoint.as_ref());
    w.key("sequence");
    match &rune.sequence {
        Some(sequence) => w.str_array(sequence),
        None => w.null(),
    }
    w.key("ductus");
    str_map_json(w, &rune.ductus);
    w.key("notes");
    w.opt_str(rune.notes.as_deref());
    w.key("mono");
    match &rune.mono {
        Some(mono) => bitmap_json(w, mono),
        None => w.null(),
    }
    w.key("stances");
    w.begin_object();
    for (name, stance) in rune.stances.iter() {
        w.key(name);
        stance_json(w, stance);
    }
    w.end_object();
    w.key("policy");
    policy_json(w, &rune.policy)?;
    w.end_object();
    Ok(())
}

fn stance_json(w: &mut Writer, stance: &Stance) {
    w.begin_object();
    w.key("name");
    w.str(&stance.name);
    w.key("motion");
    w.str(&stance.motion);
    w.key("traits");
    w.str_array(&stance.traits);
    w.key("bitmap");
    bitmap_json(w, &stance.bitmap);
    w.key("bitmaps");
    w.begin_object();
    for (name, bitmap) in stance.bitmaps.iter() {
        w.key(name);
        bitmap_json(w, bitmap);
    }
    w.end_object();
    w.key("surface");
    surface_json(w, &stance.surface);
    w.end_object();
}

fn surface_json(w: &mut Writer, surface: &Surface) {
    w.begin_object();
    for (key, rows) in [("entries", &surface.entries), ("exits", &surface.exits)] {
        w.key(key);
        w.begin_object();
        for (height, row) in rows.iter() {
            w.key(height);
            row_json(w, row);
        }
        w.end_object();
    }
    w.key("pairings");
    w.begin_object();
    w.key("never");
    pairings_json(w, &surface.pairings.never);
    w.key("only");
    match &surface.pairings.only {
        Some(only) => pairings_json(w, only),
        None => w.null(),
    }
    w.end_object();
    w.key("cells");
    w.begin_array();
    for cell in &surface.cells {
        w.begin_object();
        w.key("entry");
        w.str(&cell.entry);
        w.key("exit");
        w.str(&cell.exit);
        w.key("bitmap");
        w.str(&cell.bitmap);
        w.key("entry_x");
        w.opt_int(cell.entry_x.as_ref());
        w.key("exit_x");
        w.opt_int(cell.exit_x.as_ref());
        w.key("provenance");
        provenance_json(w, &cell.provenance);
        w.end_object();
    }
    w.end_array();
    w.key("unlocks");
    w.begin_array();
    for unlock in &surface.unlocks {
        w.begin_object();
        w.key("feature");
        w.str(&unlock.feature);
        w.key("entry");
        w.opt_str(unlock.entry.as_deref());
        w.key("exit");
        w.opt_str(unlock.exit.as_deref());
        w.key("pairing");
        match &unlock.pairing {
            Some(pairing) => pairing_json(w, pairing),
            None => w.null(),
        }
        w.key("when");
        match &unlock.when {
            Some(when) => when_json(w, when),
            None => w.null(),
        }
        w.key("why");
        w.opt_str(unlock.why.as_deref());
        w.key("provenance");
        provenance_json(w, &unlock.provenance);
        w.end_object();
    }
    w.end_array();
    w.key("require");
    w.str_array(&surface.require);
    w.end_object();
}

fn pairing_json(w: &mut Writer, pairing: &Pairing) {
    w.begin_object();
    w.key("entry");
    w.str(&pairing.entry);
    w.key("exit");
    w.str(&pairing.exit);
    w.end_object();
}

fn pairings_json(w: &mut Writer, pairings: &[Pairing]) {
    w.begin_array();
    for pairing in pairings {
        pairing_json(w, pairing);
    }
    w.end_array();
}

fn row_json(w: &mut Writer, row: &SurfaceRow) {
    w.begin_object();
    w.key("height");
    w.str(&row.height);
    w.key("x");
    w.int(row.x);
    w.key("stroke");
    w.opt_str(row.stroke.as_deref());
    w.key("joined");
    w.opt_str(row.joined.as_deref());
    w.key("joined_x");
    w.opt_int(row.joined_x.as_ref());
    w.key("unjoined");
    w.opt_str(row.unjoined.as_deref());
    w.key("stub");
    match &row.stub {
        Some(stub) => {
            w.begin_object();
            w.key("cols");
            int_array(w, &stub.cols);
            w.key("inks_when");
            w.str(&stub.inks_when);
            w.end_object();
        }
        None => w.null(),
    }
    w.key("scope");
    w.begin_array();
    for condition in &row.scope {
        condition_json(w, condition);
    }
    w.end_array();
    w.key("selectable");
    w.bool(row.selectable);
    w.key("ink_y");
    w.opt_int(row.ink_y.as_ref());
    w.key("x_off_convention");
    w.bool(row.x_off_convention);
    w.key("provenance");
    provenance_json(w, &row.provenance);
    w.end_object();
}

fn condition_json(w: &mut Writer, condition: &Condition) {
    w.begin_object();
    w.key("family");
    w.str_array(&condition.family);
    w.key("klass");
    w.str_array(&condition.klass);
    w.key("stance");
    w.str_array(&condition.stance);
    w.key("joined_at");
    w.opt_str(condition.joined_at.as_deref());
    w.key("stroke");
    w.opt_str(condition.stroke.as_deref());
    w.key("is_token");
    w.opt_str(condition.is_token.as_deref());
    w.key("except_");
    w.begin_array();
    for item in &condition.except {
        condition_json(w, item);
    }
    w.end_array();
    w.key("then");
    match &condition.then {
        Some(then) => condition_json(w, then),
        None => w.null(),
    }
    w.end_object();
}

fn when_json(w: &mut Writer, when: &When) {
    w.begin_object();
    for (key, side) in [("left", &when.left), ("right", &when.right)] {
        w.key(key);
        match side {
            Some(condition) => condition_json(w, condition),
            None => w.null(),
        }
    }
    w.key("self_entry");
    w.opt_str(when.self_entry.as_deref());
    w.key("self_exit");
    w.opt_str(when.self_exit.as_deref());
    w.key("word");
    w.opt_str(when.word.as_deref());
    w.key("feature");
    w.opt_str(when.feature.as_deref());
    w.end_object();
}

fn opt_str_map(w: &mut Writer, map: &Option<OrderedMap<String>>) {
    match map {
        Some(map) => str_map_json(w, map),
        None => w.null(),
    }
}

fn policy_json(w: &mut Writer, policy: &Policy) -> Result<(), PyErr> {
    w.begin_object();
    w.key("order");
    w.str_array(&policy.order);
    for kind in ["refuse", "prefer", "extend", "contract", "resolve"] {
        w.key(kind);
        w.begin_array();
        for record in policy.records(kind) {
            record_json(w, record)?;
        }
        w.end_array();
    }
    w.key("groups");
    w.begin_object();
    for (name, members) in policy.groups.iter() {
        w.key(name);
        w.str_array(&members.iter().collect::<Vec<_>>());
    }
    w.end_object();
    w.end_object();
    Ok(())
}

fn record_json(w: &mut Writer, record: &PolicyRecord) -> Result<(), PyErr> {
    w.begin_object();
    w.key("kind");
    w.str(&record.kind);
    w.key("when");
    when_json(w, &record.when);
    w.key("id");
    w.opt_str(record.id.as_deref());
    w.key("stance");
    w.opt_str(record.stance.as_deref());
    w.key("entry");
    w.opt_str(record.entry.as_deref());
    w.key("exit");
    w.opt_str(record.exit.as_deref());
    w.key("cell");
    opt_str_map(w, &record.cell);
    w.key("over");
    opt_str_map(w, &record.over);
    w.key("mode");
    w.opt_str(record.mode.as_deref());
    w.key("by");
    w.opt_int(record.by.as_ref());
    w.key("ok");
    match &record.ok {
        Some((low, high)) => int_array(w, &[*low, *high]),
        None => w.null(),
    }
    w.key("bind");
    w.opt_str(record.bind.as_deref());
    w.key("trim");
    w.opt_int(record.trim.as_ref());
    w.key("split");
    w.null();
    w.key("against");
    match &record.against {
        Some((rune, id)) => {
            w.begin_array();
            w.str(rune);
            w.opt_str(id.as_deref());
            w.end_array();
        }
        None => w.null(),
    }
    w.key("pick");
    match &record.pick {
        Some(pick) => {
            w.begin_object();
            for (key, value) in pick {
                let Value::Str(text) = value else {
                    return Err(mismatch(value, "str"));
                };
                w.key(key);
                w.str(text);
            }
            w.end_object();
        }
        None => w.null(),
    }
    w.key("why");
    w.opt_str(record.why.as_deref());
    w.key("provenance");
    provenance_json(w, &record.provenance);
    w.end_object();
    Ok(())
}

fn registry_json(w: &mut Writer, registry: &ScriptRegistry) {
    w.begin_object();
    w.key("heights");
    w.begin_object();
    for (name, y) in registry.heights.iter() {
        w.key(name);
        w.int(y);
    }
    w.end_object();
    w.key("boundary_tokens");
    w.begin_object();
    for (name, token) in registry.boundary_tokens.iter() {
        w.key(name);
        w.begin_object();
        w.key("codepoint");
        w.int(token.codepoint);
        w.key("splits_runs");
        w.bool(token.splits_runs);
        w.end_object();
    }
    w.end_object();
    w.key("features");
    w.begin_object();
    for (tag, info) in registry.features.iter() {
        w.key(tag);
        w.begin_object();
        w.key("kind");
        w.str(&info.kind);
        w.key("description");
        w.str(&info.description);
        w.key("overlay");
        w.opt_str(info.overlay.as_deref());
        w.end_object();
    }
    w.end_object();
    w.key("interactions");
    w.begin_array();
    for group in &registry.interactions {
        w.str_array(group);
    }
    w.end_array();
    w.key("predicate_classes");
    w.begin_object();
    for (name, members) in registry.predicate_classes.iter() {
        w.key(name);
        w.str_array(&members.iter().collect::<Vec<_>>());
    }
    w.end_object();
    w.key("families");
    w.begin_object();
    for (name, info) in registry.families.iter() {
        w.key(name);
        w.begin_object();
        w.key("codepoint");
        w.opt_int(info.codepoint.as_ref());
        w.key("sequence");
        match &info.sequence {
            Some(sequence) => w.str_array(sequence),
            None => w.null(),
        }
        w.end_object();
    }
    w.end_object();
    w.end_object();
}

fn follower_json(w: &mut Writer, follower: &KernFollower) {
    w.begin_object();
    w.key("family");
    w.str_array(&follower.family);
    w.key("klass");
    w.opt_str(follower.klass.as_deref());
    w.key("stance");
    w.opt_str(follower.stance.as_deref());
    w.key("exit");
    w.opt_str(follower.exit.as_deref());
    w.key("bitmap");
    w.opt_str(follower.bitmap.as_deref());
    w.key("except_");
    w.begin_array();
    for item in &follower.except {
        follower_json(w, item);
    }
    w.end_array();
    w.key("glyph");
    w.str_array(&follower.glyph);
    w.end_object();
}

fn kern_block_json(w: &mut Writer, block: &KernBlock) {
    w.begin_object();
    w.key("records");
    w.begin_array();
    for record in &block.records {
        w.begin_object();
        w.key("rune");
        w.str(&record.rune);
        w.key("right");
        follower_json(w, &record.right);
        w.key("by");
        w.int(record.by);
        w.key("stance");
        w.opt_str(record.stance.as_deref());
        w.key("entry");
        w.opt_str(record.entry.as_deref());
        w.key("bitmap");
        w.opt_str(record.bitmap.as_deref());
        w.key("why");
        w.opt_str(record.why.as_deref());
        w.key("provenance");
        provenance_json(w, &record.provenance);
        w.end_object();
    }
    w.end_array();
    w.key("inherits");
    str_map_json(w, &block.inherits);
    w.end_object();
}

fn glyph_record_json(w: &mut Writer, record: &GlyphRecord) -> Result<(), PyErr> {
    w.begin_object();
    w.key("name");
    w.str(&record.name);
    w.key("bitmap");
    w.str_array(&record.bitmap);
    w.key("y_offset");
    match &record.y_offset {
        Value::Int(int) => w.int(int),
        other => return Err(mismatch(other, "int")),
    }
    for key in ["entry", "exit", "entry_curs_only"] {
        w.key(key);
        w.null();
    }
    w.key("advance_width");
    w.int(record.advance_width);
    w.key("exit_ink_y");
    w.null();
    w.key("convention_exempt");
    w.str_array::<&str>(&[]);
    w.key("safety_checks");
    w.begin_array();
    w.end_array();
    w.key("provenance");
    w.str(&record.provenance);
    w.end_object();
    Ok(())
}

/// The `ams-spec-load/1` document for one load's outcome and warnings, and whether the store loaded.
pub fn load_document(
    spec: &Result<ResolvedSpec, SpecLoadError>,
    warnings: &[String],
) -> (String, bool) {
    let documents = spec
        .as_ref()
        .map_err(|error| error.clone())
        .and_then(|spec| {
            let dump = spec_bytes(spec).map_err(SpecLoadError::Py)?;
            let kern = kern_payload_json(spec).map_err(SpecLoadError::Py)?;
            Ok((dump, kern, extras_json(spec)))
        });
    let mut w = Writer::new();
    w.begin_object();
    w.key("format");
    w.str(LOAD_FORMAT);
    w.key("warnings");
    w.str_array(warnings);
    let loaded = documents.is_ok();
    match documents {
        Ok((dump, kern, extras)) => {
            for (key, text) in [("spec", &dump), ("kern", &kern), ("extras", &extras)] {
                w.key(key);
                w.raw(text.trim_end_matches('\n'));
            }
            w.key("error");
            w.null();
        }
        Err(error) => {
            for key in ["spec", "kern", "extras"] {
                w.key(key);
                w.null();
            }
            w.key("error");
            w.begin_object();
            w.key("kind");
            w.str(error.kind());
            w.key("message");
            w.str(&error.to_string());
            w.key("issues");
            match &error {
                SpecLoadError::Spec(issues) => {
                    w.begin_array();
                    for issue in issues {
                        w.begin_object();
                        w.key("file");
                        w.str(&issue.file);
                        w.key("path");
                        w.str(&issue.path);
                        w.key("line");
                        w.opt_int(issue.line);
                        w.key("message");
                        w.str(&issue.message);
                        w.key("reader");
                        w.bool(issue.reader);
                        w.end_object();
                    }
                    w.end_array();
                }
                SpecLoadError::Py(_) => w.null(),
            }
            w.end_object();
        }
    }
    w.end_object();
    (w.out, loaded)
}
