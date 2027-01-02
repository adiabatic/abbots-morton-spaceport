# Parallelism

A fan-out runs as many units at once as there are units and usable cores, whichever is fewer. The artifact cycle splits the cores between its two lanes (`split_cores` in `engine/tools/cores.py`), and `make artifact-cycle ARGS=--dry-run` prints the width of each gate's pool with its reason. The table build's width is the threads its re-settle runs on, the usable cores unless a width is stated (`width_of` in `engine/build-blood/build_command.blood`), and never more than those; the rest of the table build runs on one thread. The string replay and the set-table check run side by side, each at the replay's width. The kernel's `witness-rules` takes no width.

## Overriding a width

For a one-off run, set an environment variable or pass the command's flag. Never edit the checked-in values.

| Fan-out                                                    | Variable                        | Flag                              |
| ---------------------------------------------------------- | ------------------------------- | --------------------------------- |
| The table build's re-settle                                | `AMS_KERNEL_THREADS`            | `ams build --kernel-threads`      |
| The string replay and the set-table check beside it        | `AMS_REPLAY_THREADS`            | `ams build --replay-threads`      |
| The ligature outgoing check                                | `AMS_LIGATURE_OUTGOING_THREADS` |                                   |
| The candidate scan of the review corpus and of the accept  | `AMS_REVIEW_SCAN_THREADS`       | `review.build --scan-threads`     |
| `make conform`                                             |                                 | `--jobs`                          |
| `make conform-deep`                                        | `AMS_DEEP_SWEEP_JOBS`           | `--jobs`                          |
| `make replay-deep`                                         | `AMS_DEEP_REPLAY_THREADS`       | `--threads`                       |
| `make resettle-deep`                                       | `AMS_DEEP_RESETTLE_THREADS`     | `--threads`                       |
| A pytest `-n auto` pool, the cycle's among them            | `PYTEST_XDIST_AUTO_NUM_WORKERS` | `-n`                              |

`AMS_DEEP_SWEEP_MEMO_WINDOWS` and `AMS_DEEP_REPLAY_MEMO_WINDOWS` limit how many windows a unit of the deep sweep and of the deep replay keeps in its memos, which is what bounds the memory those checks hold. Lower one, or the width, where either runs a machine short of memory. `make resettle-deep` holds the table's rows in memory as a table build does, and each thread adds the engines it settles with; its journal line records its peak memory, which `make cycle-timings ARGS=--by-step` reports, and a lower `--threads` is what to try where it runs a machine short.

## Measuring

- Read `make cycle-timings` before deciding a run is hung and before choosing a watcher's timeout.
- The kernel's `--cache-stats` flag on `build-tables` and `replay-strings` prints what each memo holds: at each step of the table's build, and for each combination of the sets a replay walks. Use it for any memory argument about the kernel.
- The cycle's summary table and the `rss_gb=` and `footprint_gb=` figures on `[t]` lines give each step's peak memory.
- The `[t]` lines give each step's time: `[t] resettle[every-set]` for the table build's re-settle, and `[t] replay_strings` and `[t] check_set_table` for the two checks that run side by side after it.

## Writing fast code

- Think about the working set before the algorithm: what the code holds live at its peak, for how long, and whether that is the whole corpus, the whole table, one combination of the sets, one unit, or one row. Stream instead of materializing a list. Release a large structure after its last reader, not at function exit. Prefer one pass that folds everything over several passes that each re-read the input.
- Don't buy memory with SSD writes. Writing intermediate data to disk only to read it back later wears the SSD on every pass. Partition the work so each part goes from the code that produces it to the code that consumes it in memory, recompute what is cheap to recompute, and read inputs once, in order, since reads cost the SSD nothing. A scratch spool is the last resort, and a change that adds one states how many bytes a pass writes.
- A pass writes in proportion to what it changes. An output whose bytes would come out the same is not written again: a whole-file writer goes through `engine/pipeline/output_sink.py`'s `write_output` or `replace_output` with `keep_if_equal=True`, which compares the new bytes with the file on disk in chunks and leaves an equal file in place, and the program's writers make the same compare themselves (`replace_output` in `engine/build-blood/kern_output.blood`, and the kernel's table writer). A large output is split so that a small edit rewrites only the parts it touches. A code edit that changes no output and a verdict pass write megabytes; a rune edit writes the rows it changes, which is hundreds of megabytes, since a rune's rows run through every part of each large output; a letter batch writes what it changes.
- Copy a built tree in a new test with `engine/fixtures/tree_copy.py`'s `copytree`, which clones each file on macOS, where `shutil.copytree` writes every byte to the SSD.
- A perf check writes no more than 1 GB of its own, but for the fault kit, each of whose rows compiles the program when its patch changes a Blood source, which rewrites the Blood compiler's store, and which writes no more than `WRITE_CAP_BYTES` in engine/tools/fault_kit.py, whose comment argues it. A perf check's timed runs write no outputs, so it trades timing fidelity for SSD wear rather than the other way round.
- Tests, side trees and agents' throwaway files go to scratch held in memory, never under the checkout, which is on the SSD; what someone is to read later goes in `tmp/` or `var/`, as AGENTS.md says. A side tree comes from `engine/tools/scratch_tree.py`, whose `env` sets `TMPDIR` for it, and that takes `blood test`'s scratch and pytest's directories with it. On a Mac, `make blood-check`, `make test-engine` and the cycle's gate:engine-contracts put their own `TMPDIR` on a RAM disk (engine/tools/blood_scratch.py), and so does a direct `uv run pytest` over engine/ with workers (`-n auto`); one without workers writes to the SSD. A pytest run leaves tens to hundreds of megabytes of directories and a whole engine suite about 1.5 GB; a `blood test` run holds about 80 MB of scratch per job; and a tree at a path Blood has not seen gets a store of its own in Blood's cache, hundreds of megabytes once the program and the packages' tests have compiled, which is why a workflow reuses a fixed pair of tree names per lane for its whole run. `BLOOD_CACHE_DIR` stays at the machine's cache unless a run has a reason to move it.
- Estimate the cost of the most frequently run code at the scale it runs at. A cost that is negligible per call dominates the build when the call runs per window, per candidate, or per row. Move invariant work out of the loop, memoize on the key the caller actually varies, and avoid intermediate strings, dicts, or `Vec`s that the next line only takes apart.
- In Python, prefer idioms that run in C: comprehensions, `dict` and `set` lookups, `bytes` and `memoryview`, tuple keys, and the standard library's compiled paths. When a Python pass is still the bottleneck, the fix is usually to move it into the Blood packages, not to write a cleverer loop.
- In Blood, pay as much attention to allocation and copying as to asymptotics: borrow instead of calling `.clone()`, size a `Vec` up front when the count is known (`Vec.with_capacity`), keep per-entry structures flat, and loop over a collection once instead of collecting between stages. `make blood-check` counts the copies `blood lint` finds inside loops (`clone_in_loop`) without failing on them, so look at a new one in code that runs per window or per row.
- Measure a performance change before relying on it. When two versions perform the same, choose the clearer one.
