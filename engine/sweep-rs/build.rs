//! Compiles the HarfBuzz that `hb.rs` binds: the `harfbuzz/src` tree of the uharfbuzz sdist that the repository's `uv.lock` pins, which `engine/tools/harfbuzz_source.py` fetches to `engine/sweep-rs/target/harfbuzz/uharfbuzz-<version>/src` and stamps with the sdist's SHA-256. The script reads the version and the hash from the lock, so the sweep binary links the HarfBuzz the Python `Shaper` runs, and it refuses a tree whose stamp names another sdist.
//!
//! The defines are the ones uharfbuzz's `setup.py` passes on a POSIX platform, less `HAVE_CORETEXT`, since the sweep asks only for HarfBuzz's own OpenType shaper, and less `HB_NO_MT`, since the candidate scan (`src/review_scan.rs`) shapes on several threads at once, each with fonts and buffers of its own (`hb::Shaper` is neither `Send` nor `Sync`), and those threads share HarfBuzz's process-wide lazy state (the default Unicode functions, the shaper list, the language list), which only a thread-safe build guards. Thread safety changes how HarfBuzz guards that state and nothing it shapes: the thread-safe build writes the same `shape` output byte for byte and shapes about 1% slower on one thread (12 alternating runs of `shape` over 500,000 texts against a build with `HB_NO_MT`). The library is compiled optimized in every cargo profile, because a debug profile's tests shape too.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};

const PACKAGE: &str = "uharfbuzz";
const FETCH: &str = "uv run python -m engine.tools.harfbuzz_source";

/// The version and sdist SHA-256 of `PACKAGE` in a `uv.lock`'s text: the `version = "…"` line and the `sdist = { …, hash = "sha256:…" }` line of the `[[package]]` block whose name it is.
fn locked(lock: &str) -> Option<(String, String)> {
    let mut lines = lock.lines();
    lines.find(|line| line.trim() == format!("name = \"{PACKAGE}\""))?;
    let mut version = None;
    let mut hash = None;
    for line in lines {
        let line = line.trim();
        if line == "[[package]]" {
            break;
        }
        if let Some(value) = line.strip_prefix("version = \"") {
            version = value.strip_suffix('"').map(str::to_owned);
        } else if line.starts_with("sdist = ") {
            let (_, tail) = line.split_once("hash = \"sha256:")?;
            hash = tail.split('"').next().map(str::to_owned);
        }
    }
    Some((version?, hash?))
}

fn fail(message: &str) -> ! {
    eprintln!("ams-sweep: {message}");
    std::process::exit(1);
}

fn main() {
    let manifest = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").expect("cargo sets it"));
    let root = manifest.join("../..");
    let lock_path = root.join("uv.lock");
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed={}", lock_path.display());
    let lock = fs::read_to_string(&lock_path)
        .unwrap_or_else(|error| fail(&format!("{}: {error}", lock_path.display())));
    let Some((version, hash)) = locked(&lock) else {
        fail(&format!(
            "{} pins no {PACKAGE} sdist with a SHA-256 hash",
            lock_path.display()
        ));
    };
    // The path `harfbuzz_source.STORE` names, which is under this crate's default target directory whatever directory cargo was told to build in.
    let home = manifest
        .join("target")
        .join("harfbuzz")
        .join(format!("{PACKAGE}-{version}"));
    let stamp_path = home.join("sdist.sha256");
    println!("cargo:rerun-if-changed={}", stamp_path.display());
    let stamp = fs::read_to_string(&stamp_path).unwrap_or_default();
    let source = home.join("src");
    let amalgamation = source.join("harfbuzz.cc");
    if stamp.trim() != hash || !Path::new(&amalgamation).is_file() {
        fail(&format!(
            "no HarfBuzz source for {PACKAGE} {version} under {} — run `{FETCH}` from the repository root, which fetches the sdist uv.lock pins",
            home.display()
        ));
    }
    cc::Build::new()
        .cpp(true)
        .std("c++11")
        .file(&amalgamation)
        .include(&source)
        .define("HB_EXPERIMENTAL_API", "1")
        .define("HAVE_MMAP", "1")
        .define("HAVE_UNISTD_H", "1")
        .define("HAVE_SYS_MMAN_H", "1")
        .opt_level(3)
        .debug(false)
        .warnings(false)
        .compile("ams_harfbuzz");
}
