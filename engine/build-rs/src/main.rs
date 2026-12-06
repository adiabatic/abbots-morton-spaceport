//! `ams-build` is the command-line binary of the build crate. The crate sits beside the kernel crate (`engine/kernel-rs`), which it links by path for settlement and the late-formation guard, and the sweep crate (`engine/sweep-rs`). It answers the two author-facing settlement questions, `explain` and `probe`; the build does not run it. Its sources are outside every build stamp (`fingerprint.pipeline_code_paths`, `run_build.table_build_code_paths`), so an edit here moves no build. `engine/tools/build_exec.py` builds and runs it, `make build-build` compiles the release binary, and `make build-check` is its gate.
//!
//! The CLI follows the kernel's: positional arguments, flags scanned by hand, and stdout carrying the answer and nothing else. Each subcommand reads an `ams-spec/1` dump (`kernel_io.write_spec`, [`ams_kernel::parse::parse_spec`]) and settles in process ([`settle`]). The engine runs in the default modes less the ones `--candidacy-prospect` and `--follower-prefer-slots-off` turn off, each accepted at most once: the simulated prospect and the shifted follower prefer slots, which `AMS_SIMULATED_PROSPECT=0` and `AMS_FOLLOWER_PREFER_SLOTS=0` turn off for the Python side.
//!
//! - `ams-build explain <spec> <sequence>… [--features <list> | --features=<list>]… [--candidacy-prospect] [--follower-prefer-slots-off]` settles each sequence under the configuration the features name, and writes each one's report ([`explain`]) and a newline, with a blank line between two reports. A sequence's positions are separated by colons, each a family's name, a boundary token's name or hexadecimal ([`text::parse_sequence`]). A list is feature names separated by commas, an empty name skipped, and `--features` may be given more than once, its lists joined; a `--features` with a space takes the next argument as its list, which must not itself read as a flag. An argument that starts with `-` is a sequence when it is `-` alone, when the `-` is followed by a decimal digit of any script or by `.` and one ([`literals::decimal_value`]), as in `-1` or `-1x`, or when it holds a space; any other is a flag, and a flag the subcommand does not spell is a usage mistake. That is the rule CPython 3.15.2's `argparse` applies to a parser with no option that looks like a negative number.
//! - `ams-build probe <spec> <window>… [--candidacy-prospect] [--follower-prefer-slots-off]` settles each window in every acceptance configuration and writes one block per window ([`probe`]). A window is colon-separated hexadecimal, read after uppercasing ([`text::parse_window`]); every argument but the spec and the two mode flags is a window.
//!
//! Neither subcommand has a help flag: `-h` and `--help` are usage mistakes, as they are for the kernel's and the sweep's binaries.
//!
//! A usage mistake exits 2 with the usage on stderr and nothing on stdout: a missing spec, sequence or window, a `--features` with no list after it, a flag a subcommand does not spell or one given twice, an argument that is not valid Unicode, and a probe argument that is not a window, which the line before the usage names as `ams-build: not a codepoint window: <window>`, the argument uppercased.
//!
//! Bad input exits 1 with `ams-build: ` and a message on stderr and nothing on stdout. The message is one line but for an E-INCOMPARABLE refusal, whose engine message ends in a paste-ready `resolve:` stub. The messages are:
//!
//! - `<spec>: <error>` for a spec that cannot be read, with the system's error, or parsed, with the parser's;
//! - `cannot parse sequence position <position>: not a qs-name, boundary token, or hex codepoint` for an explain position that is none of the three kinds ([`text::parse_sequence`]);
//! - the tokenizer's three, for a code point no text can hold ([`text`]): `U+<hex> is not in the registry`, `U+<hex> (<family>) is registered but not modeled in this spec`, and `U+<hex> (<name>) is a boundary token no text can hold, since it names no boundary kind`;
//! - `<spec>: <feature> is a feature this spec never mentions`, for a configuration under which a letter settles;
//! - `<spec>: <engine message>` for a formation question the guard cannot answer;
//! - the engine's message as it stands for a window it refuses (`E-AMBIGUOUS: …`, `E-INCOMPARABLE: …`, `E-UNACCEPTED-EXIT: …`, or another message for a window with no candidate).
//!
//! Every text of a run settles before anything is written, so a run writes its answer whole or not at all, and fails on its first error in the order [`settle`] gives.

#![forbid(unsafe_code)]

mod explain;
mod literals;
mod probe;
mod settle;
mod text;

use std::io::Write;
use std::process::ExitCode;

use ams_kernel::index::SpecIndex;

use crate::settle::{Modes, Request, Settler};

const USAGE: &str = "usage: ams-build explain <spec> <sequence>... [--features a,b | --features=a,b]... [--candidacy-prospect] [--follower-prefer-slots-off]\n       ams-build probe <spec> <window>... [--candidacy-prospect] [--follower-prefer-slots-off]";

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

/// The two mode flags, each accepted once. Returns `None` for an argument that is neither, and a usage failure for one given twice.
fn mode_flag(argument: &str, modes: &mut Modes) -> Option<Result<(), Failure>> {
    let flag = match argument {
        "--candidacy-prospect" => &mut modes.simulated_prospect,
        "--follower-prefer-slots-off" => &mut modes.follower_prefer_slots,
        _ => return None,
    };
    if !*flag {
        return Some(Err(Failure::Usage(None)));
    }
    *flag = false;
    Some(Ok(()))
}

/// Whether an explain argument is a flag: it starts with `-` and is not `-` alone, not a `-` followed by a decimal digit of any script or by `.` and one (`-1`, `-1x`, `-.5`, `-٣`), and holds no space. Every other argument is a sequence or a list.
fn flag_like(argument: &str) -> bool {
    let Some(rest) = argument.strip_prefix('-') else {
        return false;
    };
    let mut after = rest.strip_prefix('.').unwrap_or(rest).chars();
    let negative = after
        .next()
        .is_some_and(|first| literals::decimal_value(first).is_some());
    !rest.is_empty() && !negative && !argument.contains(' ')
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
        let list = if argument == "--features" {
            match arguments.next() {
                Some(list) if !flag_like(list) => Some(list.as_str()),
                _ => return Err(Failure::Usage(None)),
            }
        } else {
            argument.strip_prefix("--features=")
        };
        if let Some(list) = list {
            features.extend(
                list.split(',')
                    .filter(|name| !name.is_empty())
                    .map(str::to_owned),
            );
        } else if let Some(flag) = mode_flag(argument, &mut modes) {
            flag?;
        } else if flag_like(argument) {
            return Err(Failure::Usage(None));
        } else {
            positionals.push(argument);
        }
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

/// What `probe` was asked for: the windows' arguments uppercased, beside their code points.
struct ProbePlan<'a> {
    spec: &'a str,
    windows: Vec<(String, Vec<literals::HexInt>)>,
    modes: Modes,
}

/// Reads `probe`'s arguments: the spec, at least one window, and the mode flags. Every window is read here, before the spec, so a usage mistake does not depend on the spec.
fn plan_probe(rest: &[String]) -> Result<ProbePlan<'_>, Failure> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut modes = Modes::default();
    for argument in rest {
        if let Some(flag) = mode_flag(argument, &mut modes) {
            flag?;
        } else {
            positionals.push(argument);
        }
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
    Ok(ProbePlan {
        spec,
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
    let configs: Vec<Vec<String>> = probe::CONFIGS
        .iter()
        .map(|config| probe::features_for_config(config))
        .collect();
    let requests: Vec<Request> = plan
        .windows
        .iter()
        .flat_map(|(_, codepoints)| {
            configs
                .iter()
                .map(|features| Request::new(codepoints.clone(), features))
        })
        .collect();
    let answers = Settler::new(&index, plan.spec, plan.modes)
        .settle(&requests)
        .map_err(Failure::Error)?;
    let mut out = String::new();
    for ((window, _), reports) in plan.windows.iter().zip(answers.chunks(configs.len())) {
        out.push_str(&probe::render_window(&index, window, reports));
    }
    Ok(out)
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

    /// An explain line names its spec and one or more sequences; `--features <list>` and `--features=<list>` add to one list however often either is given, and each mode flag turns its mode off once.
    #[test]
    fn an_explain_line_names_its_spec_its_sequences_and_its_configuration() {
        let line = words(&[
            "spec.json",
            "qsMay:qsIt",
            "--features=ss03,,ss05",
            "-1",
            "--features",
            "ss02",
            "--candidacy-prospect",
            "a -b",
            "--features",
            "-1x",
        ]);
        let Ok(plan) = plan_explain(&line) else {
            panic!("a whole command line");
        };
        assert_eq!(plan.spec, "spec.json");
        assert_eq!(plan.sequences, ["qsMay:qsIt", "-1", "a -b"]);
        assert_eq!(plan.features, ["ss03", "ss05", "ss02", "-1x"]);
        assert!(!plan.modes.simulated_prospect && plan.modes.follower_prefer_slots);
    }

    /// A missing sequence, a flag the subcommand does not spell, a help flag, an abbreviated flag, a mode flag given twice, and `--features` with no list or with a flag after it are usage mistakes.
    #[test]
    fn a_malformed_explain_line_is_refused() {
        assert!(plan_explain(&words(&["spec.json"])).is_err());
        assert!(plan_explain(&words(&[])).is_err());
        for stray in [
            &["--bogus"][..],
            &["-x"],
            &["-E650"],
            &["--features"],
            &["--features", "--bogus"],
            &["--features", "-x"],
            &["-h"],
            &["--help"],
            &["--feat=ss03"],
            &["-.x"],
            &["--1"],
        ] {
            let mut line = words(&["spec.json", "E650"]);
            line.extend(words(stray));
            assert!(plan_explain(&line).is_err(), "{stray:?}");
        }
        assert!(
            plan_explain(&words(&[
                "spec.json",
                "E650",
                "--follower-prefer-slots-off",
                "--follower-prefer-slots-off"
            ]))
            .is_err()
        );
    }

    /// An argument that is `-` alone, a `-` before a decimal digit of any script or before `.` and one, or that holds a space, is a sequence, as CPython 3.15.2's `argparse` reads it, whatever follows the digit.
    #[test]
    fn a_negative_looking_argument_is_a_sequence() {
        for word in [
            "-",
            "-12",
            "-.5",
            "-1.5",
            "-1x",
            "-0xE650",
            "-1:E650",
            "-1_0",
            "-\u{663}",
            "-.\u{663}x",
            "-x y",
        ] {
            let line = words(&["spec.json", word]);
            let Ok(plan) = plan_explain(&line) else {
                panic!("{word} is a sequence");
            };
            assert_eq!(plan.sequences, [word]);
        }
    }

    /// A probe line's windows are uppercased and read before the spec; an argument that is not a window is a usage mistake that names it.
    #[test]
    fn a_probe_line_reads_its_windows_first() {
        let line = words(&["spec.json", "e665:e670", "--follower-prefer-slots-off"]);
        let Ok(plan) = plan_probe(&line) else {
            panic!("a whole command line");
        };
        assert_eq!(plan.windows[0].0, "E665:E670");
        assert!(!plan.modes.follower_prefer_slots);
        let Err(Failure::Usage(Some(line))) = plan_probe(&words(&["spec.json", "E665", "--bogus"]))
        else {
            panic!("a stray argument is a usage mistake");
        };
        assert_eq!(line, "not a codepoint window: --BOGUS");
        assert!(matches!(
            plan_probe(&words(&["spec.json"])),
            Err(Failure::Usage(None))
        ));
    }
}
