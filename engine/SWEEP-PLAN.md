# Sweep plan: the font-versus-settlement sweep in Rust

The conformance sweep, the deep sweep and the targeted sweep shape every text with HarfBuzz and compare the result with the settlement of the same text. This plan puts that per-text loop in a Rust binary, `ams-sweep` (`engine/sweep-rs/`), which links the kernel crate for settlement and HarfBuzz for shaping. Python keeps the planning, the pools, the merges and the green records.

## What exists

`ams-sweep` links HarfBuzz and the kernel crate. `ams-sweep shape` gives the slots `Shaper.shape` gives, and `ams-sweep harfbuzz-version` the version uharfbuzz bundles, both held by `engine/test_compile_font.py` over the engine suite's mini font. `engine/tools/harfbuzz_source.py` fetches the source, `engine/tools/sweep_exec.py` builds and runs the binary, and `make sweep-check` and `.github/workflows/sweep.yml` gate the crate, the workflow on a change to the kernel crate too.

`ams-sweep sweep-font` sweeps one unit of a settlement configuration with no memo file (`engine/sweep-rs/src/sweep.rs`), and `sweep_exec.sweep_font` runs it over the facts `sweep_exec.sweep_facts` writes and returns its `ConformanceConfigResult`. A unit's texts are every text up to its maximum length that ends in its last symbol, or a list of texts it reads on standard input and sweeps in the list's order. It settles each text through the kernel's settled-window walk (`engine/kernel-rs/src/walk.rs`), which the string replay holds too, with the maximum length or the list's longest text as the walk's horizon, and releases the walk's memos and its engine's before a text that could take them past the unit's window ceiling. It shapes each text and runs `conform.py`'s split-buffer, name, join and break checks on it in `_conformance_config`'s order, ranking each divergence by its text's symbols as `conform.DivergenceTally` does, whatever the text's place in a list. `engine/test_sweep_font.py` holds its result equal, over a mini font compiled from the crate's tables, on the font as built and on inputs perturbed to raise each divergence kind, to `conform._conformance_config`'s unit by unit, and over lists of texts to the Python targeted unit, which the test restates from `conform._SettledWindowWalk` and the `conform.check_*` functions.

`make conform-deep` sweeps every settlement unit through `sweep-font` (`engine/tools/deep_sweep.py`). Each unit is one `ams-sweep` process, which a thread of the parent starts, reads the progress lines of, and reaps for its peak (`sweep_exec.sweep_font_reaped`); the overlay and the cosmetic configurations, which the binary does not sweep, run `conform.conformance_config_worker` in spawn processes, and the two kinds share one width. The parent writes one spec dump and one facts file a run. A settlement unit is priced at its window ceiling, `DEEP_SWEEP_MEMO_WINDOWS`, whose comment holds the measured units against the price, and the module docstring has the runner, the memory argument and the progress report. On the built font its summary is the Python sweep's in every field but the times, in less time; the `conform-deep` check lines in the cycle-timings journal hold both runs. `engine/test_sweep_font.py` runs its unit runner over the mini font's units, the settlement units in the binary, to the Python sweep's whole-configuration results.

`make conform-deep ARGS='--targeted'` runs every targeted unit the same way, one `ams-sweep` process over the unit's list of texts on a thread of the parent (`deep_sweep._targeted_unit`), priced as a settlement unit, with no spawn process at all. On the built font its summary file, its printed summary and its per-configuration counts of texts and certificates are the Python targeted sweep's, in less time; the `conform-deep-targeted` check lines hold both runs, and `DEEP_SWEEP_MEMO_WINDOWS`'s comment the targeted units' peaks against their price. `engine/test_sweep_font.py` runs `deep_sweep.run_targeted` over the mini font to one Python walk over each configuration's texts.

The per-edit sweep runs `conform._conformance_config`, and so do the deep sweep's overlay and cosmetic units. Where the glyph inventory leaves out a cell the font holds, the binary expects the cell's `cell_label` where Python expects its `geometry.display_name`, and the two can disagree about whether a text diverges; no sweep meets this, because each passes the build's whole inventory.

## Why

A length-5 unit of the deep sweep spends its wall time in three places, measured with timers around each stage of `conform._conformance_config` on one `default` unit, alone and with as many units running as the machine has cores:

| Stage                                                    | One unit alone | A unit per core   |
| -------------------------------------------------------- | -------------- | ----------------- |
| HarfBuzz (`hb.shape`)                                    | about half     | about two fifths  |
| `settle-cases` round trips to the crate                  | about a sixth  | over a quarter    |
| Python: the walk, the checks, the shaper glue, the loop  | a third        | a third           |

- The Python third goes away in a compiled loop.
- A unit at the maximum length settles nearly two windows a text that no other text asks for, so the crate's settle work is real and stays. Alone, the round trips cost little more than that work. With a unit per core, a unit waits on its kernel processes for over twice the CPU time they use, and settling in the sweep's own process removes the wait.
- HarfBuzz's share stays. After this plan it is most of a unit, and `WHATNEXT.md` § What bounds the HarfBuzz sweeps holds the candidates that shorten it.

## Decisions

### Rust, in a crate beside the kernel

The sweep compares HarfBuzz's output with the kernel's settlement, and settlement semantics are written once, in `engine/kernel-rs/` (`doc/engine-design.md` §14.1). `replay.rs` already walks every text window by window there, forming ligatures and memoizing windows as `conform._SettledWindowWalk` does. The sweep is that walk with a shaper and the per-text checks beside it, in the same process as the engine, so a window no other text asks for costs one engine call and no round trip.

The sweep is a crate of its own, `engine/sweep-rs/`, that depends on the kernel crate by path:

- The kernel's sources, manifest and lock are in the tables' stamp and the settle memo's key (`fingerprint.pipeline_code_paths`, `settle_memo_keys.settle_memo_code_paths`), so an edit there rebuilds the tables. The sweep is gate-side code, as `conform.py`'s checks are: it feeds no table, and an edit to it must not move either key. Only the walk it shares with the replay lives in the kernel.
- The kernel forbids unsafe code and needs no C++ compiler. A call into HarfBuzz is `unsafe`, so the binding is `engine/sweep-rs/src/hb.rs`, the one module of the sweep crate that allows it.
- `engine/tools/sweep_exec.py` builds and runs the binary with the relink-lock discipline `kernel_exec.LOCK_PATH` describes, and `make sweep-check` is the crate's `cargo fmt`, clippy and test gate.

### The real HarfBuzz, at the version uharfbuzz bundles

The gate checks the shaper that applications run, so the crate links HarfBuzz itself through its C API and no Rust port of it.

- The source is the `harfbuzz/src` tree inside the uharfbuzz sdist that `uv.lock` pins by URL and SHA-256. `uv.lock` is then the one authority on the HarfBuzz version for the Python `Shaper` and for the crate, and a uharfbuzz bump moves both.
- `engine/tools/harfbuzz_source.py` fetches the sdist, checks its hash against the lock, and unpacks the tree under `engine/sweep-rs/target/harfbuzz/`, which git and the engine suite's guards already leave alone. `sweep_exec.cargo_build` runs it before cargo.
- `build.rs` reads the uharfbuzz version from `uv.lock`, compiles `harfbuzz.cc` from that tree with the `cc` crate, and fails with the fetch command when the tree is missing. It passes the defines uharfbuzz's own build passes on a POSIX platform, less the CoreText shaper, which the sweep never asks for.
- uharfbuzz builds with `HB_NO_MT`, so a process shapes on one thread. A unit is one process, as it is in the Python pools.
- A test holds `hb_version_string()` in the sweep binary equal to `uharfbuzz.version_string()`.
- `hb.rs` declares the HarfBuzz functions it calls by hand. The `harfbuzz-sys` crate vendors an older HarfBuzz and would be a second authority on the version.

### What crosses the process boundary

Python hands the binary facts about the font that it already computes, in one JSON file a run (`sweep_exec.sweep_facts`, gate-side like the binary: `conform.py` is in the settle memo's key): the glyph order, and by glyph id the `hmtx` advance, the entry and exit anchors in font units, and the outline class the split-buffer check compares; the kern sides by glyph name, with the kern values by side pair; the boundary glyph names and the splitter and alphabet code points; and by settled cell, under its `cell_label`, the glyph name the build minted for it. The binary normalizes the names as `conform.normalize_expected` and `normalize_actual` do, and reads the font file only through HarfBuzz.

The `sweep-font` subcommand takes the spec dump, the facts file, the font, a configuration's features and a unit's window ceiling, and either the maximum length with the unit's last symbol and trigger letters, or the unit's list of texts on standard input, one a line as hexadecimal code points. It writes a `ConformanceConfigResult` as JSON: the texts, the shaping runs, the divergence counts by kind, each kind's first-seen rank, the first exemplars, and the comparison modes. It writes its count of texts shaped to stderr as a counter line after each chunk, which the thread waiting on the process copies into the unit's slot of the progress array.

### One walk, in the kernel

The settled-window walk comes out of `Replay` into a type of the kernel library that both the string replay and the sweep hold. The replay adds the rule check and the row store. The sweep adds the shaper, and keeps a window that spells out its whole text out of the memo, as `_SettledWindowWalk._is_pinned` does, so a unit's memory stays bounded by the windows more than one text asks for.

### One home for the checks

`check_glyph_names`, `check_join_gaps`, `check_break_advances`, `check_split_buffer` and `check_isolated_positions` are written once, in `sweep.rs`, with the divergence kinds and messages they have in `conform.py`. While both exist, a test runs both over the same short texts, against the built font and against facts files perturbed to raise each divergence kind, and holds the two results equal field by field. The Python functions and `_conformance_config` are deleted in the phase that moves their last caller.

## Phases

1. **The per-edit sweep.** The walk reads and returns the shared settle memo's rows, so `run_build_gates`' pooled units run `sweep-font`. The overlay and cosmetic configurations move in the same phase, in the deep sweep too, which then prices no spawn process (`WORKER_BASE_BYTES`), and then the Python per-text loop and checks are deleted, with the tests that patch them rewritten against the crate and the references `engine/test_sweep_font.py` holds the binary to deleted with them.

The phase lands green by itself, and the sweep's results on the built font do not change in it.

## Verification

- `make sweep-check` for the sweep crate, `make kernel-gate` for the kernel, `make test-engine` for the pipeline, `make test` for the rest; one gate at a time.
- After the phase, the sweeps it moves green on the built font with the same `sequences`, `sequences_by_config` and `shaping_runs` as before it.
- The fault kit's rows that the conformance sweep catches (`doc/engine-design.md` §10) still fail the sweep.

## Open

- Whether a later phase runs a configuration's units on threads in one process. It needs a HarfBuzz built without `HB_NO_MT`, which departs from uharfbuzz's build, or one font object a thread.
- Whether a length-6 unit's footprint stays under `deep_sweep.settlement_unit_bytes`' price to its last text. No length-6 unit has run to its end: one sampled through its first twelfth held about a third of the price after its walk memo's last doubling and grew by a few percent over that stretch, from a cause not identified (the engine's memos, or the allocator keeping freed pages). Running one unit to its end settles it, and so would giving `ams-sweep` the allocator environment the kernel runs under (`kernel_exec._allocator_environment`).
- Whether the targeted sweep's units are the right size for the binary. `deep_sweep.TARGETED_UNIT_TEXTS` was set for the Python walk, and a unit of that many texts lasts seconds in the binary, so each unit's start (the spec, the facts, the font) and the parent's feeding of its texts are a larger share of it; the targeted run's processes sat well under a full core each. A larger unit, timed over one targeted run, would say.
- Whether the split-buffer check keeps shaping each segment again. A segment is a shorter text of the same sweep, so a memo of segment results by text would save those shaping runs at the cost of holding them.
