//! `ams-sweep` is the command-line binary of the font-versus-settlement sweeps: it shapes texts with HarfBuzz ([`hb`]) over a compiled font. It is a crate beside the kernel (`engine/kernel-rs`) because it is gate-side code: the kernel's sources are in the tables' stamp and the settle memo's key, and an edit here moves neither. `engine/SWEEP-PLAN.md` has what it is to hold. `engine/tools/sweep_exec.py` builds and runs it, and `make sweep-check` is its gate.
//!
//! The CLI follows the kernel's: positional arguments, flags scanned by hand, and stdout carrying the answer and nothing else.
//!
//! - `ams-sweep shape <font> <texts> [--features=a,b,…] [--no-kern]` shapes each text of a file, or of standard input for `-`, over the font file, as `engine/pipeline/shapers.py`'s `Shaper.shape` does with uharfbuzz: the named features on, and `kern` off with `--no-kern`. A line of the input is one text, its code points in hexadecimal separated by spaces. Each output line is the text's shaped slots separated by tabs, a slot being `<glyph id>:<cluster>:<x advance>:<x offset>:<y offset>`. The engine suite holds its output equal to `Shaper.shape`'s.
//! - `ams-sweep harfbuzz-version` writes the linked HarfBuzz's version and a newline, which the engine suite holds equal to `uharfbuzz.version_string()`.
//!
//! A usage mistake exits 2. A file that cannot be read, a text that is not code points, and a shaping failure exit 1 with a one-line message on stderr.

#![deny(unsafe_code)]

mod hb;

use std::io::{Read, Write};
use std::path::Path;
use std::process::ExitCode;

const USAGE: &str = "usage: ams-sweep shape <font> <texts> [--features=a,b] [--no-kern]\n       ams-sweep harfbuzz-version";

fn main() -> ExitCode {
    let Ok(arguments) = std::env::args_os()
        .skip(1)
        .map(std::ffi::OsString::into_string)
        .collect::<Result<Vec<String>, _>>()
    else {
        return usage();
    };
    let Some((command, rest)) = arguments.split_first() else {
        return usage();
    };
    let outcome = match command.as_str() {
        "shape" => {
            let Some(plan) = plan_shape(rest) else {
                return usage();
            };
            shape_texts(&plan)
        }
        "harfbuzz-version" => {
            if !rest.is_empty() {
                return usage();
            }
            write_out(&format!("{}\n", hb::version()))
        }
        _ => return usage(),
    };
    match outcome {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("ams-sweep: {error}");
            ExitCode::from(1)
        }
    }
}

fn usage() -> ExitCode {
    eprintln!("{USAGE}");
    ExitCode::from(2)
}

/// What `shape` was asked for: the font, the text file (`-` for standard input), the features to turn on, and whether `kern` stays on.
struct ShapePlan<'a> {
    font: &'a str,
    texts: &'a str,
    features: Vec<&'a str>,
    kern: bool,
}

/// Reads `shape`'s arguments, returning `None` on a usage error: two positionals, at most one non-empty `--features=`, and `--no-kern`.
fn plan_shape(rest: &[String]) -> Option<ShapePlan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut features: Option<Vec<&str>> = None;
    let mut kern = true;
    for argument in rest {
        if argument == "--no-kern" {
            kern = false;
        } else if let Some(list) = argument.strip_prefix("--features=") {
            if features.is_some() || list.is_empty() || list.split(',').any(str::is_empty) {
                return None;
            }
            features = Some(list.split(',').collect());
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [font, texts] = positionals[..] else {
        return None;
    };
    Some(ShapePlan {
        font,
        texts,
        features: features.unwrap_or_default(),
        kern,
    })
}

/// Reads a file whole, or standard input for `-`.
fn read_input(path: &str) -> Result<String, String> {
    if path == "-" {
        let mut input = String::new();
        std::io::stdin()
            .read_to_string(&mut input)
            .map_err(|error| format!("{path}: {error}"))?;
        Ok(input)
    } else {
        std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))
    }
}

/// Shapes each line of the text file and writes one line of slots for it.
fn shape_texts(plan: &ShapePlan<'_>) -> Result<(), String> {
    let mut shaper = hb::Shaper::open(Path::new(plan.font))?;
    let off: &[&str] = if plan.kern { &[] } else { &["kern"] };
    let features = hb::Features::new(&plan.features, off)?;
    let input = read_input(plan.texts)?;
    let mut text: Vec<u32> = Vec::new();
    let mut glyphs: Vec<hb::Glyph> = Vec::new();
    let mut out = String::new();
    for (number, line) in input.lines().enumerate() {
        text.clear();
        for word in line.split(' ').filter(|word| !word.is_empty()) {
            let codepoint = u32::from_str_radix(word, 16)
                .ok()
                .filter(|codepoint| char::from_u32(*codepoint).is_some())
                .ok_or_else(|| {
                    format!(
                        "{} line {}: {word:?} is not a code point in hexadecimal",
                        plan.texts,
                        number + 1
                    )
                })?;
            text.push(codepoint);
        }
        shaper.shape(&text, &features, &mut glyphs)?;
        for (at, glyph) in glyphs.iter().enumerate() {
            if at > 0 {
                out.push('\t');
            }
            out.push_str(&format!(
                "{}:{}:{}:{}:{}",
                glyph.id, glyph.cluster, glyph.x_advance, glyph.x_offset, glyph.y_offset
            ));
        }
        out.push('\n');
    }
    write_out(&out)
}

fn write_out(text: &str) -> Result<(), String> {
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(text.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))
}
