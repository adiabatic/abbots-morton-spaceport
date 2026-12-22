//! `ams-spec` is the command-line binary of the spec loader ([`ams_spec`]), which `engine/pipeline/spec_load.py` runs for every load. Its loading subcommands load a rune store and write the result in the forms `engine/pipeline/kernel_io.py` reads, and take the store's inputs, each named on the command line:
//!
//! ```text
//! ams-spec <subcommand> <runes-dir> <registry> <schema-dir> --glyphs=<path> (--omissions=<path> | --no-omissions) --root=<path> [--runes=a,b,…]
//! ```
//!
//! - `dump` writes the `ams-spec/1` dump, `kernel_io.spec_bytes`, newline included.
//! - `kern` writes the kern request's `kern` section, `kernel_io.kern_payload`, as compact JSON plus one newline.
//! - `extras` writes the other fields the dump leaves out (`ams_spec::dump::extras_json`): each rune's `cosmetic` records, the registry's `variation_sequences` and its `kern_glyphs`.
//! - `load` writes one `ams-spec-load/1` document holding everything a caller needs from one load ([`ams_spec::dump::load_document`]): the warnings in order, then either the dump, the kern payload and the extras, or the error with its class and, for a `SpecError`, each issue's file, path, line and message, and `reader`, true for an issue of the YAML reader's.
//!
//! `--glyphs=` is the glyph file the registry's kern glyphs are drawn in (`glyphs_path`), which a registry that lists no kern glyph never opens. `--omissions=` is the ligature-omission ledger the store is held to (`omissions_path`), and a store with one has to hold a rune file for every family of the registry; `--no-omissions` asks for neither check, as `spec_load.load_arguments` asks for a store other than the checkout's own when it is given none. `--root=` is the directory file labels are relative to (`spec_load.REPO_ROOT`); a file outside it is labeled by its path. `--runes=` narrows the loaded spec to the named runes as the alphabet switch asks (`spec_load.switch_runes`): blanks around a name are dropped, and an empty list names no runes. The issues quote the paths as the command line gives them. The binary reads no environment variable: the alphabet switch, `AMS_RUNES`, narrows a load only through `--runes=`.
//!
//! `read-yaml` takes no argument and reads a JSON array of texts on stdin, each read by the loader's YAML reader as a file is, and writes one `ams-spec-yaml/1` document with each text's documents as JSON values or the reader's refusal ([`ams_spec::values`]). `read-glyph-files` takes the same input, each text read as the font compile reads a glyph file, and writes one `ams-spec-glyph-files/1` document with each text's documents and the glyph records that share a bitmap.
//!
//! stdout carries the answer and nothing else. For `dump`, `kern` and `extras`, each warning the load gives goes to stderr as a `warning: <message>` line, in the order the load gives them, and a store that does not load exits 1 with the loader's message on stderr: a `SpecError`'s issues one per line, or a file error's text. `load` writes its document whether or not the store loads, writes nothing to stderr, and exits 1 for a store that does not load. `read-yaml` and `read-glyph-files` exit 0 whatever the texts hold. A usage mistake exits 2.

#![forbid(unsafe_code)]

use std::io::{Read, Write};
use std::process::ExitCode;

use ams_spec::load::{Inputs, load_spec, narrowed, switch_runes};
use ams_spec::{dump, values};

const USAGE: &str = "usage: ams-spec dump|kern|extras|load <runes-dir> <registry> <schema-dir> --glyphs=<path> (--omissions=<path> | --no-omissions) --root=<path> [--runes=a,b]\n       ams-spec read-yaml|read-glyph-files < <JSON array of texts>";

fn main() -> ExitCode {
    let arguments: Vec<String> = match std::env::args_os()
        .skip(1)
        .map(|arg| arg.into_string())
        .collect()
    {
        Ok(arguments) => arguments,
        Err(_) => return usage("an argument is not valid Unicode"),
    };
    let Some((command, rest)) = arguments.split_first() else {
        return usage("no subcommand");
    };
    match command.as_str() {
        "dump" | "kern" | "extras" | "load" => run(command, rest),
        "read-yaml" => read_stdin(command, rest, values::read_texts),
        "read-glyph-files" => read_stdin(command, rest, values::read_glyph_files),
        other => usage(&format!("unknown subcommand {other:?}")),
    }
}

/// `read-yaml` and `read-glyph-files`: the texts on stdin, a JSON array of strings, answered by `read` ([`values::read_texts`], [`values::read_glyph_files`]).
fn read_stdin(command: &str, arguments: &[String], read: fn(&[String]) -> String) -> ExitCode {
    if !arguments.is_empty() {
        return usage(&format!("{command} takes no arguments"));
    }
    let mut input = String::new();
    if std::io::stdin().read_to_string(&mut input).is_err() {
        return usage(&format!("{command} reads UTF-8 text on its standard input"));
    }
    let Ok(texts) = serde_json::from_str::<Vec<String>>(&input) else {
        return usage(&format!(
            "{command} reads a JSON array of strings on its standard input"
        ));
    };
    if std::io::stdout()
        .lock()
        .write_all(read(&texts).as_bytes())
        .is_err()
    {
        return ExitCode::from(1);
    }
    ExitCode::SUCCESS
}

fn usage(problem: &str) -> ExitCode {
    eprintln!("ams-spec: {problem}\n{USAGE}");
    ExitCode::from(2)
}

/// The command line's inputs and the narrowing, or the usage mistake.
fn parse(command: &str, arguments: &[String]) -> Result<(Inputs, Option<String>), String> {
    let mut positionals = Vec::new();
    let (mut glyphs, mut omissions, mut no_omissions, mut root, mut runes) =
        (None, None, false, None, None);
    for argument in arguments {
        if let Some(value) = argument.strip_prefix("--glyphs=") {
            glyphs = Some(value.to_string());
        } else if let Some(value) = argument.strip_prefix("--omissions=") {
            omissions = Some(value.to_string());
        } else if argument == "--no-omissions" {
            no_omissions = true;
        } else if let Some(value) = argument.strip_prefix("--root=") {
            root = Some(value.to_string());
        } else if let Some(value) = argument.strip_prefix("--runes=") {
            runes = Some(value.to_string());
        } else if argument.starts_with("--") {
            return Err(format!("{command} does not take {argument}"));
        } else {
            positionals.push(argument.clone());
        }
    }
    let [runes_dir, registry, schema_dir] = positionals.as_slice() else {
        return Err(format!(
            "{command} takes a runes directory, a registry and a schema directory"
        ));
    };
    let glyphs = glyphs.ok_or_else(|| format!("{command} needs --glyphs="))?;
    let root = root.ok_or_else(|| format!("{command} needs --root="))?;
    if omissions.is_some() == no_omissions {
        return Err(format!(
            "{command} needs exactly one of --omissions= and --no-omissions"
        ));
    }
    let inputs = Inputs {
        runes_dir: runes_dir.clone(),
        registry: registry.clone(),
        schema_dir: schema_dir.clone(),
        glyphs,
        whole: omissions.is_some(),
        omissions,
        root: Some(root),
    };
    Ok((inputs, runes))
}

fn run(command: &str, arguments: &[String]) -> ExitCode {
    let (inputs, runes) = match parse(command, arguments) {
        Ok(parsed) => parsed,
        Err(problem) => return usage(&problem),
    };
    let loaded = load_spec(&inputs);
    let warnings = loaded.warnings;
    let spec = loaded.result.and_then(|spec| match &runes {
        Some(names) => narrowed(spec, &switch_runes(names)),
        None => Ok(spec),
    });
    if command == "load" {
        let (document, loaded) = dump::load_document(&spec, &warnings);
        if writeln!(std::io::stdout().lock(), "{document}").is_err() {
            return ExitCode::from(1);
        }
        return if loaded {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        };
    }
    let mut stderr = std::io::stderr().lock();
    for warning in &warnings {
        let _ = writeln!(stderr, "warning: {warning}");
    }
    let answer = spec
        .map_err(|error| error.to_string())
        .and_then(|spec| match command {
            "dump" => dump::spec_bytes(&spec).map_err(|error| error.message),
            "kern" => dump::kern_payload_json(&spec).map_err(|error| error.message),
            _ => Ok(dump::extras_json(&spec)),
        });
    match answer {
        Ok(text) => {
            if std::io::stdout().lock().write_all(text.as_bytes()).is_err() {
                return ExitCode::from(1);
            }
            ExitCode::SUCCESS
        }
        Err(message) => {
            let _ = writeln!(stderr, "{message}");
            ExitCode::from(1)
        }
    }
}
