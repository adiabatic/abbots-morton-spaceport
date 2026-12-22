//! `load_spec`: the rune files and the script registry into a [`ResolvedSpec`], stage by stage, with its issues and its warnings.
//!
//! Each stage collects its issues, and a stage that found any stops the load with all of them, which `spec_load` raises as one `SpecError`; a file the YAML reader refuses is one of those issues. An unreadable file stops the load at once with the operating system's error. Warnings, which `spec_load` raises as `SpecWarning`s, are collected in the order the stages give them.

use std::cell::RefCell;
use std::collections::BTreeSet;
use std::path::Path;
use std::rc::Rc;

use crate::lines::{self, line_for};
use crate::model::*;
use crate::ordered::OrderedMap;
use crate::pyvalue::{Int, PyErr, Value, str_list_repr, str_repr};
use crate::raw::{as_tuple, get, has, items, list, text, truthy};
use crate::schema::Schema;
use crate::{kern, lint, omissions, pyio, resolve};

pub const RUNES_ENV: &str = "AMS_RUNES";
pub const RECORD_KINDS: [&str; 4] = ["refuse", "prefer", "extend", "contract"];
pub const COSMETIC_OVERLAY: &str = "cosmetic";

/// One issue, as `spec_load.SpecIssue` prints it: `file:line at path: message`. `reader` marks an issue of the YAML reader's ([`crate::yaml::YamlError`]).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SpecIssue {
    pub file: String,
    pub path: String,
    pub message: String,
    pub line: Option<usize>,
    pub reader: bool,
}

impl std::fmt::Display for SpecIssue {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.line {
            Some(line) => write!(f, "{}:{line}", self.file)?,
            None => f.write_str(&self.file)?,
        }
        if !self.path.is_empty() {
            write!(f, " at {}", self.path)?;
        }
        write!(f, ": {}", self.message)
    }
}

/// Why a load stopped: a `SpecError` with its issues, or another failure (a file that does not open or decode, a schema that is not JSON) with the name of the Python exception `spec_load` raises it as and its text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum SpecLoadError {
    Spec(Vec<SpecIssue>),
    Py(PyErr),
}

impl SpecLoadError {
    /// The name of the Python exception `spec_load` raises.
    pub fn kind(&self) -> &'static str {
        match self {
            SpecLoadError::Spec(_) => "SpecError",
            SpecLoadError::Py(error) => error.kind,
        }
    }

    /// A `SpecError` with one issue and no line, as `SpecError(file, path, message)` makes it.
    pub fn single(file: &str, path: &str, message: impl Into<String>) -> Self {
        SpecLoadError::Spec(vec![SpecIssue {
            file: file.to_string(),
            path: path.to_string(),
            message: message.into(),
            line: None,
            reader: false,
        }])
    }
}

impl std::fmt::Display for SpecLoadError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            SpecLoadError::Spec(issues) => {
                let lines: Vec<String> = issues.iter().map(SpecIssue::to_string).collect();
                f.write_str(&lines.join("\n"))
            }
            SpecLoadError::Py(error) => f.write_str(&error.message),
        }
    }
}

impl From<PyErr> for SpecLoadError {
    fn from(error: PyErr) -> Self {
        SpecLoadError::Py(error)
    }
}

pub type Issues = Rc<RefCell<Vec<SpecIssue>>>;
pub type Warnings = Rc<RefCell<Vec<String>>>;

/// One YAML file and its line index. A file the YAML reader refuses holds no document and is `unreadable`, so the stage that reads it reports the reader's issue alone.
pub struct FileContext {
    pub file: String,
    issues: Issues,
    lines: OrderedMap<usize>,
    key_paths: OrderedMap<String>,
    pub data: Value,
    pub unreadable: bool,
}

impl FileContext {
    /// Reads and loads the file, reporting each collection key as an issue (and loading no data then), and a file the YAML reader refuses as one issue at the line the reader names.
    pub fn open(
        path: &str,
        root: Option<&str>,
        issues: &Issues,
    ) -> Result<FileContext, SpecLoadError> {
        let text = pyio::read_text(Path::new(path), path)?;
        let file = relative_label(path, root);
        let read = match lines::read(&text) {
            Ok(read) => read,
            Err(error) => {
                issues.borrow_mut().push(SpecIssue {
                    file: file.clone(),
                    path: error.path,
                    message: error.message,
                    line: error.line,
                    reader: true,
                });
                return Ok(FileContext {
                    file,
                    issues: issues.clone(),
                    lines: OrderedMap::new(),
                    key_paths: OrderedMap::new(),
                    data: Value::None,
                    unreadable: true,
                });
            }
        };
        let context = FileContext {
            file,
            issues: issues.clone(),
            lines: read.lines,
            key_paths: read.key_paths,
            data: read.data,
            unreadable: false,
        };
        for (key_path, message) in &read.key_errors {
            context.error(key_path, message.clone());
        }
        Ok(context)
    }

    /// Records an issue at a key path, cited at the line of its longest indexed prefix.
    pub fn error(&self, path: &str, message: impl Into<String>) {
        let path = self
            .key_paths
            .get(path)
            .cloned()
            .unwrap_or_else(|| path.to_string());
        let line = line_for(&self.lines, &path);
        self.issues.borrow_mut().push(SpecIssue {
            file: self.file.clone(),
            path,
            message: message.into(),
            line,
            reader: false,
        });
    }

    pub fn provenance(&self, path: impl Into<String>) -> Provenance {
        Provenance {
            file: self.file.clone(),
            path: path.into(),
        }
    }

    /// `Path(self.file).stem`.
    pub fn stem(&self) -> String {
        let name = self.file.rsplit('/').next().unwrap_or(&self.file);
        match name.rfind('.') {
            Some(dot) if dot > 0 && dot < name.len() - 1 => name[..dot].to_string(),
            _ => name.to_string(),
        }
    }
}

/// `str(path.relative_to(root))`, or the path itself when it does not lie under `root`.
pub fn relative_label(path: &str, root: Option<&str>) -> String {
    let Some(root) = root else {
        return path.to_string();
    };
    let parts = |text: &str| -> (bool, Vec<String>) {
        (
            text.starts_with('/'),
            text.split('/')
                .filter(|part| !part.is_empty() && *part != ".")
                .map(str::to_string)
                .collect(),
        )
    };
    let (path_absolute, path_parts) = parts(path);
    let (root_absolute, root_parts) = parts(root);
    if path_absolute != root_absolute
        || path_parts.len() < root_parts.len()
        || path_parts[..root_parts.len()] != root_parts[..]
    {
        return path.to_string();
    }
    let rest = &path_parts[root_parts.len()..];
    if rest.is_empty() {
        ".".to_string()
    } else {
        rest.join("/")
    }
}

/// What `load_spec` reads: each path as the issues quote it.
#[derive(Clone, Debug)]
pub struct Inputs {
    pub runes_dir: String,
    pub registry: String,
    pub schema_dir: String,
    /// The glyph file the registry's kern glyphs are drawn in.
    pub glyphs: String,
    /// The ligature-omission ledger the store is held to, or None for no ledger check.
    pub omissions: Option<String>,
    /// Whether the store has to hold a rune file for every family the registry lists, as the checkout's own does. A store of a few runes against a registry of more does not.
    pub whole: bool,
    /// The checkout's root, which file labels are relative to.
    pub root: Option<String>,
}

/// A load's outcome and the warnings it raised.
pub struct Loaded {
    pub result: Result<ResolvedSpec, SpecLoadError>,
    pub warnings: Vec<String>,
}

/// The registry facts the lints and checks read.
pub struct Registry<'a> {
    pub raw: &'a Value,
    pub families: &'a Value,
    pub classes: &'a Value,
    pub features: BTreeSet<String>,
    pub cosmetic_features: BTreeSet<String>,
}

impl Registry<'_> {
    pub fn has_family(&self, name: &str) -> bool {
        has(self.families, name)
    }

    pub fn has_class(&self, name: &str) -> bool {
        has(self.classes, name)
    }
}

fn join_path(directory: &str, name: &str) -> String {
    match directory {
        "." | "" => name.to_string(),
        "/" => format!("/{name}"),
        _ => format!("{directory}/{name}"),
    }
}

/// `load_spec(runes_dir, registry_path, schema_dir, glyphs_path, omissions_path)`.
pub fn load_spec(inputs: &Inputs) -> Loaded {
    let warnings: Warnings = Rc::new(RefCell::new(Vec::new()));
    let result = run(inputs, &warnings);
    let warnings = warnings.borrow().clone();
    Loaded { result, warnings }
}

fn stop(issues: &Issues) -> Result<(), SpecLoadError> {
    if issues.borrow().is_empty() {
        Ok(())
    } else {
        Err(SpecLoadError::Spec(issues.borrow().clone()))
    }
}

fn run(inputs: &Inputs, warnings: &Warnings) -> Result<ResolvedSpec, SpecLoadError> {
    let issues: Issues = Rc::new(RefCell::new(Vec::new()));
    let root = inputs.root.as_deref();
    let rune_schema_path = join_path(&inputs.schema_dir, "rune.schema.json");
    let rune_schema = Schema::load(
        Path::new(&rune_schema_path),
        &rune_schema_path,
        "rune.schema.json",
    )?;
    let script_schema_path = join_path(&inputs.schema_dir, "script.schema.json");
    let script_schema = Schema::load(
        Path::new(&script_schema_path),
        &script_schema_path,
        "script.schema.json",
    )?;

    let registry_context = FileContext::open(&inputs.registry, root, &issues)?;
    if !matches!(registry_context.data, Value::Dict(_)) {
        if !registry_context.unreadable {
            registry_context.error("", "the registry must be a YAML mapping");
        }
        return Err(SpecLoadError::Spec(issues.borrow().clone()));
    }
    for (path, message) in script_schema.checker().check(&registry_context.data) {
        registry_context.error(&path, message);
    }
    let registry_clean = issues.borrow().is_empty();

    let mut names: Vec<String> = std::fs::read_dir(&inputs.runes_dir)
        .map(|entries| {
            entries
                .filter_map(|entry| entry.ok()?.file_name().into_string().ok())
                .filter(|name| name.ends_with(".yaml"))
                .collect()
        })
        .unwrap_or_default();
    names.sort();
    if names.is_empty() {
        return Err(SpecLoadError::single(
            &inputs.runes_dir,
            "",
            format!("no rune files found under {}", inputs.runes_dir),
        ));
    }
    let rune_checker = rune_schema.checker();
    let mut contexts: Vec<FileContext> = Vec::new();
    let mut schema_clean: Vec<bool> = Vec::new();
    let mut shallow_safe: Vec<bool> = Vec::new();
    for name in &names {
        let context = FileContext::open(&join_path(&inputs.runes_dir, name), root, &issues)?;
        if !matches!(context.data, Value::Dict(_)) {
            if !context.unreadable {
                context.error("", "a rune file must be a YAML mapping");
            }
            continue;
        }
        let schema_errors = rune_checker.check(&context.data);
        for (path, message) in &schema_errors {
            context.error(path, message.clone());
        }
        schema_clean.push(schema_errors.is_empty());
        shallow_safe.push(
            !schema_errors
                .iter()
                .any(|(_, message)| message.starts_with(crate::lines::KEY_TYPE_ERROR)),
        );
        contexts.push(context);
    }
    if !registry_clean {
        return Err(SpecLoadError::Spec(issues.borrow().clone()));
    }

    let registry_raw = &registry_context.data;
    static EMPTY: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    let empty = EMPTY.get_or_init(|| Value::Dict(Default::default()));
    let families = get(registry_raw, "families")
        .filter(|value| value.truthy())
        .unwrap_or(empty);
    let classes = get(registry_raw, "predicate_classes")
        .filter(|value| value.truthy())
        .unwrap_or(empty);
    let features_raw = get(registry_raw, "features");
    let features: BTreeSet<String> = items(features_raw)
        .map(|(tag, _)| tag.to_string())
        .filter(|tag| tag != "interactions")
        .collect();
    let cosmetic_features: BTreeSet<String> = items(features_raw)
        .filter(|(tag, info)| {
            *tag != "interactions" && text(get(info, "overlay")) == Some(COSMETIC_OVERLAY)
        })
        .map(|(tag, _)| tag.to_string())
        .collect();
    for group in list(features_raw.and_then(|features| get(features, "interactions"))) {
        for tag in list(Some(group)) {
            if !tag.as_str().is_some_and(|tag| features.contains(tag)) {
                registry_context.error(
                    "features.interactions",
                    format!("interaction names unregistered feature {}", tag.repr()),
                );
            }
        }
    }
    for (family_name, info) in items(Some(families)) {
        for (position, member) in list(get(info, "sequence")).iter().enumerate() {
            if !member.as_str().is_some_and(|member| has(families, member)) {
                registry_context.error(
                    &format!("families.{family_name}.sequence[{position}]"),
                    format!("unknown family {} in ligature sequence", member.repr()),
                );
            }
        }
    }
    check_code_points(&registry_context, registry_raw);
    check_variation_sequences(&registry_context, registry_raw, &contexts)?;

    let registry = Registry {
        raw: registry_raw,
        families,
        classes,
        features,
        cosmetic_features,
    };
    for (index, context) in contexts.iter().enumerate() {
        let linter = lint::Linter::new(context, &registry, warnings);
        if shallow_safe[index] {
            linter.run_shallow();
        }
        if schema_clean[index] {
            linter.run_deep();
        }
    }
    stop(&issues)?;

    let mut rune_names: Vec<String> = Vec::new();
    for context in &contexts {
        let name = text(get(&context.data, "rune"))
            .unwrap_or_default()
            .to_string();
        rune_names.push(name);
    }
    let distinct: BTreeSet<&String> = rune_names.iter().collect();
    if distinct.len() != contexts.len() {
        let duplicates: Vec<&String> = distinct
            .iter()
            .copied()
            .filter(|name| rune_names.iter().filter(|other| other == name).count() > 1)
            .collect();
        return Err(SpecLoadError::single(
            &inputs.runes_dir,
            "",
            format!("duplicate rune files for {}", str_list_repr(&duplicates)),
        ));
    }

    if inputs.whole {
        check_every_family_has_a_file(&registry_context, families, &rune_names, inputs);
        stop(&issues)?;
    }

    resolve::resolve_left_bitmaps(&mut contexts, &rune_names);
    stop(&issues)?;
    let raws: Vec<(&str, &Value)> = rune_names
        .iter()
        .map(String::as_str)
        .zip(contexts.iter().map(|context| &context.data))
        .collect();
    let classes = resolve::evaluate_predicate_classes(registry_raw, &raws);
    let by_trailing = resolve::ligatures_by_trailing(&raws);
    let modeled: BTreeSet<&str> = rune_names.iter().map(String::as_str).collect();
    let mut runes: OrderedMap<Rune> = OrderedMap::new();
    for (name, context) in rune_names.iter().zip(&contexts) {
        runes.insert(
            name.clone(),
            build_rune(context, &classes, &by_trailing, &modeled, warnings),
        );
    }
    stop(&issues)?;
    resolve::check_left_stances(&contexts, &runes, &classes, &by_trailing);
    stop(&issues)?;
    let context_by_rune: OrderedMap<&FileContext> =
        rune_names.iter().cloned().zip(contexts.iter()).collect();
    if let Some(ledger) = &inputs.omissions {
        omissions::check_ligature_omissions(
            &context_by_rune,
            &classes,
            &runes,
            ledger,
            root,
            &issues,
        )?;
        stop(&issues)?;
    }
    let kern_glyph_names: Vec<String> = as_tuple(get(registry_raw, "kern_glyphs"));
    let kern_glyph_set: BTreeSet<String> = kern_glyph_names.iter().cloned().collect();
    kern::check_kern(&runes, &context_by_rune, &classes, &kern_glyph_set);
    stop(&issues)?;
    let runes = resolve::inherit_ligature_outgoing(&runes, &context_by_rune, &classes);
    stop(&issues)?;
    let runes = resolve::expand_ligature_lefts(runes, &by_trailing);
    check_resolve_targets(&runes, &context_by_rune, &classes);
    stop(&issues)?;
    flag_duplicate_groups(&runes, warnings);
    let (kern_glyphs, kern_groups) = kern::load_kern_glyphs(
        &kern_glyph_names,
        &inputs.glyphs,
        root,
        &registry_context,
        &issues,
        &rune_schema,
        &runes,
        &classes,
    )?;
    stop(&issues)?;
    let registry = build_registry(registry_raw, &classes);
    Ok(ResolvedSpec {
        runes,
        registry,
        kern_glyphs,
        kern_groups,
        narrowed: false,
    })
}

/// Refuses a code point two of the registry's entries hold: a text's character is one letter or one boundary, and the later entry would take every one of the earlier's.
fn check_code_points(registry_context: &FileContext, raw: &Value) {
    let mut seen: Vec<(Int, &str)> = Vec::new();
    for table in ["boundary_tokens", "families"] {
        for (name, info) in items(get(raw, table)) {
            let Some(codepoint) = opt_int(get(info, "codepoint")) else {
                continue;
            };
            match seen.iter().find(|(held, _)| *held == codepoint) {
                Some((_, earlier)) => registry_context.error(
                    &format!("{table}.{name}.codepoint"),
                    format!(
                        "code point 0x{} is already {earlier}'s; give {name} its own",
                        crate::pyvalue::hex4(codepoint)
                    ),
                ),
                None => seen.push((codepoint, name)),
            }
        }
    }
}

/// Refuses a family of the registry with no rune file, whose letter the font would otherwise lack with nothing said ([`Inputs::whole`]).
fn check_every_family_has_a_file(
    registry_context: &FileContext,
    families: &Value,
    rune_names: &[String],
    inputs: &Inputs,
) {
    for (family, _) in items(Some(families)) {
        if !rune_names.iter().any(|name| name == family) {
            registry_context.error(
                &format!("families.{family}"),
                format!(
                    "{family} has no rune file: {} holds no {family}.yaml. Add the file, or take {family} out of the registry",
                    relative_label(&inputs.runes_dir, inputs.root.as_deref())
                ),
            );
        }
    }
}

/// Checks the registry's variation sequences: each selector a variation selector with one record, each letter registered with a code point and each stance one its rune declares.
fn check_variation_sequences(
    registry_context: &FileContext,
    raw: &Value,
    contexts: &[FileContext],
) -> Result<(), SpecLoadError> {
    let families = get(raw, "families");
    let mut stances_by_rune: Vec<(String, Vec<String>)> = Vec::new();
    for context in contexts {
        if let Some(rune) = text(get(&context.data, "rune")) {
            let stances = crate::raw::names(get(&context.data, "stances"));
            match stances_by_rune.iter_mut().find(|(name, _)| name == rune) {
                Some(entry) => entry.1 = stances,
                None => stances_by_rune.push((rune.to_string(), stances)),
            }
        }
    }
    let mut seen: Vec<Int> = Vec::new();
    for (index, entry) in list(get(raw, "variation_sequences")).iter().enumerate() {
        let selector = match get(entry, "selector") {
            Some(Value::Int(int)) => *int,
            _ => 0,
        };
        let path = format!("variation_sequences[{index}].selector");
        let in_block =
            (0xFE00..=0xFE0F).contains(&selector) || (0xE0100..=0xE01EF).contains(&selector);
        if !in_block {
            registry_context.error(
                &path,
                format!(
                    "U+{} is not a variation selector",
                    crate::pyvalue::hex4(selector)
                ),
            );
        }
        if seen.contains(&selector) {
            registry_context.error(
                &path,
                format!("U+{} has another record", crate::pyvalue::hex4(selector)),
            );
        }
        seen.push(selector);
        let fonts = as_tuple(get(entry, "fonts"));
        let distinct: BTreeSet<&String> = fonts.iter().collect();
        if distinct.len() != fonts.len() {
            registry_context.error(
                &format!("variation_sequences[{index}].fonts"),
                format!("names a font twice: {}", str_list_repr(&fonts)),
            );
        }
        for (rune_name, stance) in items(get(entry, "runes")) {
            let path = format!("variation_sequences[{index}].runes.{rune_name}");
            let info = families.and_then(|families| get(families, rune_name));
            if !info.is_some_and(|info| {
                matches!(info, Value::Dict(_))
                    && get(info, "codepoint").is_some_and(|code| !code.is_none())
            }) {
                registry_context.error(
                    &path,
                    format!(
                        "{} is not a registered letter with a code point to start a sequence",
                        str_repr(rune_name)
                    ),
                );
                continue;
            }
            if let Some((_, stances)) = stances_by_rune.iter().find(|(name, _)| name == rune_name)
                && !stance
                    .as_str()
                    .is_some_and(|stance| stances.iter().any(|known| known == stance))
            {
                registry_context.error(
                    &path,
                    format!("{rune_name} declares no stance {}", stance.repr()),
                );
            }
        }
    }
    Ok(())
}

/// The registry's model, with the evaluated predicate classes.
fn build_registry(raw: &Value, classes: &OrderedMap<BTreeSet<String>>) -> ScriptRegistry {
    let int = |value: Option<&Value>| match value {
        Some(Value::Int(int)) => Some(*int),
        _ => None,
    };
    ScriptRegistry {
        heights: items(get(raw, "heights"))
            .map(|(name, y)| (name.to_string(), int(Some(y)).unwrap_or(0)))
            .collect(),
        boundary_tokens: items(get(raw, "boundary_tokens"))
            .map(|(name, token)| {
                (
                    name.to_string(),
                    BoundaryToken {
                        codepoint: int(get(token, "codepoint")).unwrap_or(0),
                        splits_runs: matches!(get(token, "splits_runs"), Some(Value::Bool(true))),
                    },
                )
            })
            .collect(),
        features: items(get(raw, "features"))
            .filter(|(tag, _)| *tag != "interactions")
            .map(|(tag, info)| {
                (
                    tag.to_string(),
                    FeatureInfo {
                        kind: text(get(info, "kind")).unwrap_or_default().to_string(),
                        description: text(get(info, "description"))
                            .unwrap_or_default()
                            .to_string(),
                        overlay: text(get(info, "overlay")).map(str::to_string),
                    },
                )
            })
            .collect(),
        interactions: list(get(raw, "features").and_then(|features| get(features, "interactions")))
            .iter()
            .map(|group| as_tuple(Some(group)))
            .collect(),
        predicate_classes: classes.clone(),
        families: items(get(raw, "families"))
            .map(|(name, info)| {
                (
                    name.to_string(),
                    FamilyInfo {
                        codepoint: int(get(info, "codepoint")),
                        sequence: if truthy(get(info, "sequence")) {
                            Some(as_tuple(get(info, "sequence")))
                        } else {
                            None
                        },
                    },
                )
            })
            .collect(),
        kern_glyphs: as_tuple(get(raw, "kern_glyphs")),
        variation_sequences: list(get(raw, "variation_sequences"))
            .iter()
            .map(|entry| {
                (
                    int(get(entry, "selector")).unwrap_or(0),
                    VariationSelector {
                        fonts: as_tuple(get(entry, "fonts")),
                        runes: items(get(entry, "runes"))
                            .map(|(rune, stance)| {
                                (
                                    rune.to_string(),
                                    stance.as_str().unwrap_or_default().to_string(),
                                )
                            })
                            .collect(),
                    },
                )
            })
            .collect(),
    }
}

fn opt_string(value: Option<&Value>) -> Option<String> {
    text(value).map(str::to_string)
}

fn opt_int(value: Option<&Value>) -> Option<Int> {
    match value {
        Some(Value::Int(int)) => Some(*int),
        _ => None,
    }
}

fn int_of(value: Option<&Value>) -> Int {
    opt_int(value).unwrap_or(0)
}

/// A condition's model.
pub fn condition(raw: &Value) -> Condition {
    Condition {
        family: as_tuple(get(raw, "family")),
        klass: as_tuple(get(raw, "class")),
        stance: as_tuple(get(raw, "stance")),
        joined_at: opt_string(get(raw, "joined_at")),
        stroke: opt_string(get(raw, "stroke")),
        is_token: opt_string(get(raw, "is")),
        except: list(get(raw, "except")).iter().map(condition).collect(),
        then: get(raw, "then")
            .filter(|then| !then.is_none())
            .map(|then| Box::new(condition(then))),
    }
}

/// A `when:` block's model; none reads as an empty one.
pub fn when(raw: Option<&Value>) -> When {
    let Some(raw) = raw.filter(|raw| raw.truthy()) else {
        return When::default();
    };
    let self_state = get(raw, "self");
    When {
        left: get(raw, "left").map(condition),
        right: get(raw, "right").map(condition),
        self_entry: self_state.and_then(|state| opt_string(get(state, "entry"))),
        self_exit: self_state.and_then(|state| opt_string(get(state, "exit"))),
        word: opt_string(get(raw, "word")),
        feature: opt_string(get(raw, "feature")),
    }
}

fn stub(raw: Option<&Value>) -> Option<Stub> {
    let raw = raw?;
    Some(Stub {
        cols: list(get(raw, "cols"))
            .iter()
            .map(|col| int_of(Some(col)))
            .collect(),
        inks_when: text(get(raw, "inks_when")).unwrap_or_default().to_string(),
    })
}

/// A drawing's model.
pub fn bitmap(raw: &Value) -> Bitmap {
    Bitmap {
        rows: as_tuple(get(raw, "bitmap")),
        y_offset: opt_int(get(raw, "y_offset")).unwrap_or(0),
    }
}

fn pairing(raw: &Value) -> Pairing {
    Pairing {
        entry: text(get(raw, "entry")).unwrap_or_default().to_string(),
        exit: text(get(raw, "exit")).unwrap_or_default().to_string(),
    }
}

fn bool_or(value: Option<&Value>, default: bool) -> bool {
    match value {
        Some(Value::Bool(flag)) => *flag,
        _ => default,
    }
}

fn surface(raw: Option<&Value>, context: &FileContext, base: &str) -> Surface {
    let Some(raw) = raw.filter(|raw| raw.truthy()) else {
        return Surface::default();
    };
    let pairings = get(raw, "pairings");
    Surface {
        entries: items(get(raw, "entries"))
            .map(|(height, row)| {
                let provenance = context.provenance(format!("{base}.entries.{height}"));
                (
                    height.to_string(),
                    SurfaceRow {
                        height: height.to_string(),
                        x: int_of(get(row, "x")),
                        stroke: opt_string(get(row, "stroke")),
                        joined: opt_string(get(row, "joined")),
                        joined_x: opt_int(get(row, "joined_x")),
                        unjoined: None,
                        stub: stub(get(row, "stub")),
                        scope: list(get(row, "from")).iter().map(condition).collect(),
                        selectable: bool_or(get(row, "selectable"), true),
                        ink_y: None,
                        x_off_convention: bool_or(get(row, "x_off_convention"), false),
                        provenance: Some(provenance),
                    },
                )
            })
            .collect(),
        exits: items(get(raw, "exits"))
            .map(|(height, row)| {
                let provenance = context.provenance(format!("{base}.exits.{height}"));
                (
                    height.to_string(),
                    SurfaceRow {
                        height: height.to_string(),
                        x: int_of(get(row, "x")),
                        stroke: opt_string(get(row, "stroke")),
                        joined: None,
                        joined_x: None,
                        unjoined: opt_string(get(row, "unjoined")),
                        stub: stub(get(row, "stub")),
                        scope: list(get(row, "toward")).iter().map(condition).collect(),
                        selectable: true,
                        ink_y: opt_int(get(row, "ink_y")),
                        x_off_convention: bool_or(get(row, "x_off_convention"), false),
                        provenance: Some(provenance),
                    },
                )
            })
            .collect(),
        pairings: Pairings {
            never: list(pairings.and_then(|pairings| get(pairings, "never")))
                .iter()
                .map(pairing)
                .collect(),
            only: pairings
                .and_then(|pairings| get(pairings, "only"))
                .map(|only| list(Some(only)).iter().map(pairing).collect()),
        },
        cells: list(get(raw, "cells"))
            .iter()
            .enumerate()
            .map(|(index, item)| CellBinding {
                entry: text(get(item, "entry")).unwrap_or_default().to_string(),
                exit: text(get(item, "exit")).unwrap_or_default().to_string(),
                bitmap: text(get(item, "bitmap")).unwrap_or_default().to_string(),
                entry_x: opt_int(get(item, "entry_x")),
                exit_x: opt_int(get(item, "exit_x")),
                provenance: Some(context.provenance(format!("{base}.cells[{index}]"))),
            })
            .collect(),
        unlocks: list(get(raw, "unlocks"))
            .iter()
            .enumerate()
            .map(|(index, item)| Unlock {
                feature: text(get(item, "feature")).unwrap_or_default().to_string(),
                entry: opt_string(get(item, "entry")),
                exit: opt_string(get(item, "exit")),
                pairing: get(item, "pairing").map(pairing),
                when: if truthy(get(item, "when")) {
                    Some(when(get(item, "when")))
                } else {
                    None
                },
                why: opt_string(get(item, "why")),
                provenance: Some(context.provenance(format!("{base}.unlocks[{index}]"))),
            })
            .collect(),
        require: as_tuple(get(raw, "require")),
    }
}

fn str_map(value: Option<&Value>) -> Option<OrderedMap<String>> {
    let dict = value?.as_dict()?;
    Some(
        dict.str_items()
            .map(|(key, item)| {
                (
                    key.to_string(),
                    item.as_str().unwrap_or_default().to_string(),
                )
            })
            .collect(),
    )
}

/// One policy record's model, of `kind`.
pub fn policy_record(kind: &str, raw: &Value, provenance: Provenance) -> PolicyRecord {
    let ok = get(raw, "ok").filter(|ok| ok.truthy()).map(|ok| {
        let items = list(Some(ok));
        (int_of(items.first()), int_of(items.get(1)))
    });
    PolicyRecord {
        kind: kind.to_string(),
        when: when(get(raw, "when")),
        id: opt_string(get(raw, "id")),
        stance: opt_string(get(raw, "stance")),
        entry: opt_string(get(raw, "entry")),
        exit: opt_string(get(raw, "exit")),
        cell: str_map(get(raw, "cell")),
        over: str_map(get(raw, "over")),
        mode: opt_string(get(raw, "mode")),
        by: opt_int(get(raw, "by")),
        ok,
        bind: opt_string(get(raw, "bind")),
        trim: opt_int(get(raw, "trim")),
        against: None,
        pick: None,
        why: opt_string(get(raw, "why")),
        provenance: Some(provenance),
    }
}

fn resolve_record(context: &FileContext, raw: &Value, path: &str) -> PolicyRecord {
    let against_raw = get(raw, "against").filter(|against| !against.is_none());
    if has(raw, "at") || against_raw.is_none() {
        context.error(
            path,
            "resolve tiebreak form (at:) and grouped resolves are not yet implemented; only against-a-named-record resolves ({against: {rune, id}, when, pick, why}) are supported",
        );
    }
    if get(raw, "when").is_some_and(|when| has(when, "self")) {
        context.error(
            path,
            "self: conditions on a resolve are not yet implemented (a resolve is consulted before any cell at its position is chosen)",
        );
    }
    PolicyRecord {
        kind: "resolve".to_string(),
        when: when(get(raw, "when")),
        id: opt_string(get(raw, "id")),
        against: against_raw
            .filter(|against| against.truthy())
            .map(|against| {
                (
                    text(get(against, "rune")).unwrap_or_default().to_string(),
                    opt_string(get(against, "id")),
                )
            }),
        pick: get(raw, "pick").and_then(Value::as_dict).map(|pick| {
            pick.str_items()
                .map(|(key, value)| (key.to_string(), value.clone()))
                .collect()
        }),
        why: opt_string(get(raw, "why")),
        provenance: Some(context.provenance(path)),
        ..PolicyRecord::default()
    }
}

fn kern_follower(raw: &Value) -> KernFollower {
    KernFollower {
        family: as_tuple(get(raw, "family")),
        klass: opt_string(get(raw, "class")),
        stance: opt_string(get(raw, "stance")),
        exit: opt_string(get(raw, "exit")),
        bitmap: opt_string(get(raw, "bitmap")),
        except: list(get(raw, "except")).iter().map(kern_follower).collect(),
        glyph: as_tuple(get(raw, "glyph")),
    }
}

/// A kern record's follower, a rune's or the glyph file's.
pub fn follower(raw: &Value) -> KernFollower {
    kern_follower(raw)
}

/// Each stance's entry and exit heights, unlock rows included.
pub fn stance_rows(raw: &Value) -> OrderedMap<(BTreeSet<String>, BTreeSet<String>)> {
    let mut rows = OrderedMap::new();
    for (stance_name, stance_raw) in items(get(raw, "stances")) {
        let surface = get(stance_raw, "surface");
        let mut entries: BTreeSet<String> =
            crate::raw::keys(surface.and_then(|surface| get(surface, "entries")))
                .into_iter()
                .collect();
        let mut exits: BTreeSet<String> =
            crate::raw::keys(surface.and_then(|surface| get(surface, "exits")))
                .into_iter()
                .collect();
        for unlock in list(surface.and_then(|surface| get(surface, "unlocks"))) {
            if let Some(entry) = get(unlock, "entry")
                .filter(|entry| entry.truthy())
                .and_then(Value::as_str)
            {
                entries.insert(entry.to_string());
            }
            if let Some(exit) = get(unlock, "exit")
                .filter(|exit| exit.truthy())
                .and_then(Value::as_str)
            {
                exits.insert(exit.to_string());
            }
        }
        rows.insert(stance_name.to_string(), (entries, exits));
    }
    rows
}

/// Each `pad_left` record's stance, its one exit, and the name and drawing of its padded copy.
fn pad_left_targets(raw: &Value) -> Vec<(String, String, String, Bitmap)> {
    let stances = get(raw, "stances");
    let rows = stance_rows(raw);
    let first = items(stances)
        .next()
        .map(|(name, _)| name.to_string())
        .unwrap_or_default();
    let mut targets = Vec::new();
    for record in list(get(raw, "policy").and_then(|policy| get(policy, "pad_left"))) {
        let stance_name = text(get(record, "stance"))
            .filter(|name| !name.is_empty())
            .map(str::to_string)
            .unwrap_or_else(|| first.clone());
        let stance_raw = stances.and_then(|stances| get(stances, &stance_name));
        let exit_height = rows
            .get(&stance_name)
            .and_then(|(_, exits)| exits.iter().next().cloned())
            .unwrap_or_default();
        let by = int_of(get(record, "by"));
        let pad = " ".repeat(by.clamp(0, lint::MAX_PAD_LEFT) as usize);
        let padded = Bitmap {
            rows: as_tuple(stance_raw.and_then(|stance| get(stance, "bitmap")))
                .iter()
                .map(|row| format!("{pad}{row}"))
                .collect(),
            y_offset: opt_int(stance_raw.and_then(|stance| get(stance, "y_offset"))).unwrap_or(0),
        };
        targets.push((
            stance_name,
            exit_height,
            format!("padded-left-{by}"),
            padded,
        ));
    }
    targets
}

/// One rune's model from its file, with its groups resolved and its left-facing families expanded.
fn build_rune(
    context: &FileContext,
    classes: &OrderedMap<BTreeSet<String>>,
    by_trailing: &OrderedMap<Vec<String>>,
    modeled: &BTreeSet<&str>,
    warnings: &Warnings,
) -> Rune {
    let raw = &context.data;
    let pads = pad_left_targets(raw);
    let mut stances = OrderedMap::new();
    for (stance_name, stance_raw) in items(get(raw, "stances")) {
        let base = format!("stances.{stance_name}");
        let mut bitmaps: OrderedMap<Bitmap> = items(get(stance_raw, "bitmaps"))
            .map(|(name, drawing)| (name.to_string(), bitmap(drawing)))
            .collect();
        for (target, _height, name, padded) in &pads {
            if target == stance_name {
                bitmaps.insert(name.clone(), padded.clone());
            }
        }
        stances.insert(
            stance_name.to_string(),
            Stance {
                name: stance_name.to_string(),
                motion: text(get(stance_raw, "motion"))
                    .unwrap_or_default()
                    .to_string(),
                traits: as_tuple(get(stance_raw, "traits")),
                bitmap: bitmap(stance_raw),
                bitmaps,
                surface: surface(
                    get(stance_raw, "surface"),
                    context,
                    &format!("{base}.surface"),
                ),
            },
        );
    }
    let policy_raw = get(raw, "policy");
    let records = |kind: &str| -> Vec<PolicyRecord> {
        list(policy_raw.and_then(|policy| get(policy, kind)))
            .iter()
            .enumerate()
            .map(|(index, record)| {
                policy_record(
                    kind,
                    record,
                    context.provenance(format!("policy.{kind}[{index}]")),
                )
            })
            .collect()
    };
    let mut contract = records("contract");
    for (index, (record, (stance_name, height, name, _))) in
        list(policy_raw.and_then(|policy| get(policy, "pad_left")))
            .iter()
            .zip(&pads)
            .enumerate()
    {
        let mut projected = record.clone();
        if let Some(dict) = projected.as_dict_mut() {
            dict.insert(Value::str("by"), Value::None);
            dict.insert(Value::str("stance"), Value::str(stance_name.clone()));
            dict.insert(Value::str("exit"), Value::str(height.clone()));
            dict.insert(Value::str("bind"), Value::str(name.clone()));
        }
        contract.push(policy_record(
            "contract",
            &projected,
            context.provenance(format!("policy.pad_left[{index}]")),
        ));
    }
    let refuse = records("refuse");
    let prefer = records("prefer");
    let extend = records("extend");
    let resolve: Vec<PolicyRecord> = list(policy_raw.and_then(|policy| get(policy, "resolve")))
        .iter()
        .enumerate()
        .map(|(index, record)| resolve_record(context, record, &format!("policy.resolve[{index}]")))
        .collect();
    let groups =
        resolve::resolve_groups(context, policy_raw, classes, by_trailing, modeled, warnings);
    let policy = Policy {
        order: as_tuple(policy_raw.and_then(|policy| get(policy, "order"))),
        refuse,
        prefer,
        extend,
        contract,
        resolve,
        groups,
    };
    let mut seen_ids: Vec<(String, String)> = Vec::new();
    for kind in ["refuse", "prefer", "extend", "contract", "resolve"] {
        for record in policy.records(kind) {
            let Some(id) = &record.id else { continue };
            if let Some((_, earlier)) = seen_ids.iter().find(|(seen, _)| seen == id) {
                let path = record.provenance.as_ref().map_or_else(
                    || format!("policy.{kind}"),
                    |provenance| provenance.path.clone(),
                );
                context.error(
                    &path,
                    format!(
                        "record id {} is already used by {earlier} — ids are unique within a rune",
                        str_repr(id)
                    ),
                );
            } else if let Some(provenance) = &record.provenance {
                seen_ids.push((id.clone(), provenance.path.clone()));
            }
        }
    }
    let rune_name = text(get(raw, "rune")).unwrap_or_default().to_string();
    Rune {
        name: rune_name.clone(),
        codepoint: opt_int(get(raw, "codepoint")),
        sequence: if truthy(get(raw, "sequence")) {
            Some(as_tuple(get(raw, "sequence")))
        } else {
            None
        },
        ductus: items(get(raw, "ductus"))
            .map(|(name, prose)| {
                (
                    name.to_string(),
                    prose.as_str().unwrap_or_default().to_string(),
                )
            })
            .collect(),
        notes: opt_string(get(raw, "notes")),
        mono: get(raw, "mono").filter(|mono| mono.truthy()).map(bitmap),
        stances,
        policy,
        cosmetic: list(get(raw, "cosmetic"))
            .iter()
            .enumerate()
            .map(|(index, item)| CosmeticRecord {
                rune: rune_name.clone(),
                feature: text(get(item, "feature")).unwrap_or_default().to_string(),
                stance: text(get(item, "stance")).unwrap_or_default().to_string(),
                bitmap: bitmap(item),
                provenance: Some(context.provenance(format!("cosmetic[{index}]"))),
            })
            .collect(),
        kern: KernBlock {
            records: list(get(raw, "kern"))
                .iter()
                .enumerate()
                .map(|(index, item)| KernRecord {
                    rune: rune_name.clone(),
                    right: kern_follower(get(item, "right").unwrap_or(&Value::None)),
                    by: int_of(get(item, "by")),
                    stance: opt_string(get(item, "stance")),
                    entry: opt_string(get(item, "entry")),
                    bitmap: opt_string(get(item, "bitmap")),
                    why: opt_string(get(item, "why")),
                    provenance: Some(context.provenance(format!("kern[{index}]"))),
                })
                .collect(),
            inherits: OrderedMap::new(),
        },
    }
}

/// The resolves' checks that read the `against:` rune: it exists, it holds a prefer with the named id, and `pick:` names a stance of the letter it picks a cell of ([`picked_letters`]).
fn check_resolve_targets(
    runes: &OrderedMap<Rune>,
    contexts: &OrderedMap<&FileContext>,
    classes: &OrderedMap<BTreeSet<String>>,
) {
    for (name, rune) in runes.iter() {
        for record in &rune.policy.resolve {
            let Some((target_name, target_id)) = &record.against else {
                continue;
            };
            let path = record
                .provenance
                .as_ref()
                .map_or("policy.resolve".to_string(), |provenance| {
                    provenance.path.clone()
                });
            let context = contexts.get(name).expect("every rune has a context");
            let Some(target) = runes.get(target_name) else {
                context.error(
                    &path,
                    format!(
                        "resolve names unknown rune {} in against:",
                        str_repr(target_name)
                    ),
                );
                continue;
            };
            let pick = record.pick.iter().flatten();
            if let Some(stance) = pick
                .filter(|(key, _)| key == "stance")
                .find_map(|(_, value)| value.as_str())
            {
                let letters = picked_letters(rune, target, record, classes);
                if !letters.iter().any(|rune| rune.stances.contains_key(stance)) {
                    let known: Vec<String> = letters
                        .iter()
                        .map(|rune| {
                            let stances: Vec<&str> = rune.stances.keys().collect();
                            format!(
                                "{}, whose stances are {}",
                                rune.name,
                                str_list_repr(&stances)
                            )
                        })
                        .collect();
                    context.error(
                        &format!("{path}.pick.stance"),
                        format!(
                            "stance {} is no stance of {}: a pick: is the cell of the first of the two letters",
                            str_repr(stance),
                            known.join("; nor of ")
                        ),
                    );
                }
            }
            let Some(target_id) = target_id else {
                continue;
            };
            let kind = ["prefer", "refuse", "extend", "contract", "resolve"]
                .into_iter()
                .find(|kind| {
                    target
                        .policy
                        .records(kind)
                        .iter()
                        .any(|other| other.id.as_deref() == Some(target_id))
                });
            match kind {
                Some("prefer") => {}
                Some(kind) => context.error(
                    &format!("{path}.against.id"),
                    format!("resolve's against: names {target_name}'s {kind} record {}, and a resolve settles only a conflict between two prefers: name the prefer that conflicts", str_repr(target_id)),
                ),
                None => context.error(
                    &path,
                    format!("resolve's against: names no record — {target_name} has no record with id {}", str_repr(target_id)),
                ),
            }
        }
    }
}

/// The runes whose cell the resolve's `pick:` may be. The kernel (`Engine::apply_resolution`) reads a resolve's `when:` and its `pick:` from the first of the two letters, whichever letter's file holds it: this rune is the first where the `right:` condition can be the `against:` rune, and the `against:` rune is the first where it can be this one. A condition that can be both, or neither, leaves both.
fn picked_letters<'a>(
    rune: &'a Rune,
    target: &'a Rune,
    record: &PolicyRecord,
    classes: &OrderedMap<BTreeSet<String>>,
) -> Vec<&'a Rune> {
    if rune.name == target.name {
        return vec![rune];
    }
    let follows = |follower: &Rune| {
        let right = record.when.right.as_ref();
        right.is_none_or(|right| may_be(right, &follower.name, rune, classes))
    };
    match (follows(target), follows(rune)) {
        (true, false) => vec![rune],
        (false, true) => vec![target],
        _ => vec![rune, target],
    }
}

/// Whether a right condition of `owner`'s may match the letter `name`, by its families, its classes and the `except:` entries that name nothing but letters.
fn may_be(
    condition: &Condition,
    name: &str,
    owner: &Rune,
    classes: &OrderedMap<BTreeSet<String>>,
) -> bool {
    let named = |condition: &Condition| {
        (condition.family.is_empty() || condition.family.iter().any(|family| family == name))
            && condition.klass.iter().all(|class| {
                let members = classes.get(class);
                let members = members.or_else(|| owner.policy.groups.get(class));
                members.is_none_or(|members| members.contains(name))
            })
    };
    let only_letters = |atom: &Condition| {
        atom.stroke.is_none()
            && atom.is_token.is_none()
            && atom.except.is_empty()
            && atom.then.is_none()
    };
    condition.is_token.is_none()
        && named(condition)
        && !condition
            .except
            .iter()
            .any(|atom| only_letters(atom) && named(atom))
}

/// A warning for each membership two rune-local groups share.
fn flag_duplicate_groups(runes: &OrderedMap<Rune>, warnings: &Warnings) {
    let mut seen: Vec<(&BTreeSet<String>, Vec<String>)> = Vec::new();
    for (name, rune) in runes.iter() {
        for (group_name, members) in rune.policy.groups.iter() {
            let owner = format!("{name}.{group_name}");
            match seen.iter_mut().find(|(known, _)| *known == members) {
                Some(entry) => entry.1.push(owner),
                None => seen.push((members, vec![owner])),
            }
        }
    }
    for (_, owners) in seen {
        if owners.len() > 1 {
            warnings.borrow_mut().push(format!(
                "rune-local groups with identical membership across files: {}; candidates for one predicate class in glyph_data/script.yaml, which holds the only sets shared across runes",
                owners.join(", ")
            ));
        }
    }
}

/// `switch_runes()` over the switch's value: the names it lists, sorted, without repeats or blanks.
pub fn switch_runes(value: &str) -> Vec<String> {
    let names: BTreeSet<String> = value
        .split(',')
        .map(|name| crate::pyvalue::strip(name).to_string())
        .filter(|name| !name.is_empty())
        .collect();
    names.into_iter().collect()
}

/// `narrowed(spec, names)`.
pub fn narrowed(mut spec: ResolvedSpec, names: &[String]) -> Result<ResolvedSpec, SpecLoadError> {
    let wanted: BTreeSet<&String> = names.iter().collect();
    if wanted.is_empty() {
        return Err(SpecLoadError::single(RUNES_ENV, "", "names no runes"));
    }
    let unknown: Vec<&str> = wanted
        .iter()
        .filter(|name| !spec.runes.contains_key(name))
        .map(|name| name.as_str())
        .collect();
    if !unknown.is_empty() {
        return Err(SpecLoadError::single(
            RUNES_ENV,
            "",
            format!(
                "names runes the store does not hold: {}",
                unknown.join(", ")
            ),
        ));
    }
    let stranded: Vec<&str> = wanted
        .iter()
        .filter(|name| {
            spec.runes
                .get(name)
                .and_then(|rune| rune.sequence.as_ref())
                .is_some_and(|sequence| {
                    !sequence.is_empty() && !sequence.iter().all(|member| wanted.contains(member))
                })
        })
        .map(|name| name.as_str())
        .collect();
    if !stranded.is_empty() {
        return Err(SpecLoadError::single(
            RUNES_ENV,
            "",
            format!(
                "names ligatures without every component they name: {}",
                stranded.join(", ")
            ),
        ));
    }
    let before = spec.runes.len();
    spec.runes
        .retain(|name, _| wanted.iter().any(|wanted| wanted.as_str() == name));
    spec.narrowed = spec.narrowed || spec.runes.len() < before;
    Ok(spec)
}
