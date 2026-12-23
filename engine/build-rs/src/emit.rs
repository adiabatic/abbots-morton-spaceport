//! The emission, the glyph chain's second half up to the compile, which every build and `--kern-only` pass asks for (`engine/pipeline/after_tables_exec.py` writes the request): the GSUB text and its plan ([`crate::emit_gsub`]), the `curs` feature and the kern lookup ([`crate::emit_gpos`]), the behavior classes, and the shipped settlement order with each configuration's label context, over the tables the chain reads and the glyphs it mints. A request asks for it with its `emit` field ([`crate::glyph_chain`]).
//!
//! # The request's `emit`
//!
//! `null`, or absent, for no emission; otherwise an object holding exactly these fields:
//!
//! - `midword`: the glyphs after which a `·` is a mid-word middot and keeps its height, each a glyph name of printable ASCII with no space, quotation mark or backslash; or null for the ones the glyph files of the request's `compile` give ([`crate::junior::midword_glyphs`]: every glyph whose code point is an ASCII or Latin letter or digit), which a build sends.
//! - `outputs`: `{"substitution", "cursive", "kern", "behavior_classes", "emitted_order", "plan"}` ([`EMITTED`]), each the path to write that text at, or null to write none; no two outputs of the request, the chain's among them, name one path. A build names `behavior_classes.json`'s place beside the font, and for each text it holds in memory a pipe it hands the binary (`/dev/fd/<number>`), which the chain's writer writes as it is ([`crate::glyph_chain`]).
//! - `answered`: the texts the answer carries instead, a list of [`EMITTED`] names in that order, each at most once and none an output names a path for.
//! - `contexts`: whether the answer carries each table's shipped-order context.
//!
//! and `ships` beside them or not: `"every-set"` for the rules of the table of that name, which the request's `tables` must then list, in place of the fold of the configurations' tables; null or absent for the fold, whose request lists no such table. The other tables a request lists beside `every-set` give the emission their contexts alone. No build sends the field.
//!
//! # The texts
//!
//! - `substitution`: the GSUB feature text, `emit_gsub.GsubPlan.fea_text`.
//! - `cursive`: the `curs` feature, `emit_gpos.emit_curs`.
//! - `kern`: the kern lookup, `emit_gpos.emit_kern`, empty when no facing pair has a value other than 0. The rune feature text ([`crate::compile::Quikscript::text`]) is the substitution, a newline, the cursive text, and when the kern text is not empty a newline and it; the `.fea` sidecar a build writes beside Senior (`Senior.fea`) is the Latin features, a blank line, that text and a newline.
//! - `behavior_classes`: `behavior_classes.json`, `{"format": "ams-behavior-classes/1", "classes": [token, …]}` indented by two spaces with a trailing newline, the tokens [`emit_gsub::behavior_classes`] gives and, when the kern lookup has a rule, [`emit_gpos::KERN_BEHAVIOR_CLASSES`], sorted.
//! - `emitted_order`: the shipped settlement order ([`emit_gsub::emitted_order_tsv`]), which a build's walks hand `replay-emitted` ([`crate::table_gates`]).
//! - `plan`: what read-back checks the compiled font against ([`PLAN_FORMAT`]), one line of compact JSON with a trailing newline, as the next section says.
//!
//! # The plan
//!
//! `{"format": "ams-emit-plan/1", "classes", "gsub", "cursive", "kern"}`, every mapping in key order and every glyph set a sorted list:
//!
//! - `classes`: each distinct glyph set a settlement row names, its backtrack's and its lookahead slots', in the order the rows first name them; a row names a set by its position here.
//! - `gsub`, the fields of `emit_gsub.GsubPlan` but the feature text and its class definitions: `rule_count`; `marker_glyphs` (`{marker copy: rune}`); `locked_glyphs` (`{lock output: lock input}`); `named_glyphs` (a set); `ss10_input` (`{cmap glyph: ss10 copy}`); `formation_guarded_rows` (`[[sequence], [lookahead set, …], ligature or null]` in emitted order); `formation_plain` (`[[components], ligature]` in emitted order); `marker_lines` (`{set: {source: target}}`); `settle_rules` (`[input, backtrack class or null, [lookahead class, …], outcome, [[configuration, rule index], …]]` in shipped order, the lookahead slots that are not empty in slot order, each row's sources in fold order); `namer_dot_stage` (`[dot, lowered, followers]` or null); `namer_midword` (a set); `calt_stages` (lookup names in `calt` order); `cosmetic_lines` (`{set: {cell glyph: copy}}`).
//! - `cursive`: `emit_gpos.cursive_registrations`, `[[y, [[glyph, entry, exit], …]], …]` with the heights ascending and each height's glyphs in name order, each anchor `[x, y]` in font units or null.
//! - `kern`: `emit_gpos.KernPlan.rules`, `[[lead class, [glyph, …], follow class, [glyph, …], value], …]` in emission order.
//!
//! # The answer's `emission`
//!
//! After the chain's fields, `"emission"` holds either `{"refused": [error, message]}`, where `error` is `EmitError` or `KernPlanError` and `message` that Python exception's text, with no emission output written, or `{"gsub_rule_count", "kern_rules", "texts", "contexts"}`: the settlement row count and the kern rule count `pipeline_summary.json` records, the texts `answered` names (`{name: text}` in its order), and, when the request asks for them, each configuration's context ([`emit_gsub::emitted_context_tsv`]) in table order, `{}` otherwise. A refusal comes in this order: the kern lookup's plan first, then the GSUB emission, then its behavior classes. The chain's own files are written either way.

use std::fmt::Write as _;

use ams_kernel::hash::HashMap;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_input::GlyphRecord;
use serde_json::Value;

use crate::emit_gpos::{self, Anchor, KernRule, Registrations};
use crate::emit_gsub::{self, ConfigTable, Failure, Fold, GsubPlan, Rules};
use crate::glyph_chain::{list, name, object, strings};
use crate::kern_stage::KernSides;
use crate::markers::{EVERY_SET, Markers};
use crate::mint::Minted;
use crate::pyjson::{Json, indented, push_compact, push_string};
use crate::tables::{Labels, Shipping, admissible_label};
use crate::view::{Cell, View};

/// The texts the emission writes or answers, in the order `outputs` and `answered` list them.
pub const EMITTED: [&str; 6] = [
    "substitution",
    "cursive",
    "kern",
    "behavior_classes",
    "emitted_order",
    "plan",
];
/// The plan's `format`.
pub const PLAN_FORMAT: &str = "ams-emit-plan/1";
/// The texts the rune feature text is made of, in the order it joins them.
const RUNE_PARTS: [&str; 3] = ["substitution", "cursive", "kern"];
const EMIT_FIELDS: &[&str] = &["midword", "outputs", "answered", "contexts"];
/// The field a request holds beside [`EMIT_FIELDS`] or not.
const SHIPS: &str = "ships";

/// One parsed `emit`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct EmitRequest {
    /// The mid-word glyphs, or `None` for those the compile's glyph files give.
    pub midword: Option<Vec<String>>,
    /// Each of [`EMITTED`] with the path to write it at, in that order.
    pub outputs: Vec<(&'static str, Option<String>)>,
    pub answered: Vec<String>,
    pub contexts: bool,
    /// Whether the table `every-set` ships, in place of the fold of the configurations' tables.
    pub every_set: bool,
}

/// Reads the request's `emit`, as the module docstring says. `taken` holds the paths the chain's own outputs name, each with its field.
pub fn parse_request(
    value: &Value,
    taken: &[(&str, Option<&str>)],
) -> Result<Option<EmitRequest>, String> {
    if value.is_null() {
        return Ok(None);
    }
    let mut held = EMIT_FIELDS.to_vec();
    held.extend(value.get(SHIPS).map(|_| SHIPS));
    let fields = object(value, "emit", &held)?;
    let midword = match &fields["midword"] {
        Value::Null => None,
        listed => {
            let mut midword = Vec::new();
            for (at, glyph) in list(listed, "emit.midword")?.iter().enumerate() {
                let glyph = name(glyph, &format!("emit.midword[{at}]"))?;
                if !admissible_label(&glyph) {
                    return Err(format!(
                        "emit.midword[{at}] is {glyph:?}, which is no glyph name: a glyph name is printable ASCII with no space, quotation mark or backslash"
                    ));
                }
                midword.push(glyph);
            }
            Some(midword)
        }
    };
    let outputs_value = object(&fields["outputs"], "emit.outputs", &EMITTED)?;
    let mut outputs = Vec::with_capacity(EMITTED.len());
    let mut named: Vec<(String, String)> = taken
        .iter()
        .filter_map(|(field, path)| path.map(|path| (format!("outputs.{field}"), path.to_owned())))
        .collect();
    for field in EMITTED {
        let path = match &outputs_value[field] {
            Value::Null => None,
            other => Some(name(other, &format!("emit.outputs.{field}"))?),
        };
        if let Some(path) = &path {
            if let Some((earlier, _)) = named.iter().find(|(_, held)| held == path) {
                return Err(format!(
                    "emit.outputs.{field} names the path {earlier} names, {path}"
                ));
            }
            named.push((format!("emit.outputs.{field}"), path.clone()));
        }
        outputs.push((field, path));
    }
    let answered = strings(&fields["answered"], "emit.answered")?;
    let mut order = EMITTED.iter();
    for (at, text) in answered.iter().enumerate() {
        if !order.any(|known| known == text) {
            return Err(format!(
                "emit.answered[{at}] is {text:?}, where emit.answered lists {EMITTED:?} in that order, each at most once"
            ));
        }
        if outputs
            .iter()
            .any(|(field, path)| field == text && path.is_some())
        {
            return Err(format!(
                "emit.answered[{at}] asks for {text} in the answer, and emit.outputs.{text} names a path for it"
            ));
        }
    }
    let contexts = fields["contexts"].as_bool().ok_or_else(|| {
        format!(
            "emit.contexts is {}, not a boolean",
            crate::glyph_chain::shape(&fields["contexts"])
        )
    })?;
    let every_set = match fields.get(SHIPS) {
        None | Some(Value::Null) => false,
        Some(Value::String(table)) if table == EVERY_SET => true,
        Some(other) => {
            return Err(format!(
                "emit.ships is {other}, where it is {EVERY_SET:?} for the table of that name or null for the fold of the configurations' tables"
            ));
        }
    };
    Ok(Some(EmitRequest {
        midword,
        outputs,
        answered,
        contexts,
        every_set,
    }))
}

/// What the emission comes to: a refusal with the Python exception's name and message, or what it emitted.
pub enum Emission {
    Refused(&'static str, String),
    Emitted(Box<Emitted>),
}

/// What the emission emitted: the files to write, the answered texts, the contexts asked for, the two counts, and, when the chain compiles the font in the same process, the rune feature text's three parts in memory.
pub struct Emitted {
    pub files: Vec<(String, String)>,
    pub answered: Vec<(String, String)>,
    pub contexts: Vec<(String, String)>,
    pub gsub_rule_count: usize,
    pub kern_rules: usize,
    pub rune: Option<RuneText>,
    /// The table [`EVERY_SET`]'s name when its rules are the ones emitted, or `None` for the fold of the configurations' tables: read off the rules that went out, not off the request.
    pub ships: Option<&'static str>,
}

/// The rune feature text's three parts, as the emission writes them ([`crate::compile::Quikscript::Rune`] takes them).
pub struct RuneText {
    pub substitution: String,
    pub cursive: String,
    pub kern: String,
}

/// What the emission reads besides the spec and the request.
pub struct Inputs<'a> {
    /// Each configuration's name and what the emission reads of its head, in table order.
    pub tables: &'a [(String, Shipping)],
    pub minted: &'a Minted,
    pub sides: &'a KernSides,
    /// The mid-word glyphs: the request's, or the glyph files' when it names none.
    pub midword: &'a [String],
    /// Whether to keep the rune feature text's three parts in memory ([`Emitted::rune`]) for the compile.
    pub keep_rune: bool,
}

/// Runs the emission, as the module docstring says. A guard that cannot answer is an error of the run.
pub fn run(
    view: View<'_>,
    index: &SpecIndex,
    labels: &mut Labels,
    request: &EmitRequest,
    inputs: &Inputs<'_>,
) -> Result<Emission, String> {
    let minted = inputs.minted;
    let kern_rules = match emit_gpos::kern_plan(inputs.sides, &emit_gpos::ends(&minted.cells)) {
        Ok(rules) => rules,
        Err(message) => return Ok(Emission::Refused("KernPlanError", message)),
    };
    let tables: Vec<ConfigTable<'_>> = inputs
        .tables
        .iter()
        .map(|(config, shipping)| ConfigTable { config, shipping })
        .collect();
    let rules = if request.every_set {
        let table = tables.iter().find(|table| table.config == EVERY_SET);
        Rules::EverySet(table.ok_or_else(|| {
            format!("emit.ships names the table {EVERY_SET}, and the request's tables list none")
        })?)
    } else {
        Rules::Folded(&tables)
    };
    let shipped = rules.tables();
    let ships = match shipped {
        [only] if only.config == EVERY_SET => Some(EVERY_SET),
        _ => None,
    };
    let markers = Markers::new(view);
    let (mut plan, fold) = match emit_gsub::emit(
        view,
        index,
        labels,
        &emit_gsub::Inputs {
            rules,
            minted,
            midword: inputs.midword,
            markers: &markers,
        },
    ) {
        Ok(emitted) => emitted,
        Err(Failure::Emit(message)) => return Ok(Emission::Refused("EmitError", message)),
        Err(Failure::Run(message)) => return Err(message),
    };
    let mut classes = match emit_gsub::behavior_classes(labels, &plan, &fold) {
        Ok(classes) => classes,
        Err(message) => return Ok(Emission::Refused("EmitError", message)),
    };
    if !kern_rules.is_empty() {
        classes.extend(
            emit_gpos::KERN_BEHAVIOR_CLASSES
                .iter()
                .map(|token| (*token).to_owned()),
        );
        classes.sort_unstable();
        classes.dedup();
    }
    let handed = |field: &str| {
        request
            .outputs
            .iter()
            .any(|(held, path)| *held == field && path.is_some())
            || request.answered.iter().any(|held| held == field)
    };
    let kept = |field: &str| inputs.keep_rune && RUNE_PARTS.contains(&field);
    let wanted = |field: &str| handed(field) || kept(field);
    let registrations = if wanted("cursive") || wanted("plan") {
        match emit_gpos::cursive_registrations(view, &curs_glyphs(minted)) {
            Ok(registrations) => Some(registrations),
            Err(message) => return Ok(Emission::Refused("EmitError", message)),
        }
    } else {
        None
    };
    let gsub_rule_count = plan.rule_count;
    let kern_count = kern_rules.len();
    let mut substitution = Some(std::mem::take(&mut plan.fea));
    let mut texts: Vec<(&'static str, String)> = Vec::new();
    for field in EMITTED {
        if !wanted(field) {
            continue;
        }
        let text = match field {
            "substitution" => substitution.take().expect("the feature text is taken once"),
            "cursive" => {
                emit_gpos::emit_curs(registrations.as_ref().expect("made for the cursive text"))
            }
            "kern" => emit_gpos::emit_kern(&kern_rules),
            "behavior_classes" => behavior_text(&classes),
            "emitted_order" => emit_gsub::emitted_order_tsv(labels, &fold, shipped),
            _ => plan_text(
                labels,
                &plan,
                &fold,
                shipped,
                registrations.as_ref().expect("made for the plan"),
                &kern_rules,
            ),
        };
        texts.push((field, text));
    }
    let contexts = if request.contexts {
        tables
            .iter()
            .map(|table| {
                (
                    table.config.to_owned(),
                    emit_gsub::emitted_context_tsv(&markers, table.config, table.shipping),
                )
            })
            .collect()
    } else {
        Vec::new()
    };
    drop(substitution);
    drop(fold);
    let mut files = Vec::new();
    let mut answered = Vec::new();
    let mut parts: Vec<(&'static str, String)> = Vec::new();
    for (field, text) in texts {
        let text = if kept(field) {
            if handed(field) {
                parts.push((field, text.clone()));
                text
            } else {
                parts.push((field, text));
                continue;
            }
        } else {
            text
        };
        let path = request
            .outputs
            .iter()
            .find(|(held, _)| *held == field)
            .and_then(|(_, path)| path.clone());
        match path {
            Some(path) => files.push((path, text)),
            None => answered.push((field.to_owned(), text)),
        }
    }
    let rune = inputs.keep_rune.then(|| {
        let mut part = |field: &str| {
            parts
                .iter_mut()
                .find(|(held, _)| *held == field)
                .map(|(_, text)| std::mem::take(text))
                .expect("every part is made when it is kept")
        };
        RuneText {
            substitution: part("substitution"),
            cursive: part("cursive"),
            kern: part("kern"),
        }
    });
    Ok(Emission::Emitted(Box::new(Emitted {
        files,
        answered,
        contexts,
        gsub_rule_count,
        kern_rules: kern_count,
        rune,
        ships,
    })))
}

/// The glyphs the `curs` feature registers, `{**cells, **bare, **copies, **cosmetic}`: each group's in minting order, a later group's record replacing an earlier one's under the same cell in that cell's place.
fn curs_glyphs(minted: &Minted) -> Vec<(&Cell, &GlyphRecord)> {
    let mut glyphs: Vec<(&Cell, &GlyphRecord)> = Vec::new();
    let mut at: HashMap<&Cell, usize> = HashMap::default();
    for (cell, record) in minted
        .cells
        .iter()
        .chain(&minted.bare)
        .chain(&minted.copies)
        .chain(&minted.cosmetic)
    {
        match at.get(cell) {
            Some(&position) => glyphs[position].1 = record,
            None => {
                at.insert(cell, glyphs.len());
                glyphs.push((cell, record));
            }
        }
    }
    glyphs
}

/// `behavior_classes.json`'s text.
pub fn behavior_text(classes: &[String]) -> String {
    let document = Json::Object(vec![
        (
            "format".to_owned(),
            Json::str(emit_gsub::BEHAVIOR_CLASSES_FORMAT),
        ),
        (
            "classes".to_owned(),
            Json::strs(classes.iter().map(String::as_str)),
        ),
    ]);
    let mut text = indented(&document, 2);
    text.push('\n');
    text
}

/// A mapping of text to text, in key order.
fn mapping(pairs: &[(String, String)]) -> Json {
    let mut sorted: Vec<&(String, String)> = pairs.iter().collect();
    sorted.sort();
    Json::Object(
        sorted
            .into_iter()
            .map(|(key, value)| (key.clone(), Json::str(value)))
            .collect(),
    )
}

/// A mapping of text to a mapping of text to text, in key order.
fn nested(groups: &[(String, Vec<(String, String)>)]) -> Json {
    let mut sorted: Vec<&(String, Vec<(String, String)>)> = groups.iter().collect();
    sorted.sort_by(|left, right| left.0.cmp(&right.0));
    Json::Object(
        sorted
            .into_iter()
            .map(|(key, pairs)| (key.clone(), mapping(pairs)))
            .collect(),
    )
}

fn anchor(anchor: Anchor) -> Json {
    anchor.map_or(Json::Null, |(x, y)| {
        Json::List(vec![Json::Int(x), Json::Int(y)])
    })
}

fn strs<S: AsRef<str>>(items: &[S]) -> Json {
    Json::strs(items.iter().map(AsRef::as_ref))
}

/// The plan's text, as the module docstring says. The classes come first in the text and are named by the rows after them, so a first pass over the rows finds each row's classes, and the second writes the rows.
pub fn plan_text(
    labels: &Labels,
    plan: &GsubPlan,
    fold: &Fold,
    tables: &[ConfigTable<'_>],
    registrations: &Registrations,
    kern: &[KernRule],
) -> String {
    let mut classes: Vec<Vec<String>> = Vec::new();
    let mut class_at: HashMap<Vec<String>, usize> = HashMap::default();
    let mut class_of = |set: Vec<String>| -> usize {
        if let Some(&at) = class_at.get(&set) {
            return at;
        }
        classes.push(set.clone());
        class_at.insert(set, classes.len() - 1);
        classes.len() - 1
    };
    let named: Vec<(Option<usize>, Vec<usize>)> = fold
        .order
        .iter()
        .map(|&at| {
            let (backtrack, lookahead) = emit_gsub::plan_row(labels, &fold.rows[at]);
            (
                backtrack.map(&mut class_of),
                lookahead.into_iter().map(&mut class_of).collect(),
            )
        })
        .collect();
    drop(class_at);
    let class_bytes: usize = classes
        .iter()
        .flatten()
        .map(|member| member.len() + 3)
        .sum();
    let mut out = String::with_capacity(class_bytes + fold.order.len() * 96 + (1 << 20));
    out.push_str("{\"format\":");
    push_string(&mut out, PLAN_FORMAT);
    out.push_str(",\"classes\":");
    push_compact(
        &mut out,
        &Json::List(classes.iter().map(|set| strs(set)).collect()),
    );
    drop(classes);
    let gsub_before = Json::Object(vec![
        ("rule_count".to_owned(), Json::count(plan.rule_count)),
        ("marker_glyphs".to_owned(), mapping(&plan.marker_glyphs)),
        ("locked_glyphs".to_owned(), mapping(&plan.locked_glyphs)),
        ("named_glyphs".to_owned(), strs(&plan.named_glyphs)),
        ("ss10_input".to_owned(), mapping(&plan.ss10_input)),
        (
            "formation_guarded_rows".to_owned(),
            Json::List(
                plan.guarded_rows
                    .iter()
                    .map(|row| {
                        Json::List(vec![
                            strs(&row.sequence),
                            Json::List(row.lookahead.iter().map(|set| strs(set)).collect()),
                            Json::optional_str(row.ligature.as_deref()),
                        ])
                    })
                    .collect(),
            ),
        ),
        (
            "formation_plain".to_owned(),
            Json::List(
                plan.plain
                    .iter()
                    .map(|(components, ligature)| {
                        Json::List(vec![strs(components), Json::str(ligature)])
                    })
                    .collect(),
            ),
        ),
        ("marker_lines".to_owned(), nested(&plan.marker_lines)),
    ]);
    out.push_str(",\"gsub\":");
    push_compact(&mut out, &gsub_before);
    // The object is reopened after its last member to write the settlement rows into it, one at a time.
    out.pop();
    out.push_str(",\"settle_rules\":[");
    for (number, (&at, (backtrack, lookahead))) in fold.order.iter().zip(&named).enumerate() {
        let row = &fold.rows[at];
        if number > 0 {
            out.push(',');
        }
        let value = Json::List(vec![
            Json::str(labels.name(row.input)),
            backtrack.map_or(Json::Null, Json::count),
            Json::List(lookahead.iter().map(|class| Json::count(*class)).collect()),
            Json::str(labels.name(row.outcome)),
            Json::List(
                row.sources
                    .iter()
                    .map(|(table, index)| {
                        Json::List(vec![Json::str(tables[*table].config), Json::count(*index)])
                    })
                    .collect(),
            ),
        ]);
        push_compact(&mut out, &value);
    }
    out.push(']');
    let gsub_after = Json::Object(vec![
        (
            "namer_dot_stage".to_owned(),
            plan.namer_dot_stage
                .as_ref()
                .map_or(Json::Null, |(dot, lowered, followers)| {
                    Json::List(vec![Json::str(dot), Json::str(lowered), strs(followers)])
                }),
        ),
        ("namer_midword".to_owned(), strs(&plan.namer_midword)),
        ("calt_stages".to_owned(), strs(&plan.calt_stages)),
        ("cosmetic_lines".to_owned(), nested(&plan.cosmetic_lines)),
    ]);
    // The rest of the GSUB object, its opening brace left out so its members follow the rows.
    let mut rest = String::new();
    push_compact(&mut rest, &gsub_after);
    out.push(',');
    out.push_str(&rest[1..]);
    let cursive = Json::List(
        registrations
            .iter()
            .map(|(y, glyphs)| {
                Json::List(vec![
                    Json::Int(*y),
                    Json::List(
                        glyphs
                            .iter()
                            .map(|(glyph, (entry, exit))| {
                                Json::List(vec![Json::str(glyph), anchor(*entry), anchor(*exit)])
                            })
                            .collect(),
                    ),
                ])
            })
            .collect(),
    );
    out.push_str(",\"cursive\":");
    push_compact(&mut out, &cursive);
    let kern = Json::List(
        kern.iter()
            .map(|rule| {
                Json::List(vec![
                    Json::str(&rule.lead_class),
                    strs(&rule.lead),
                    Json::str(&rule.follow_class),
                    strs(&rule.follow),
                    Json::Int(rule.value),
                ])
            })
            .collect(),
    );
    out.push_str(",\"kern\":");
    push_compact(&mut out, &kern);
    out.push_str("}\n");
    out
}

/// Appends the answer's `emission` value, as the module docstring says.
pub fn push_answer(out: &mut String, emission: &Emission) {
    match emission {
        Emission::Refused(error, message) => {
            out.push_str("{\"refused\":[");
            push_string(out, error);
            out.push(',');
            push_string(out, message);
            out.push_str("]}");
        }
        Emission::Emitted(emitted) => {
            let _ = write!(
                out,
                "{{\"gsub_rule_count\":{},\"kern_rules\":{},\"texts\":{{",
                emitted.gsub_rule_count, emitted.kern_rules
            );
            for (position, (field, text)) in emitted.answered.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                push_string(out, field);
                out.push(':');
                push_string(out, text);
            }
            out.push_str("},\"contexts\":{");
            for (position, (config, text)) in emitted.contexts.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                push_string(out, config);
                out.push(':');
                push_string(out, text);
            }
            out.push_str("}}");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn emit(value: Value) -> Result<Option<EmitRequest>, String> {
        parse_request(&value, &[("kern_tsv", Some("k"))])
    }

    #[test]
    fn an_emit_reads_every_field() {
        assert_eq!(emit(Value::Null), Ok(None));
        let read = emit(serde_json::json!({
            "midword": ["a", "zero"],
            "outputs": {"substitution": "s.fea", "cursive": null, "kern": null, "behavior_classes": null, "emitted_order": null, "plan": null},
            "answered": ["cursive", "plan"],
            "contexts": true,
        }))
        .expect("reads")
        .expect("an emission");
        assert_eq!(
            read.midword.as_deref(),
            Some(&["a".to_owned(), "zero".to_owned()][..])
        );
        let mut unnamed = serde_json::json!({
            "midword": null,
            "outputs": {"substitution": null, "cursive": null, "kern": null, "behavior_classes": null, "emitted_order": null, "plan": null},
            "answered": [],
            "contexts": false,
        });
        assert_eq!(
            emit(unnamed.clone())
                .expect("reads")
                .expect("an emission")
                .midword,
            None
        );
        unnamed["midword"] = serde_json::json!("a");
        assert!(
            emit(unnamed)
                .expect_err("refused")
                .contains("emit.midword is a string, not a list")
        );
        assert_eq!(read.outputs[0], ("substitution", Some("s.fea".to_owned())));
        assert_eq!(read.answered, ["cursive", "plan"]);
        assert!(read.contexts);
    }

    /// Each departure from the field's shape is refused by name.
    #[test]
    fn an_emit_the_writer_never_writes_is_refused() {
        let base = serde_json::json!({
            "midword": [],
            "outputs": {"substitution": null, "cursive": null, "kern": null, "behavior_classes": null, "emitted_order": null, "plan": null},
            "answered": [],
            "contexts": false,
        });
        let cases: [(&str, Value, &str); 6] = [
            (
                "midword",
                serde_json::json!(["a b"]),
                "emit.midword[0] is \"a b\", which is no glyph name",
            ),
            (
                "outputs",
                serde_json::json!({"substitution": "k", "cursive": null, "kern": null, "behavior_classes": null, "emitted_order": null, "plan": null}),
                "emit.outputs.substitution names the path outputs.kern_tsv names, k",
            ),
            (
                "outputs",
                serde_json::json!({"substitution": null}),
                "emit.outputs holds the fields",
            ),
            (
                "answered",
                serde_json::json!(["plan", "kern"]),
                "emit.answered[1] is \"kern\", where emit.answered lists",
            ),
            (
                "answered",
                serde_json::json!(["fea"]),
                "emit.answered[0] is \"fea\"",
            ),
            (
                "contexts",
                serde_json::json!(1),
                "emit.contexts is a number, not a boolean",
            ),
        ];
        for (field, value, expected) in cases {
            let mut request = base.clone();
            request[field] = value;
            let refusal = emit(request).expect_err(field);
            assert!(refusal.contains(expected), "{field}: {refusal}");
        }
        let mut both = base.clone();
        both["outputs"]["plan"] = serde_json::json!("p.json");
        both["answered"] = serde_json::json!(["plan"]);
        assert!(
            emit(both)
                .expect_err("refused")
                .contains("asks for plan in the answer, and emit.outputs.plan names a path for it")
        );
    }

    #[test]
    fn the_behavior_classes_are_written_as_json_dumps_writes_them() {
        assert_eq!(
            behavior_text(&["formation:2".to_owned(), "ss10-input".to_owned()]),
            "{\n  \"format\": \"ams-behavior-classes/1\",\n  \"classes\": [\n    \"formation:2\",\n    \"ss10-input\"\n  ]\n}\n"
        );
        assert_eq!(
            behavior_text(&[]),
            "{\n  \"format\": \"ams-behavior-classes/1\",\n  \"classes\": []\n}\n"
        );
    }

    #[test]
    fn a_refusal_answers_the_exception_and_its_message() {
        let mut out = String::new();
        push_answer(
            &mut out,
            &Emission::Refused("KernPlanError", "qsTea exits at (3, 5)".to_owned()),
        );
        assert_eq!(
            out,
            "{\"refused\":[\"KernPlanError\",\"qsTea exits at (3, 5)\"]}"
        );
    }
}
