//! `ams-sweep` is the command-line binary of the font-versus-settlement sweeps: it shapes texts with HarfBuzz ([`hb`]) over a compiled font and compares each with the kernel's settlement of the same text ([`sweep`]). It also builds the review corpus ([`review_corpus`]), with its table diff ([`table_diff`]) and its candidate scan, which shapes texts in two fonts and settles nothing ([`review_scan`]), both of which the accept's sweep runs too; takes, checks and installs the accepted snapshot ([`snapshot`]) and runs the accept's sweep with its window diff in one process ([`accept_sweep`], [`window_diff`]); carries the review app's verdict store onto a new corpus as a pass lands it ([`land`], [`verdict_store`], [`store_lock`]), answers the corpus's readiness ([`review_status`]), and writes the accept's snapshot, pointer and emptied store ([`accept_apply`]); and runs the `data-expect` pin checker ([`check_pins`]). It is a crate beside the kernel (`engine/kernel-rs`), which it links by path for settlement, because no table is built with it: the kernel's sources are in the tables' stamp, and an edit here does not move it. The review corpus is built in it, so an edit here moves the corpus's `review_code` component instead (`fingerprint.review_code_paths`), and an edit to a module the sweeps run makes both sweeps due (`artifact_cycle.SWEEP_CODE_FILES`). Each sweep unit is one process of it: starting one costs about a hundredth of a second, and a process gives each unit a peak footprint of its own, which the sweeps price their units by, and keeps one unit's failure from the others. `engine/tools/sweep_binary.py` builds and spawns it, `engine/tools/sweep_exec.py` runs its shaping, `sweep-run` runs a sweep's units in it ([`sweep_run`]), whose request and answer `engine/tools/sweep_run_exec.py` writes and reads for gate:conform and `make conform-deep`, `engine/review/review_corpus.py` runs the corpus build, `engine/review/snapshot_exec.py` runs the snapshot's take, load and install and the accept's sweep, the artifact cycle's land step runs the land with the arguments `engine/review/landing.py` writes, `engine/review/accept.py` runs the accept's section, `engine/review/status.py` runs the readiness check for the review server's /status, `make verdict-ready`, the accept and the cycle, `engine/tools/pins_exec.py` runs the pin checker, and `make sweep-check` is its gate.
//!
//! The CLI follows the kernel's: positional arguments, flags scanned by hand, and stdout carrying the answer and nothing else.
//!
//! - `ams-sweep shape <font> <texts> [--features=a,b,…] [--no-kern]` shapes each text of a file, or of standard input for `-`, over the font file, as uharfbuzz shapes it at `MONOTONE_CHARACTERS`: the named features on, and `kern` off with `--no-kern`. A line of the input is one text, its code points in hexadecimal separated by spaces. Each output line is the text's shaped slots separated by tabs, a slot being `<glyph id>:<cluster>:<x advance>:<x offset>:<y offset>`. The engine suite holds its output equal to uharfbuzz's (`engine/test_compile_exec.py`, through `engine/test_shaper.py`'s `Shaper`).
//! - `ams-sweep harfbuzz-version` writes the linked HarfBuzz's version and a newline, which the engine suite holds equal to `uharfbuzz.version_string()`.
//! - `ams-sweep review-corpus <request> [--threads=N] [--lifeline=<path>]` builds the review corpus's output directory from one request read from a file, or from standard input for `-` ([`review_corpus`], whose docstring specifies the request, the build and the answer, one JSON line on stdout). `--threads` is the candidate scan's width, one thread when the flag is absent and never more than the machine's available parallelism; the corpus does not depend on it. `--lifeline` names the read end of a pipe the caller holds open while it waits; when it closes, the process exits at once with 3 and writes nothing more, so a caller that is stopped, by any signal, leaves no build finishing behind it. `engine/review/review_corpus.py` is its Python side, which `engine/review/build.py`'s `build_table_diff` calls.
//! - `ams-sweep snapshot-take <request> [--lifeline=<path>]` takes a snapshot of a build into a home of accepted snapshots from one request read from a file, or from standard input for `-`, and writes its directory and record as one JSON line; `ams-sweep snapshot-load <directory>` checks a snapshot and writes its record; and `ams-sweep snapshot-install <directory> <home> [--lifeline=<path>]` installs a snapshot taken elsewhere into a home, as the remake installs one ([`snapshot`], whose docstring specifies the three). `--lifeline` stops a take or an install with the home as it was, or with the snapshot wholly installed, when the caller goes, as `review-corpus`'s does. `engine/review/snapshot_exec.py` runs them for `engine/review/snapshot.py`'s `take`, `load` and `install`.
//! - `ams-sweep accept-sweep <request> [--threads=N] [--lifeline=<path>]` finds or makes the accept's sweep's record for a build against the current snapshot, its table diff, window diffs and scan in this process, the scan `--threads` wide ([`accept_sweep`], whose docstring specifies the request, the lines it says on stderr, and the answer). `engine/review/accept_sweep.py`'s `ensure` runs it through `engine/review/snapshot_exec.py`.
//! - `ams-sweep land --autosave FILE --run-dir DIR --corpus DIR [--staged DIR --live DIR [--keep-discard]] [--now=STAMP]` lands a pass's corpus and carries the verdict store onto it under the store's lock, the artifact cycle's land step, whose arguments `engine/review/landing.py`'s `land_argv` writes, its report under the run directory and its lines on stdout ([`land`], whose docstring specifies it); `ams-sweep review-status <request>` answers the review corpus's readiness, the dict `engine/review/status.py`'s `compute_status` returns, from one request that module writes, read from a file, or from standard input for `-`, as one JSON line ([`review_status`]); and `ams-sweep accept-apply <request> [--lifeline=<path>] [--now=STAMP]` plans the accept's writes for its dry run or, under the store's lock, takes the snapshot, writes the tracked pointer and keeps and empties the store, the section of `engine/review/accept.py`'s `run` that holds the store's lock, its lines on stderr and its answer one JSON line ([`accept_apply`]).
//! - `ams-sweep sweep-font <spec> <facts> <font> (--max-length=N [--last=U+XXXX] [--triggers=U+XXXX,…]… | --texts=<texts>) [--features=a,b,…] [--settle-features=a,b,…] [--memo-windows=N] [--config=<name>] [--candidacy-prospect] [--follower-prefer-slots-off] [--progress] [--cache-stats]` sweeps one unit of an acceptance configuration ([`sweep`]), shaping each text over the font with the `--features=` on and settling it with the kernel under the `--settle-features=`. The facts decide the unit's kind ([`sweep::Facts::kind`]): a unit whose features hold one of the facts' overlay features is the isolated overlay's, which settles nothing, expects each symbol's overlay label and takes no `--texts=`, `--triggers=`, `--settle-features=` or `--memo-windows=`; one whose features differ from its settlement features is a cosmetic configuration's, whose expected names take the facts' cosmetic renames for its features, or for the ones its settlement features leave out, and which takes no `--texts=`, `--last=` or `--triggers=`; any other is a settlement or a combined configuration's. With `--max-length=`, the unit of the exhaustive sweep, its texts are every text of length 1 through `N` over the facts' alphabet, ending in the symbol at `--last=` when it is given, and holding a letter of each `--triggers=` when any is given: the flag may be given more than once, each a group of letters. With `--texts=` in their place, a unit of the targeted sweep, they are the texts of a file, or of standard input for `-`, in its order, one a line in `shape`'s form, each code point a symbol of the facts' alphabet, and the walk's horizon is the longest of them. `<spec>` is the `ams-spec/1` dump `kernel_exec` writes, and `<facts>` the facts file `ams-build sweep-facts` writes for this font. `--memo-windows=` is the most windows the walk keeps before it releases its memos. The engine runs in the default modes less the ones `--candidacy-prospect` and `--follower-prefer-slots-off` turn off, the flags `kernel_exec.settlement_flags` writes. `--config=` names the configuration in the result, `default` when it is not given. stdout is the unit's result as one JSON document and a newline. With `--progress`, a line `[p] shaped <count>` goes to stderr after each 65,536 texts of a length and after each length's last texts, an overlay unit's after each length alone, or with `--texts=` after each 65,536 texts and after the last, `<count>` being every text shaped so far. With `--cache-stats`, the walk's `[c]` lines (`ams_kernel::walk::Walk::cache_stats`) go to stderr once the texts are swept: its memos, its engine's, and the process's resident size. Nothing else goes to stderr on a clean exit. With `--lifeline=<path>`, which the sweep driver passes every unit, the process stops at once with 3 when the lifeline closes, and takes SIGINT, SIGTERM and SIGHUP as its closing ([`lifeline`]).
//! - `ams-sweep sweep-run <request> [--lifeline=<path>] [--plan]` is the sweep driver of gate:conform and `make conform-deep` ([`sweep_run`], whose docstring specifies the request, the run, its stops and the answer): it cuts a sweep's units, the exhaustive sweep's or the targeted one's ([`sweep_targeted`]), runs them `jobs` at a time, each a `sweep-font` process of this executable, kills them all when one fails, on SIGINT, SIGTERM or SIGHUP and when its lifeline closes, merges their results, writes the summary and answers the summary and the peaks as one JSON line; its `[progress]` lines and the deep sweep's report ([`sweep_report`]) go to stderr. A stop exits with 128 plus the signal's number, or 3 for the lifeline. With `--plan` it answers the units it would run and runs none, and a stop ends it at once as it ends a run.
//!
//! - `ams-sweep check-pins <root> [--pages=a,b] [--senior=<font>] [--glyph-facts=<facts>] [--glyphs-only] [--junior=<font>] [--skip-reason=<font>:<reason>]…` collects the `data-expect` pins of the pin pages under `<root>` and checks each against the fonts given, and `ams-sweep parse-glyph-names <names>` parses glyph names as the checker reads them, one a line as JSON strings, from a file or standard input for `-`; [`check_pins`] says what each reads and answers. A page, font or glyph-facts sidecar that does not read, a page the scanner refuses (`html.rs`), and a font whose `curs` lookups the checker refuses, exit 1 with a message on stderr.
//! - `ams-sweep check-inventory <font> <inventory> [--copies=<path>] [--overlay=<configs>]` shapes every witness text of a kern inventory over the font with `kern` off and names each whose glyphs or pen positions differ from the inventory's ([`check_inventory`], whose docstring gives what it reads and answers); a build's gates and a `--gates-only` pass run it over the inventory and the font the build wrote (`run_build_gates.kern_inventory_check_failure`, through `engine/tools/check_inventory_exec.py`), so its module is gate-side, among `fingerprint.PIN_CHECKER_FILES`.
//! - `ams-sweep check-texts <font> <requests> [--glyph-facts=<facts>] [--glyphs-only]` shapes each requested text in the font as the pin checker does and checks it against the request's candidate expect strings; [`check_texts`] says what it reads and answers, and what exits 1.
//!
//! A usage mistake exits 2. A file that cannot be read, a text that is not code points, a listed text that is empty, names a code point outside the facts' alphabet or is too long to rank, facts that do not fit the spec or the font, a unit given a flag its kind refuses, a cosmetic unit whose features the facts give no renames for, a window the kernel refuses, a shaping failure, a corpus build's input that [`review_corpus`] refuses or a file it cannot write, and a snapshot, windows output or sweep input that [`snapshot`], [`window_diff`] or [`accept_sweep`] refuses, and a readiness or accept request, a store or a corpus that [`review_status`] or [`accept_apply`] refuses, exit 1 with a one-line message on stderr; a corpus that fails its contract check ([`review_check`]) exits 1 with the check's errors, one a line.

#![deny(unsafe_code)]

mod accept_apply;
mod accept_sweep;
mod atomic;
mod check_inventory;
mod check_pins;
mod check_texts;
mod combined;
mod expect;
mod gzip;
mod hb;
mod html;
mod land;
mod layout;
mod lifeline;
mod peak;
mod pin_check;
mod pins;
mod pyform;
mod pystr;
mod reading;
mod rename_swap;
mod review_check;
mod review_corpus;
mod review_fragment;
mod review_ink;
mod review_outline;
mod review_scan;
mod review_status;
mod review_units;
mod snapshot;
mod spelling;
mod stop_signal;
mod store_lock;
mod sweep;
mod sweep_proc;
mod sweep_report;
mod sweep_run;
mod sweep_targeted;
mod table_diff;
mod verdict_store;
mod window_diff;
mod windows;

use std::io::{Read, Write};
use std::path::Path;
use std::process::ExitCode;

const USAGE: &str = "usage: ams-sweep shape <font> <texts> [--features=a,b] [--no-kern]\n       ams-sweep harfbuzz-version\n       ams-sweep sweep-font <spec> <facts> <font> (--max-length=N [--last=U+E650] [--triggers=U+E650,U+E652]... | --texts=<texts>) [--features=a,b] [--settle-features=a,b] [--memo-windows=N] [--config=default] [--candidacy-prospect] [--follower-prefer-slots-off] [--progress] [--cache-stats] [--lifeline=<path>]\n       ams-sweep sweep-run <request> [--lifeline=<path>] [--plan]\n       ams-sweep review-corpus <request> [--threads=N] [--lifeline=<path>]\n       ams-sweep snapshot-take <request> [--lifeline=<path>]\n       ams-sweep snapshot-load <directory>\n       ams-sweep snapshot-install <directory> <home> [--lifeline=<path>]\n       ams-sweep accept-sweep <request> [--threads=N] [--lifeline=<path>]\n       ams-sweep land --autosave FILE --run-dir DIR --corpus DIR [--staged DIR --live DIR [--keep-discard]] [--now=STAMP]\n       ams-sweep review-status <request>\n       ams-sweep accept-apply <request> [--lifeline=<path>] [--now=STAMP]\n       ams-sweep check-pins <root> [--pages=site/index.html,site/the-manual.html] [--senior=<font>] [--glyph-facts=<facts>] [--glyphs-only] [--junior=<font>] [--skip-reason=junior:<reason>]\n       ams-sweep parse-glyph-names <names>\n       ams-sweep check-texts <font> <requests> [--glyph-facts=<facts>] [--glyphs-only]\n       ams-sweep check-inventory <font> <inventory> [--copies=<path>] [--overlay=ss10]";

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
        "sweep-font" => {
            let Some(plan) = plan_sweep(rest) else {
                return usage();
            };
            sweep_font(plan)
        }
        "sweep-run" => {
            let Some(command) = sweep_run::plan_command(rest) else {
                return usage();
            };
            return sweep_run::main(&command);
        }
        "review-corpus" => {
            let Some(plan) = review_corpus::plan(rest) else {
                return usage();
            };
            review_corpus::run(&plan)
        }
        "snapshot-take" => {
            let Some(plan) = snapshot::plan_take(rest) else {
                return usage();
            };
            snapshot::run_take(&plan)
        }
        "snapshot-load" => {
            let [directory] = rest else {
                return usage();
            };
            if directory.is_empty() || directory.starts_with("--") {
                return usage();
            }
            snapshot::run_load(directory)
        }
        "snapshot-install" => {
            let Some(plan) = snapshot::plan_install(rest) else {
                return usage();
            };
            snapshot::run_install(&plan)
        }
        "accept-sweep" => {
            let Some(plan) = accept_sweep::plan_command(rest) else {
                return usage();
            };
            accept_sweep::run(&plan)
        }
        "land" => return land::main(rest),
        "accept-apply" => {
            let Some(plan) = accept_apply::plan_command(rest) else {
                return usage();
            };
            accept_apply::run(&plan)
        }
        "review-status" => {
            let [request] = rest else {
                return usage();
            };
            review_status::run(request)
        }
        "harfbuzz-version" => {
            if !rest.is_empty() {
                return usage();
            }
            write_out(&format!("{}\n", hb::version()))
        }
        "check-pins" => {
            let Some(plan) = check_pins::plan(rest) else {
                return usage();
            };
            check_pins::check_pins(&plan).and_then(|answer| write_out(&answer))
        }
        "parse-glyph-names" => {
            let [names] = rest else {
                return usage();
            };
            read_input(names)
                .and_then(|input| check_pins::parse_glyph_names(&input))
                .and_then(|answer| write_out(&answer))
        }
        "check-inventory" => {
            let Some(plan) = check_inventory::plan(rest) else {
                return usage();
            };
            check_inventory::run(&plan).and_then(|answer| write_out(&answer))
        }
        "check-texts" => {
            let Some(plan) = check_texts::plan(rest) else {
                return usage();
            };
            read_input(plan.requests)
                .and_then(|input| check_texts::check_texts(&plan, &input))
                .and_then(|answer| write_out(&answer))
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
    let mut shaper = hb::Shaper::open(Path::new(plan.font), hb::ClusterLevel::MonotoneCharacters)?;
    let off: &[&str] = if plan.kern { &[] } else { &["kern"] };
    let features = hb::Features::new(&plan.features, off)?;
    let input = read_input(plan.texts)?;
    let mut text: Vec<u32> = Vec::new();
    let mut glyphs: Vec<hb::Glyph> = Vec::new();
    let mut out = String::new();
    for (number, line) in (1usize..).zip(input.lines()) {
        sweep::read_codepoints(line, &mut text)
            .map_err(|error| format!("{} line {number}: {error}", plan.texts))?;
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

/// Where `sweep-font`'s texts come from: every text up to a length, or a list in a file, or on standard input for `-`.
#[derive(Debug, PartialEq, Eq)]
enum TextsFlag<'a> {
    Lengths(sweep::Lengths),
    List(&'a str),
}

/// What `sweep-font` was asked for: the three files, the unit's texts and the rest of its plan.
struct SweepRequest<'a> {
    spec: &'a str,
    facts: &'a str,
    font: &'a str,
    texts: TextsFlag<'a>,
    unit: sweep::UnitPlan<'a>,
    lifeline: Option<&'a str>,
}

/// A list flag's names, `None` for an empty list or an empty name.
fn name_list(list: &str) -> Option<Vec<&str>> {
    (!list.is_empty() && !list.split(',').any(str::is_empty)).then(|| list.split(',').collect())
}

/// A code point flag's value: `U+` and four to six uppercase hexadecimal digits, the one form the sweep driver writes ([`sweep_run::unit_arguments`]), as the kernel's `--last=` reads it.
fn codepoint_flag(text: &str) -> Option<u32> {
    let digits = text.strip_prefix("U+")?;
    if !(4..=6).contains(&digits.len())
        || !digits
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'A'..=b'F').contains(&byte))
    {
        return None;
    }
    u32::from_str_radix(digits, 16)
        .ok()
        .filter(|codepoint| char::from_u32(*codepoint).is_some())
}

/// A count flag's value: ASCII digits with a positive value.
fn count_flag(text: &str) -> Option<usize> {
    if text.is_empty() || !text.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    text.parse().ok().filter(|count| *count > 0)
}

/// Reads `sweep-font`'s arguments, returning `None` on a usage error: three positionals, either `--max-length=` or `--texts=` and never both, no `--last=` or `--triggers=` beside `--texts=`, each flag but `--triggers=` at most once, no empty list or path, and no flag the subcommand does not spell.
fn plan_sweep(rest: &[String]) -> Option<SweepRequest<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut max_length: Option<usize> = None;
    let mut list: Option<&str> = None;
    let mut last: Option<u32> = None;
    let mut features: Option<Vec<&str>> = None;
    let mut settle_features: Option<Vec<&str>> = None;
    let mut triggers: Vec<Vec<u32>> = Vec::new();
    let mut memo_windows: Option<usize> = None;
    let mut config: Option<&str> = None;
    let mut simulated_prospect = true;
    let mut follower_prefer_slots = true;
    let mut progress = false;
    let mut cache_stats = false;
    let mut lifeline: Option<&str> = None;
    for argument in rest {
        if let Some(value) = argument.strip_prefix("--max-length=") {
            if max_length.replace(count_flag(value)?).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--texts=") {
            if value.is_empty() || list.replace(value).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--last=") {
            if last.replace(codepoint_flag(value)?).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--features=") {
            if features.replace(name_list(value)?).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--settle-features=") {
            if settle_features.replace(name_list(value)?).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--triggers=") {
            triggers.push(
                name_list(value)?
                    .into_iter()
                    .map(codepoint_flag)
                    .collect::<Option<Vec<u32>>>()?,
            );
        } else if let Some(value) = argument.strip_prefix("--memo-windows=") {
            if memo_windows.replace(count_flag(value)?).is_some() {
                return None;
            }
        } else if let Some(value) = argument.strip_prefix("--config=") {
            if value.is_empty() || config.replace(value).is_some() {
                return None;
            }
        } else if argument == "--candidacy-prospect" && simulated_prospect {
            simulated_prospect = false;
        } else if argument == "--follower-prefer-slots-off" && follower_prefer_slots {
            follower_prefer_slots = false;
        } else if argument == "--progress" && !progress {
            progress = true;
        } else if argument == "--cache-stats" && !cache_stats {
            cache_stats = true;
        } else if let Some(value) = argument.strip_prefix("--lifeline=") {
            if value.is_empty() || lifeline.replace(value).is_some() {
                return None;
            }
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [spec, facts, font] = positionals[..] else {
        return None;
    };
    let texts = match (max_length, list) {
        (Some(max_length), None) => TextsFlag::Lengths(sweep::Lengths {
            max_length,
            last,
            triggers,
        }),
        (None, Some(path)) if last.is_none() && triggers.is_empty() => TextsFlag::List(path),
        _ => return None,
    };
    Some(SweepRequest {
        spec,
        facts,
        font,
        texts,
        unit: sweep::UnitPlan {
            config: config.unwrap_or("default"),
            features: features.unwrap_or_default(),
            settle_features: settle_features.unwrap_or_default(),
            memo_windows,
            simulated_prospect,
            follower_prefer_slots,
            progress,
            cache_stats,
        },
        lifeline,
    })
}

/// Sweeps one unit and writes its result. A list of texts is read once the facts are, since its code points are read as the facts' alphabet's symbols, and the unit's kind is decided from the facts too ([`sweep::Facts::kind`]).
fn sweep_font(request: SweepRequest<'_>) -> Result<(), String> {
    if let Some(path) = request.lifeline {
        lifeline::watch(path, "sweep-font", "nothing written", "nothing written")?;
    }
    let text = read_input(request.spec)?;
    let spec = ams_kernel::parse::parse_spec(&text)
        .map_err(|error| format!("{}: {error}", request.spec))?;
    drop(text);
    let index = ams_kernel::index::SpecIndex::new(spec);
    let facts = sweep::Facts::read(&read_input(request.facts)?)
        .map_err(|error| format!("{}: {error}", request.facts))?;
    let texts = match request.texts {
        TextsFlag::Lengths(lengths) => sweep::UnitTexts::Lengths(lengths),
        TextsFlag::List(path) => sweep::UnitTexts::List(
            sweep::TextList::read(&read_input(path)?, &facts.alphabet)
                .map_err(|error| format!("{path}: {error}"))?,
        ),
    };
    let kind = facts.kind(&request.unit, &texts)?;
    let mut unit = sweep::Unit::open(
        &index,
        &facts,
        Path::new(request.font),
        &request.unit,
        kind,
        texts.horizon(),
    )?;
    let result = unit.walk_unit(&request.unit, &texts)?;
    write_out(&format!("{}\n", result.json(request.unit.config)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    /// A sweep names its three files and its depth; every other flag is optional and spelled as the sweep driver writes it, `--triggers=` read once for each group of letters and the others once.
    #[test]
    fn a_sweep_names_its_files_its_depth_and_its_unit() {
        let line = words(&[
            "spec.json",
            "facts.json",
            "Senior.otf",
            "--max-length=5",
            "--last=U+E652",
            "--features=ss03,ss05",
            "--settle-features=ss03",
            "--triggers=U+E650,U+E670",
            "--triggers=U+E652",
            "--memo-windows=7",
            "--config=ss03+ss05",
            "--follower-prefer-slots-off",
            "--progress",
        ]);
        let request = plan_sweep(&line).expect("a whole command line");
        assert_eq!(
            (request.spec, request.facts, request.font),
            ("spec.json", "facts.json", "Senior.otf")
        );
        assert_eq!(
            request.texts,
            TextsFlag::Lengths(sweep::Lengths {
                max_length: 5,
                last: Some(0xE652),
                triggers: vec![vec![0xE650, 0xE670], vec![0xE652]],
            })
        );
        let unit = &request.unit;
        assert_eq!(unit.memo_windows, Some(7));
        assert_eq!(unit.features, ["ss03", "ss05"]);
        assert_eq!(unit.settle_features, ["ss03"]);
        assert_eq!(unit.config, "ss03+ss05");
        assert!(unit.simulated_prospect && !unit.follower_prefer_slots);
        assert!(unit.progress && !unit.cache_stats);
        let bare_line = words(&["s", "f", "o", "--max-length=1"]);
        let bare = plan_sweep(&bare_line).expect("a bare sweep");
        assert_eq!(bare.unit.config, "default");
        assert_eq!(
            bare.texts,
            TextsFlag::Lengths(sweep::Lengths {
                max_length: 1,
                last: None,
                triggers: Vec::new(),
            })
        );
    }

    /// A list of texts takes the place of the depth, from a file or from standard input, beside any flag but the depth, the last symbol and the triggers.
    #[test]
    fn a_sweep_of_a_list_names_its_texts_in_place_of_its_depth() {
        let line = words(&[
            "spec.json",
            "facts.json",
            "Senior.otf",
            "--texts=-",
            "--config=ss03",
            "--memo-windows=9",
            "--progress",
        ]);
        let request = plan_sweep(&line).expect("a sweep of a list");
        assert_eq!(request.texts, TextsFlag::List("-"));
        assert_eq!(
            (request.unit.config, request.unit.memo_windows),
            ("ss03", Some(9))
        );
        let from_file = words(&["s", "f", "o", "--texts=unit.txt"]);
        assert_eq!(
            plan_sweep(&from_file).expect("a list in a file").texts,
            TextsFlag::List("unit.txt")
        );
    }

    /// A missing depth or file, a flag but `--triggers=` given twice, an empty list or path, a code point in any other spelling, a zero count, a flag the subcommand does not spell, and a list of texts beside a depth, a last symbol or triggers are usage errors.
    #[test]
    fn a_malformed_sweep_is_refused() {
        let base = ["spec.json", "facts.json", "Senior.otf", "--max-length=3"];
        assert!(plan_sweep(&words(&base)).is_some());
        assert!(plan_sweep(&words(&base[..3])).is_none());
        assert!(plan_sweep(&words(&base[1..])).is_none());
        for stray in [
            "--max-length=4",
            "--last=e652",
            "--last=U+E65",
            "--features=",
            "--features=ss03,,ss05",
            "--triggers=U+E650,",
            "--memo-windows=0",
            "--memo-windows=+3",
            "--config=",
            "--no-kern",
            "--texts=-",
        ] {
            let mut line = words(&base);
            line.push(stray.to_owned());
            assert!(plan_sweep(&line).is_none(), "{stray}");
        }
        let mut twice = words(&base);
        twice.extend(words(&["--progress", "--progress"]));
        assert!(plan_sweep(&twice).is_none());
        let listed = ["spec.json", "facts.json", "Senior.otf", "--texts=-"];
        assert!(plan_sweep(&words(&listed)).is_some());
        for stray in [
            "--last=U+E652",
            "--triggers=U+E650",
            "--texts=-",
            "--texts=other.txt",
        ] {
            let mut line = words(&listed);
            line.push(stray.to_owned());
            assert!(plan_sweep(&line).is_none(), "{stray}");
        }
        assert!(plan_sweep(&words(&["s", "f", "o", "--texts="])).is_none());
    }
}
