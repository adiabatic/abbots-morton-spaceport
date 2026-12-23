//! `ams-build` is the command-line binary of the build crate. The crate sits beside the kernel crate (`engine/kernel-rs`), which it links by path for settlement, the late-formation guard and the kern stage's resolution, and the sweep crate (`engine/sweep-rs`). It answers the two author-facing settlement questions, `explain` and `probe`, and runs everything a build does once its tables are written, `after-tables` (`run_build._run_glyph_chain`, through `engine/pipeline/after_tables_exec.py`). Its manifest, lock and sources are build-side code, in the `pipeline_code` component and the tables' stamp (`fingerprint.build_crate_paths`), but not in the table build's code (`run_build.table_build_code_paths`), which no glyph-chain edit can change. `engine/pipeline/build_exec.py` builds and runs it, `python -m engine.pipeline.explain` and `engine/tools/probe.py` run its two subcommands over the rune files' dump (`build_exec.run_command_line`), `make build-build` compiles the release binary, and `make build-check` is its gate.
//!
//! The CLI follows the kernel's: positional arguments, flags scanned by hand, and stdout carrying the answer and nothing else. Each subcommand reads an `ams-spec/1` dump (`kernel_io.write_spec`, [`ams_kernel::parse::parse_spec`]), and `explain` and `probe` settle in process ([`settle`]). The engine runs in the default modes less the ones `--candidacy-prospect` and `--follower-prefer-slots-off` turn off: the simulated prospect and the shifted follower prefer slots, which `AMS_SIMULATED_PROSPECT=0` and `AMS_FOLLOWER_PREFER_SLOTS=0` turn off for the Python side, the two command lines above included. A mode flag given twice is given once.
//!
//! Every argument that starts with `-` is a flag; no sequence, window or feature name starts with one.
//!
//! - `ams-build explain <spec> <sequence>… [--features <list> | --features=<list>]… [--candidacy-prospect] [--follower-prefer-slots-off]` settles each sequence under the configuration the features name, and writes each one's report ([`explain`]) and a newline, with a blank line between two reports. A sequence's positions are separated by colons, each a family's name, a boundary token's name or a code point: hexadecimal after an optional `U+` or `0x` ([`text::parse_sequence`]). A list is feature names separated by commas, an empty name skipped, and `--features` may be given more than once, its lists joined; a `--features` with a space takes the next argument as its list.
//! - `ams-build probe <spec> <window>… [--features <list> | --features=<list>]… [--candidacy-prospect] [--follower-prefer-slots-off]` settles each window in every configuration [`probe::CONFIGS`] names, the settlement configurations and the isolated overlay, or, with `--features`, under the one combination of sets its lists name together, whether or not the build has a table for it, and writes one block per window ([`probe`]). An empty list alone names the default configuration. A window is colon-separated code points, read after uppercasing ([`text::parse_window`]).
//! - `ams-build readback <request>` re-parses a compiled font and holds it to the read-back plan its emission made, and the glyph-facts sidecar to its glyph order, and answers on stdout ([`readback`], whose docs give the request, the answer and its errors). It reads no spec. A scratch build runs it after its compile (`engine/pipeline/readback_exec.py`), and a build runs the same check inside `after-tables`.
//! - `ams-build compile <request> [--timings]` compiles a font from the runes' glyph records its request carries and the glyph files it names, its layout tables from the font's feature file, the Latin features those files give and the Quikscript feature code the request names ([`layout`], with the settlement lookup dispatched by [`pack_gsub`]), writes Regular and Bold and the feature file, and answers on stdout ([`compile`], whose docs give the request, the files, the answer and its errors); Mono takes Departure Mono's glyphs and layout tables ([`departure`]), and a kern request recompiles the rune kern lookups of fonts it wrote ([`kern_compile`]). `engine/pipeline/compile_exec.py` writes its requests for the fonts a build does not compile inside `after-tables`: Mono and Junior, the scratch build's, the tests' and the review app's live kern preview.
//! - `ams-build glyph-chain <spec> <request> [--timings]` mints the build's glyphs over the tables the request names, runs the kern stage, the defect gates and the glyph-facts sidecar, and, when the request asks for it, the emission of the rune feature text and its read-back plan ([`emit`]), writes the files the request names, and answers on stdout ([`glyph_chain`], whose docs give the request, the files, the answer and its errors). It settles no text, and the late-formation guard the emission asks fixes its own modes, so it takes no mode flag.
//! - `ams-build kern-inventory <spec> <request> [--settle-answers=<path>] [--candidacy-prospect] [--follower-prefer-slots-off] [--timings] [--kern-request]` builds the kern inventory, `kern-inventory.json`, over the tables the request names, and answers on stdout ([`kern_inventory`], whose docs give the request, the run, the answer and its errors). The crate's command-line tests run it; a build builds its inventory inside `after-tables`.
//! - `ams-build after-tables <spec> <request> [--candidacy-prospect] [--follower-prefer-slots-off] [--timings]` runs in one process what a build runs once its tables are written: the glyph chain with its emission and compile, the chain's other files, read-back of the fonts from their files, and the kern inventory over the cells the chain minted, and answers on stdout ([`after_tables`], whose docs give the request, the run, the lines, the answer and its errors).
//! - `ams-build build-tables <request> [--timings]` runs one table build: the kernel's `build-tables` process with its pipes, each configuration's windows rows and head file written beside the last build's, or the tables on disk re-stamped when nothing has moved since the last green run; and answers on stdout. `ams-build build-tables --settle <request>` writes the record the next build reuses the tables by, once the caller's run is green ([`table_build`], whose docs give both requests, the run, the rule for a stop signal, the answers and the errors).
//! - `ams-build table-gates <request> [--timings]` runs the checks a build makes of its tables alone: the string replay, the rule witnesses and the shipped-order walks, each in processes of the kernel, writes their summaries beside the tables and answers on stdout. `ams-build table-gates --plan <request>` answers which texts the replay would walk and runs nothing ([`table_gates`], whose docs give the request, the run, the lines, the answers and the errors).
//! - `ams-build ligature-outgoing <request> [--settle-answers=<path>] [--timings]` checks that each ligature stance keeps its trailing component's outgoing joins, over the declarations in the rune files, and answers on stdout ([`outgoing`]).
//! - `ams-build run <request>` makes a whole build in this one process: the outgoing check, the tables or their reuse, and beside each other the checks of the tables alone and everything `after-tables` makes and reads back, with the shipped order handed from one to the other in memory; and answers one JSON line with the first red in the serial order, the pipeline summary and the record to settle ([`run_build`]'s module docs).
//! - `ams-build check-sets <spec> <derived spec> [<table directory>]` checks the spec the table for every combination of the stylistic sets is built over, in which each state of a letter's sets is a letter of its own, against the spec it was derived from, and answers with one line naming the sets and the letters they change ([`set_projection`], whose docs give what is proved). Given the directory of the table built over that spec, it also checks that the table answers every text someone can type ([`set_table`]), and answers with a second line. A fault exits 1 with every fault on a line of its own, or for a table with the first few of each kind. No build runs it.
//!
//! No subcommand has a help flag: `-h` and `--help` are unknown flags, as they are for the kernel's and the sweep's binaries.
//!
//! A usage mistake exits 2 with the usage on stderr and nothing on stdout: a missing spec, sequence, window or request, a `glyph-chain`, `readback` or `compile` argument past its request, an argument that is not valid Unicode, and, each named on the line before the usage, a flag the subcommand does not spell (`ams-build: unknown flag <flag>`), a `--features` with no list after it or a flag in its list's place (`ams-build: --features takes a list of feature names after it`), and a probe argument that is not a window (`ams-build: not a codepoint window: <window>`, the argument uppercased).
//!
//! Bad input exits 1 with `ams-build: ` and a message on stderr and nothing on stdout. For `explain` and `probe` the message is one line but for an E-INCOMPARABLE refusal, whose engine message goes on to the example window and the candidates and ends in a paste-ready `resolve:` stub for each missing resolve, or in what to change in the resolves that conflict. The messages are:
//!
//! - `<spec>: <error>` for a spec that cannot be read, with the system's error, or parsed, with the parser's;
//! - `cannot parse sequence position '<position>': not a qs-name, boundary token, or hex codepoint` for an explain position that is none of the three kinds, the position as given ([`text::parse_sequence`]);
//! - the tokenizer's three, for a code point no text can hold ([`text`]): `U+<hex> is not in the registry`, `U+<hex> (<family>) is registered but not modeled in this spec`, and `U+<hex> (<name>) is a boundary token no text can hold, since it names no boundary kind`;
//! - `<spec>: <feature> is a feature this spec never mentions`, for a configuration under which a letter settles;
//! - `<spec>: <engine message>` for a formation question the guard cannot answer;
//! - the engine's message as it stands for a window it refuses (`E-AMBIGUOUS: …`, `E-INCOMPARABLE: …`, `E-UNACCEPTED-EXIT: …`, or another message for a window with no candidate).
//!
//! Every text of a run settles before anything is written, so a run writes its answer whole or not at all, and fails on its first error in the order [`settle`] gives. `glyph-chain`'s own errors are its module's ([`glyph_chain`]).

// Unsafe code is denied in every module but the two that call the C library, [`peak`] for this process's peak memory and [`kernel_proc`] for the kernel's processes, their pipes and the stop signals, which allow it there.
#![deny(unsafe_code)]

mod after_tables;
mod assembly;
mod cff;
mod cff_write;
mod combinations;
mod compile;
mod defects;
mod departure;
mod emit;
mod emit_gpos;
mod emit_gsub;
mod explain;
mod fea_guard;
#[cfg(test)]
mod fixture;
mod font_data;
mod font_names;
mod font_tables;
mod geometry;
mod glyph_chain;
mod glyph_facts;
mod gzip;
mod junior;
mod kern_compile;
mod kern_inventory;
mod kern_stage;
mod kernel_proc;
mod latin_fea;
mod layout;
mod literals;
mod markers;
mod mint;
mod otf;
mod otf_tables;
mod outgoing;
mod outline;
mod pack_gsub;
mod peak;
mod probe;
mod pyjson;
mod readback;
mod readback_bold;
mod readback_gpos;
mod readback_intent;
mod readback_settle;
mod run_build;
mod set_projection;
mod set_table;
mod settle;
mod surface;
mod sweep_facts;
mod table_build;
mod table_gates;
mod tables;
mod text;
mod view;
mod windows_parts;

use std::io::Write;
use std::path::Path;
use std::process::ExitCode;

use ams_kernel::index::SpecIndex;

use crate::settle::{Modes, Request, Settler};

const USAGE: &str = "usage: ams-build explain <spec> <sequence>... [--features a,b | --features=a,b]... [--candidacy-prospect] [--follower-prefer-slots-off]\n       ams-build probe <spec> <window>... [--features a,b | --features=a,b]... [--candidacy-prospect] [--follower-prefer-slots-off]\n       ams-build glyph-chain <spec> <request> [--timings]\n       ams-build readback <request>\n       ams-build compile <request> [--timings]\n       ams-build kern-inventory <spec> <request> [--settle-answers=<path>] [--candidacy-prospect] [--follower-prefer-slots-off] [--timings] [--kern-request]\n       ams-build after-tables <spec> <request> [--candidacy-prospect] [--follower-prefer-slots-off] [--timings]\n       ams-build build-tables <request> [--timings]\n       ams-build build-tables --settle <request>\n       ams-build table-gates <request> [--timings]\n       ams-build table-gates --plan <request>\n       ams-build ligature-outgoing <request> [--settle-answers=<path>] [--timings]\n       ams-build run <request>\n       ams-build check-sets <spec> <derived spec> [<table directory>]";

/// How a run ends: an answer on stdout, a usage mistake with the line that names it if any, or an error with its message.
enum Failure {
    Usage(Option<String>),
    Error(String),
}

fn main() -> ExitCode {
    let Ok(arguments) = std::env::args_os()
        .skip(1)
        .map(std::ffi::OsString::into_string)
        .collect::<Result<Vec<String>, _>>()
    else {
        return usage(None);
    };
    let Some((command, rest)) = arguments.split_first() else {
        return usage(None);
    };
    let outcome = match command.as_str() {
        "explain" => plan_explain(rest).and_then(|plan| run_explain(&plan)),
        "probe" => plan_probe(rest).and_then(|plan| run_probe(&plan)),
        "readback" => match (rest.iter().find(|argument| argument.starts_with('-')), rest) {
            (Some(flag), _) => Err(unknown_flag(flag)),
            (None, [request]) => readback::run(request).map_err(Failure::Error),
            (None, _) => Err(Failure::Usage(None)),
        },
        "compile" => {
            return match plan_compile(rest).and_then(|plan| run_compile(&plan)) {
                Ok(()) => ExitCode::SUCCESS,
                Err(Failure::Usage(line)) => usage(line),
                Err(Failure::Error(message)) => {
                    eprintln!("ams-build: {message}");
                    ExitCode::from(1)
                }
            };
        }
        "check-sets" => match (rest.iter().find(|argument| argument.starts_with('-')), rest) {
            (Some(flag), _) => Err(unknown_flag(flag)),
            (None, [original, derived]) => run_check_sets(original, derived, None),
            (None, [original, derived, tables]) => run_check_sets(original, derived, Some(tables)),
            (None, _) => Err(Failure::Usage(None)),
        },
        "kern-inventory" => return kern_inventory::main(rest),
        "after-tables" => return after_tables::main(rest),
        "build-tables" => return table_build::main(rest).unwrap_or_else(usage),
        "table-gates" => return table_gates::main(rest).unwrap_or_else(usage),
        "ligature-outgoing" => return outgoing::main(rest).unwrap_or_else(usage),
        "run" => return run_build::main(rest).unwrap_or_else(usage),
        "sweep-facts" => return sweep_facts::main(rest),
        "glyph-chain" => {
            return match plan_glyph_chain(rest).and_then(|plan| run_glyph_chain(&plan)) {
                Ok(()) => ExitCode::SUCCESS,
                Err(Failure::Usage(line)) => usage(line),
                Err(Failure::Error(message)) => {
                    eprintln!("ams-build: {message}");
                    ExitCode::from(1)
                }
            };
        }
        _ => Err(Failure::Usage(None)),
    };
    match outcome.and_then(|out| write_out(&out).map_err(Failure::Error)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(Failure::Usage(line)) => usage(line),
        Err(Failure::Error(message)) => {
            eprintln!("ams-build: {message}");
            ExitCode::from(1)
        }
    }
}

fn usage(line: Option<String>) -> ExitCode {
    if let Some(line) = line {
        eprintln!("ams-build: {line}");
    }
    eprintln!("{USAGE}");
    ExitCode::from(2)
}

/// Turns off the mode a mode flag names and returns true, or returns false for any other argument. A flag given again changes nothing.
fn mode_flag(argument: &str, modes: &mut Modes) -> bool {
    match argument {
        "--candidacy-prospect" => modes.simulated_prospect = false,
        "--follower-prefer-slots-off" => modes.follower_prefer_slots = false,
        _ => return false,
    }
    true
}

/// The feature list an argument gives, `--features <list>`, whose list is the next of `arguments`, or `--features=<list>`; `None` for any other argument. A `--features` with no list or with a flag in its place is a usage mistake.
fn feature_list<'a>(
    argument: &'a str,
    arguments: &mut std::slice::Iter<'a, String>,
) -> Result<Option<Vec<String>>, Failure> {
    let list = if argument == "--features" {
        match arguments.next() {
            Some(list) if !list.starts_with('-') => Some(list.as_str()),
            _ => {
                return Err(Failure::Usage(Some(
                    "--features takes a list of feature names after it".to_owned(),
                )));
            }
        }
    } else {
        argument.strip_prefix("--features=")
    };
    Ok(list.map(|list| {
        list.split(',')
            .filter(|name| !name.is_empty())
            .map(str::to_owned)
            .collect()
    }))
}

/// The usage mistake of a flag the subcommand does not spell.
fn unknown_flag(argument: &str) -> Failure {
    Failure::Usage(Some(format!("unknown flag {argument}")))
}

/// What `explain` was asked for.
struct ExplainPlan<'a> {
    spec: &'a str,
    sequences: Vec<&'a str>,
    features: Vec<String>,
    modes: Modes,
}

/// Reads `explain`'s arguments: the spec and at least one sequence, any number of feature lists, each `--features <list>` or `--features=<list>`, and the mode flags.
fn plan_explain(rest: &[String]) -> Result<ExplainPlan<'_>, Failure> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut features: Vec<String> = Vec::new();
    let mut modes = Modes::default();
    let mut arguments = rest.iter();
    while let Some(argument) = arguments.next() {
        if let Some(list) = feature_list(argument, &mut arguments)? {
            features.extend(list);
            continue;
        }
        if mode_flag(argument, &mut modes) {
            continue;
        }
        if argument.starts_with('-') {
            return Err(unknown_flag(argument));
        }
        positionals.push(argument);
    }
    let Some((spec, sequences)) = positionals.split_first() else {
        return Err(Failure::Usage(None));
    };
    if sequences.is_empty() {
        return Err(Failure::Usage(None));
    }
    Ok(ExplainPlan {
        spec,
        sequences: sequences.to_vec(),
        features,
        modes,
    })
}

/// What `probe` was asked for: the windows' arguments uppercased, beside their code points, and the features of each configuration to probe them in.
struct ProbePlan<'a> {
    spec: &'a str,
    configs: Vec<Vec<String>>,
    windows: Vec<(String, Vec<literals::Codepoint>)>,
    modes: Modes,
}

/// Reads `probe`'s arguments: the spec, at least one window, any number of feature lists, which together name one combination of sets, and the mode flags. Every window is read here, before the spec, so a usage mistake does not depend on the spec.
fn plan_probe(rest: &[String]) -> Result<ProbePlan<'_>, Failure> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut features: Option<Vec<String>> = None;
    let mut modes = Modes::default();
    let mut arguments = rest.iter();
    while let Some(argument) = arguments.next() {
        if let Some(list) = feature_list(argument, &mut arguments)? {
            features.get_or_insert_default().extend(list);
            continue;
        }
        if mode_flag(argument, &mut modes) {
            continue;
        }
        if argument.starts_with('-') {
            return Err(unknown_flag(argument));
        }
        positionals.push(argument);
    }
    let Some((spec, entries)) = positionals.split_first() else {
        return Err(Failure::Usage(None));
    };
    let mut windows = Vec::with_capacity(entries.len());
    for entry in entries {
        let entry = entry.to_uppercase();
        let Some(codepoints) = text::parse_window(&entry) else {
            return Err(Failure::Usage(Some(format!(
                "not a codepoint window: {entry}"
            ))));
        };
        windows.push((entry, codepoints));
    }
    if windows.is_empty() {
        return Err(Failure::Usage(None));
    }
    let configs = match features {
        Some(features) => vec![features],
        None => probe::CONFIGS.map(probe::features_for_config).to_vec(),
    };
    Ok(ProbePlan {
        spec,
        configs,
        windows,
        modes,
    })
}

/// Reads and indexes the spec dump.
fn read_index(path: &str) -> Result<SpecIndex, Failure> {
    let text = std::fs::read_to_string(path)
        .map_err(|error| Failure::Error(format!("{path}: {error}")))?;
    let spec = ams_kernel::parse::parse_spec(&text)
        .map_err(|error| Failure::Error(format!("{path}: {error}")))?;
    Ok(SpecIndex::new(spec))
}

fn run_explain(plan: &ExplainPlan<'_>) -> Result<String, Failure> {
    let index = read_index(plan.spec)?;
    let mut requests = Vec::with_capacity(plan.sequences.len());
    for sequence in &plan.sequences {
        let codepoints = text::parse_sequence(&index, sequence).map_err(Failure::Error)?;
        requests.push(Request::new(codepoints, &plan.features));
    }
    let answers = Settler::new(&index, plan.spec, plan.modes)
        .settle(&requests)
        .map_err(Failure::Error)?;
    let reports: Vec<String> = requests
        .iter()
        .zip(&answers)
        .map(|(request, outcomes)| {
            explain::render(&index, &request.codepoints, &request.features, outcomes)
        })
        .collect();
    Ok(format!("{}\n", reports.join("\n\n")))
}

fn run_probe(plan: &ProbePlan<'_>) -> Result<String, Failure> {
    let index = read_index(plan.spec)?;
    let requests: Vec<Request> = plan
        .windows
        .iter()
        .flat_map(|(_, codepoints)| {
            plan.configs
                .iter()
                .map(|features| Request::new(codepoints.clone(), features))
        })
        .collect();
    let answers = Settler::new(&index, plan.spec, plan.modes)
        .settle(&requests)
        .map_err(Failure::Error)?;
    let mut out = String::new();
    for ((window, _), reports) in plan.windows.iter().zip(answers.chunks(plan.configs.len())) {
        out.push_str(&probe::render_window(
            &index,
            window,
            &plan.configs,
            reports,
        ));
    }
    Ok(out)
}

/// Checks the spec derived for every combination of the sets against the original one, and the table built over it where its directory is given, and answers what each was checked over.
fn run_check_sets(
    original: &str,
    derived: &str,
    tables: Option<&String>,
) -> Result<String, Failure> {
    let original = read_index(original)?;
    let passed = set_projection::check(&original, &read_index(derived)?)
        .map_err(|faults| Failure::Error(faults.to_string()))?;
    let mut out = format!("{passed}\n");
    if let Some(tables) = tables {
        let table =
            set_table::check(&original, &passed.sets, Path::new(tables)).map_err(Failure::Error)?;
        out.push_str(&format!("{table}\n"));
    }
    Ok(out)
}

/// What `glyph-chain` was asked for.
struct GlyphChainPlan<'a> {
    spec: &'a str,
    request: &'a str,
    timings: bool,
}

/// Reads `glyph-chain`'s arguments: the spec, the request and `--timings`, given once or more.
fn plan_glyph_chain(rest: &[String]) -> Result<GlyphChainPlan<'_>, Failure> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut timings = false;
    for argument in rest {
        if argument == "--timings" {
            timings = true;
            continue;
        }
        if argument.starts_with('-') {
            return Err(unknown_flag(argument));
        }
        positionals.push(argument);
    }
    let [spec, request] = positionals.as_slice() else {
        return Err(Failure::Usage(None));
    };
    Ok(GlyphChainPlan {
        spec,
        request,
        timings,
    })
}

/// Runs the chain, writes the files the request names, then the answer, then the timings when asked.
fn run_glyph_chain(plan: &GlyphChainPlan<'_>) -> Result<(), Failure> {
    let mut timings = glyph_chain::Timings::default();
    let outcome =
        glyph_chain::run(plan.spec, plan.request, &mut timings).map_err(Failure::Error)?;
    for (path, contents) in &outcome.files {
        glyph_chain::write_output(path, contents).map_err(Failure::Error)?;
    }
    let compiled: Vec<(&str, &[u8])> = outcome
        .compiled
        .iter()
        .map(|(path, bytes)| (path.as_str(), bytes.as_slice()))
        .collect();
    compile::write_files(&compiled).map_err(Failure::Error)?;
    write_out(&outcome.answer).map_err(Failure::Error)?;
    if plan.timings {
        let mut stderr = std::io::stderr().lock();
        stderr
            .write_all(timings.text().as_bytes())
            .and_then(|()| stderr.flush())
            .map_err(|error| Failure::Error(format!("stderr: {error}")))?;
    }
    Ok(())
}

/// What `compile` was asked for.
struct CompilePlan<'a> {
    request: &'a str,
    timings: bool,
}

/// Reads `compile`'s arguments: the request and `--timings`, given once or more.
fn plan_compile(rest: &[String]) -> Result<CompilePlan<'_>, Failure> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut timings = false;
    for argument in rest {
        if argument == "--timings" {
            timings = true;
            continue;
        }
        if argument.starts_with('-') {
            return Err(unknown_flag(argument));
        }
        positionals.push(argument);
    }
    let [request] = positionals.as_slice() else {
        return Err(Failure::Usage(None));
    };
    Ok(CompilePlan { request, timings })
}

/// Runs the compile, which writes the fonts, then writes the answer, then the timings when asked.
fn run_compile(plan: &CompilePlan<'_>) -> Result<(), Failure> {
    let mut timings = compile::Timings::default();
    let ran = compile::run(plan.request, &mut timings).map_err(Failure::Error)?;
    write_out(&ran.answer).map_err(Failure::Error)?;
    let mut notes = String::new();
    for warning in &ran.warnings {
        notes.push_str(&format!("[warn] the feature text: {warning}\n"));
    }
    if plan.timings {
        notes.push_str(&timings.text());
    }
    if !notes.is_empty() {
        let mut stderr = std::io::stderr().lock();
        stderr
            .write_all(notes.as_bytes())
            .and_then(|()| stderr.flush())
            .map_err(|error| Failure::Error(format!("stderr: {error}")))?;
    }
    Ok(())
}

fn write_out(text: &str) -> Result<(), String> {
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(text.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    /// The line a usage mistake names before the usage, or `None` for a plan that read or a bare usage mistake.
    fn reason<T>(plan: Result<T, Failure>) -> Option<String> {
        match plan {
            Err(Failure::Usage(line)) => line,
            _ => None,
        }
    }

    /// An explain line names its spec and one or more sequences; `--features <list>` and `--features=<list>` add to one list however often either is given, and a mode flag turns its mode off however often it is given.
    #[test]
    fn an_explain_line_names_its_spec_its_sequences_and_its_configuration() {
        let line = words(&[
            "spec.json",
            "qsMay:qsIt",
            "--features=ss03,,ss05",
            "U+E650",
            "--features",
            "ss02",
            "--candidacy-prospect",
            "--candidacy-prospect",
        ]);
        let Ok(plan) = plan_explain(&line) else {
            panic!("a whole command line");
        };
        assert_eq!(plan.spec, "spec.json");
        assert_eq!(plan.sequences, ["qsMay:qsIt", "U+E650"]);
        assert_eq!(plan.features, ["ss03", "ss05", "ss02"]);
        assert!(!plan.modes.simulated_prospect && plan.modes.follower_prefer_slots);
    }

    /// Every argument that starts with `-` is a flag, and one the subcommand does not spell, a help flag and a negative-looking argument among them, is a usage mistake that names it; so is a `--features` with no list or with a flag in the list's place, and a missing spec or sequence.
    #[test]
    fn a_malformed_explain_line_is_refused() {
        assert!(matches!(
            plan_explain(&words(&["spec.json"])),
            Err(Failure::Usage(None))
        ));
        assert!(matches!(
            plan_explain(&words(&[])),
            Err(Failure::Usage(None))
        ));
        for stray in [
            "--bogus",
            "-x",
            "-E650",
            "-",
            "-1",
            "-1x",
            "-h",
            "--help",
            "--feat=ss03",
        ] {
            let line = words(&["spec.json", "E650", stray]);
            assert_eq!(
                reason(plan_explain(&line)),
                Some(format!("unknown flag {stray}")),
                "{stray}"
            );
        }
        for stray in [
            &["--features"][..],
            &["--features", "--bogus"],
            &["--features", "-1x"],
        ] {
            let mut line = words(&["spec.json", "E650"]);
            line.extend(words(stray));
            assert_eq!(
                reason(plan_explain(&line)).as_deref(),
                Some("--features takes a list of feature names after it"),
                "{stray:?}"
            );
        }
    }

    /// A probe line with no `--features` probes every configuration; its feature lists together name one combination, and an empty list names the default configuration.
    #[test]
    fn a_probe_line_names_one_combination_or_probes_them_all() {
        let configs = |rest: &[&str]| {
            let mut line = words(&["spec.json", "E665"]);
            line.extend(words(rest));
            match plan_probe(&line) {
                Ok(plan) => plan.configs,
                Err(_) => panic!("a whole command line"),
            }
        };
        assert_eq!(configs(&[]).len(), probe::CONFIGS.len());
        assert_eq!(
            configs(&["--features", "ss07,ss03", "--features=ss04"]),
            [words(&["ss07", "ss03", "ss04"])]
        );
        assert_eq!(configs(&["--features="]), [Vec::<String>::new()]);
        assert_eq!(
            reason(plan_probe(&words(&["spec.json", "E665", "--features"]))).as_deref(),
            Some("--features takes a list of feature names after it")
        );
    }

    /// A probe line's windows are uppercased and read before the spec; an argument that is not a window and a flag the subcommand does not spell are usage mistakes that name them.
    #[test]
    fn a_probe_line_reads_its_windows_first() {
        let line = words(&["spec.json", "e665:u+e670", "--follower-prefer-slots-off"]);
        let Ok(plan) = plan_probe(&line) else {
            panic!("a whole command line");
        };
        assert_eq!(plan.windows[0].0, "E665:U+E670");
        assert!(!plan.modes.follower_prefer_slots);
        assert_eq!(
            reason(plan_probe(&words(&["spec.json", "E665", "qsMay"]))).as_deref(),
            Some("not a codepoint window: QSMAY")
        );
        assert_eq!(
            reason(plan_probe(&words(&["spec.json", "E665", "--bogus"]))).as_deref(),
            Some("unknown flag --bogus")
        );
        assert!(matches!(
            plan_probe(&words(&["spec.json"])),
            Err(Failure::Usage(None))
        ));
    }
}
