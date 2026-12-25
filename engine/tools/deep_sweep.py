"""The deep form of gate:conform: the same font-versus-settlement sweep as the per-edit sweep, at maximum length 5 by default (`--max-length` refuses anything below the per-edit sweep's 4). The per-edit sweep shapes every text up to four letters and checks what only shaping the compiled font can test: HarfBuzz's application semantics over the rule shapes the lookup contains. Whether the six-slot window is sufficient for the texts the tables were built for is checked by the kernel's string replay, which `run_build` runs on every build. This tool asks the shaper's question at a depth the per-edit sweep cannot afford, over texts long enough to reach a letter's fourth lookahead slot, which no per-edit sweep text reaches.

It runs on demand (`make conform-deep`), not per edit. Its green record is keyed on `artifact_cycle.deep_sweep_skip_lines`, whose docstring says why a rune edit that adds no new rule shape leaves the sweep current and what its green does not vouch for, and `artifact_cycle.record_deep_sweep_green` decides the maximum length the record holds; the green line names that length when it differs from the run's. The per-edit sweep's key is built from the same lines (`artifact_cycle.conform_skip_fingerprint`). The cycle reports the sweep `due` or current each pass (`artifact_cycle.deep_sweep_status`), but no gate depends on it: a due deep sweep means it should be run, and the cycle does not fail.

The per-edit sweep's split-buffer check (every text split at a boundary shapes the same as its segments shaped alone) runs at this depth too, and this is the only place it covers texts longer than the per-edit sweep's maximum length, since no build step shapes a length-5 text. The ZWNJ glyph's own properties (zero advance, no ink) need no depth: read-back checks them in the font bytes on every build.

Each settlement configuration other than `default` differs from it only through the few runes its features rename (`conform.renamed_runes`; the plan line names them). So the sweep shapes `default` over every text and each other configuration only over the texts that name one of those runes (`sweep_triggers`), when a plan-time check passes for it: every policy record gated on one of its features belongs to a rune that feature renames, or is confined to such runes by its right slot (`conform.unconfined_feature_records`). A text that names none of those runes then reaches the font's settlement lookup with the glyphs `default` gives it, since the stylistic sets' lookups rename only those runes and the settlement lookup is the same in every configuration, and settles as it does under `default`, since no record or unlock row that reads the configuration's features fires on any of its windows. Its comparison is `default`'s, which this sweep makes. A configuration that fails the check, or renames nothing, is swept over every text, and the plan line names which texts each configuration shapes and any records that failed the check. The per-edit sweep stays exhaustive in every settlement configuration.

With `conform.COMBINED_CONFIGS_SWEPT` on, the sweep also covers the combinations of stylistic sets no settlement configuration holds (`conform.combined_configs`), each as one unit over the texts that name a rune of each of its sets' groups (`conform.combined_groups`), up to `conform.COMBINED_MAX_LENGTH` however deep the sweep goes, so a green at maximum length 6 covers them at 5. The per-edit sweep takes each combination over the same texts to its own maximum length, so the two agree on what a combination needs. A combination skips the texts a smaller subset's units compare, by the argument above made one set at a time: a set whose records fail the check takes no part in the skipping.

The sweep runs in the sweep binary's driver (`ams-sweep sweep-run`, `engine/sweep-blood/sweep_run.blood`, whose head describes the run), which this tool asks for its plan and its run through `engine/tools/sweep_run_exec.py`. Before the driver starts, the build binary writes the facts file every unit reads into a scratch directory removed when the run ends (`ams-build sweep-facts`, through `sweep_run_exec.facts_written`, over the tables and the kern assignment the build left). The driver cuts the units: the ss10 overlay whole, each cosmetic configuration whole at `conform.COSMETIC_MAX_LENGTH`, each settlement configuration once per alphabet symbol, over the texts that end in that symbol and, in a configuration that skips texts, contain one of its trigger letters, and each combination whole, over the texts that contain a letter of each of its trigger groups, the settlement units and the combinations' together largest first. Every unit is one `ams-sweep sweep-font` process the driver starts and reaps, `jobs` at once whatever their kind. A settlement unit's process settles each text through the kernel's settled-window walk and shapes it with the HarfBuzz it links; a cosmetic configuration's does the same under its settlement features and expects the cosmetic copies' names, and the overlay's settles nothing (`engine/sweep-blood/sweep.blood` has the three kinds). When a unit fails, the units still queued never start and every unit's process is killed before the driver exits naming it, which this tool reports as an error. A stop signal (SIGINT, SIGTERM or SIGHUP, `artifact_cycle.stop_signals`) is forwarded to the driver, which kills every unit the same way and waits for their pipes to close, and the run then exits with 128 plus the signal's number, recording nothing. A settlement unit's walk shares no memo file and keeps every distinct window it settles except the pinned ones (the walk's horizon, `engine/kernel-blood/walk.blood`) until its last text, or until its next text could take its memos past the window ceiling below. Every window whose right slots reach its text's end names the unit's symbol, so a unit keeps all of that reuse while it holds the window; a window whose right slots stop at a boundary before the text's end does not, so each unit whose texts reach it settles it again. The driver merges the results per configuration and then across configurations, and each configuration's summed sequences must equal every text of length 1 to its maximum length, or in a configuration that skips texts every such text that contains one of its trigger letters, before the summary is written, so the summary and its exemplars are the ones a single walk per configuration gives, whatever the width and the order in which units finish. Only the summary's `pass` says whether the font passed: the driver finishes a run whose units diverged as it finishes a clean one. This tool holds the driver to what it asked for as well: the plan must count, for every configuration the sweeps cover in order (`conform.swept_configs`), every text of its lengths, or of them every one that holds a letter of each of its trigger groups, as this tool counts them apart from the driver (`sweep_run_exec.expected_texts`), and the answer must count what the plan did (`sweep_run_exec.Answer.held_to`). A plan or an answer that does not, like a unit that failed, stops the sweep with the driver's or the mismatch's message and records nothing, so no green stands on a run other than the one asked for.

A settlement unit holds its walk memo beside a fixed amount (DEEP_SWEEP_UNIT_BYTES): the spec, the facts, the font HarfBuzz shapes with, the settled records, the split-buffer check's segment memo, which `SEGMENT_MEMO_LENGTH` bounds whatever the maximum length, and the engine's memos, which the walk releases every `ENGINE_WINDOWS` settles (`engine/sweep-blood/sweep.blood` holds both), so neither memo grows with the texts. The walk memo grows through the walk until it would pass the window ceiling (`sweep_memo_windows`: DEEP_SWEEP_MEMO_WINDOWS unless `AMS_DEEP_SWEEP_MEMO_WINDOWS` states another). Before a text that could take it past the ceiling, the walk releases its memos and its engine's and continues, settling again any window it meets after that, and the release keeps the walk memo's table, so the memo never grows past the table that holds the ceiling. That table doubles when it fills and holds the old table beside the new one while it moves its windows, so a unit's footprint peaks at its last doubling, which DEEP_SWEEP_WINDOW_BYTES prices at its most per window. The width is fixed before any unit is started, from the driver's count of units (`sweep_run_exec.plan`) and the price of a settlement unit at its ceiling (`settlement_unit_bytes`), which no unit's walk passes at any maximum length or on any alphabet, so neither moves the price or the width; at maximum length 5 no walk reaches the ceiling, and DEEP_SWEEP_MEMO_WINDOWS's comment holds each measured unit against its price. `sweep_width` fits that many units into the machine's memory, capped at the cores and the unit count, so every fleet machine sweeps as many units at once as it has cores, which `engine/test_deep_sweep.py` checks. A combination's unit walks as a settlement unit does, under the same ceiling, and is priced as one. The overlay's and a cosmetic configuration's process holds what DEEP_SWEEP_WHOLE_UNIT_BYTES prices, since neither walks far, which is no more than any settlement unit's price, so the slots they take first are priced as settlement units' and the width is counted in settlement units alone. When even one settlement unit does not fit, which only a ceiling stated far above DEEP_SWEEP_MEMO_WINDOWS can cause on a fleet machine, `memory_shortfall` says so before anything is started: a warning when it exceeds the memory less the reserve, and a refusal without a stated width when it exceeds the machine's memory in all. This process holds the spec and the driver holds the units' slots, both well inside the reserve. Each unit's peak footprint is recorded, read by the driver between its process's exit and its reap, the resident peak where the footprint cannot be read, and the run's check line in the cycle-timings journal records each configuration's highest unit peak beside its estimate, so a real run can be held against the estimate.

While the units run, the driver prints a progress report every 20 minutes (`REPORT_SECONDS_DEFAULT`; `AMS_DEEP_SWEEP_REPORT_SECONDS` sets another interval for a debugging run), which this process passes on as it arrives. Each report states, in total and then per configuration over the configuration's units, the texts shaped out of the texts to shape, the time elapsed, the rate since the last report, the estimated finish, and the footprint of every running unit's process with the machine's swap in use; `engine/sweep-blood/sweep_report.blood` says how the estimate is made.

The total is a `[progress] <k>/<n> texts` counter line in `console`'s protocol, and the rest of the report rides on the same line: `console.parse_line` reads the counter's two bare counts and takes everything after them as the unit, which the artifact cycle's console reprints verbatim after the counts, which it formats with `console.fmt_count`. The two counts stay bare because the parser reads only digits there; every other count and duration in the report goes through `fmt_count` and `fmt_duration`. Each configuration gets a `deep sweep[<config>]: ` line after it, which sums its units and counts the ones running and finished. It is not a protocol line, so the cycle's console logs it without surfacing it, as it does the per-configuration peak lines at the end, while `tail -f` shows every line. Making them counter lines too would not show them: the console keeps only the latest counter of a burst and surfaces it a heartbeat later.

A green run also refreshes gate:conform's green record, when the per-edit sweep's key did not change during the run, because a sweep at depth N covers every text the per-edit sweep at depth 4 shapes: it shapes each one in every configuration, or, in a configuration that skips it, in `default`, where the configuration shapes and settles it as `default` does. The next cycle can then skip the per-edit sweep. At or past the deep replay's maximum length it also refreshes the deep replay's record (`engine.tools.deep_replay`), because it settles every text it shapes against the table or tables in the font, and every text it skips settles as it does in `default`, where it is settled. Where the font ships the table `every-set`, that is the record of that table alone, and the settlement configurations' own tables stay due until the deep replay walks them (`refresh_deep_replay`). Both refreshes rest on the plan-time check, so neither runs unless the check passed in every configuration. That record holds the rune digests, read before `record_key` checks that the tables on disk were built from the sources on disk, and the deep replay's structure stamp (`artifact_cycle.deep_replay_structure_stamp`) and the tables' imported windows, read after that check and before `main` makes it again, so the stamp and the windows are read between two checks that each found the tables on disk built from the sources on disk, and the refresh is skipped when a rune changed while the sweep ran. The checks show that match at two moments, not throughout, and after the second the sweep loads the spec, builds the programs from the sources on disk, and reads the tables and the font, so a source change that lands after the runes are read can leave the record naming other sources than the build the sweep read. That gap errs toward due while the sources and tables on disk differ from what the record names, since the deep replay's status compares the record with them and reports what moved. It errs toward current when they return to what the record names before the next status, as when the change is undone and the tables rebuilt: the status can then read current for tables no walk or sweep at that depth checked under the sources the record names. `artifact_cycle.record_deep_replay_green` decides the maximum length the refreshed record holds, and the refresh line names it when it differs from the sweep's.

`--targeted` runs the same per-text checks over the texts the `settle:bk1-la4` rules give instead of over every text up to a maximum length. Such a rule reads one glyph before its input and four after it (`targeted_rule`), so it can match only a run of at least six glyphs, and no text at the sweep's default maximum length reaches one. For each such rule in each settlement configuration's table the mode shapes its certificate, the token stream the kernel built to make it fire (`table.DecisionTable.certificates`, which otherwise only the witness stage settles), and every text whose six positions take a family from its backtrack class, its input and its four lookahead classes, alone and after each alphabet symbol, so the backtrack letter's own left varies too. The driver reads the rules and certificates from the settlement tables' heads, spells the texts, deduplicates each configuration's and cuts them into units of at least TARGETED_UNIT_TEXTS texts (`engine/sweep-blood/sweep_targeted.blood`), and runs each as it runs a settlement unit: one `ams-sweep sweep-font` process over the unit's texts, handed to it on its standard input in sweep order, its walk's horizon the unit's longest text. The walk keeps and releases its memos as a settlement unit's does, so DEEP_SWEEP_MEMO_WINDOWS bounds a unit and `settlement_unit_bytes` prices it, and the run reports per configuration how many of these rules' certificates it shaped. It is targeted, not exhaustive: it misses a fault that appears only where these rules meet other rules in contexts the enumeration does not produce, and it places no ZWNJ where no context class names one. The plan must count, for every settlement configuration in order, the `settle:bk1-la4` rules this tool counted in the heads it keyed the run on (`targeted_key`), and the answer the rules, guards and texts the plan counted, or the run stops with the mismatch and records nothing. Its green record (`cycle_paths.TARGETED_SWEEP_GREEN`) is keyed on `targeted_lines`, and `--targeted --status` asks whether it is due (`targeted_status`). It runs on demand: the artifact cycle neither runs nor reports it, and a green targeted run refreshes no other record.

Where a build ships the table `every-set` (`every_set.asked`), the font's rules are that table's, so the targeted mode takes its `settle:bk1-la4` rules in place of the settlement configurations' (`targeted_tables`) and shapes their texts under every combination of the stylistic sets (`targeted_configs`). A rule of that table names each letter it reads after its backtrack with that letter's sets, so it gives a combination only the texts of the letters the combination's sets pick, and a rule or a certificate that asks for one set both on and off, which no text holds, is refused. A combination shapes only the texts in which each of its sets changes a letter, since any other text settles and shapes as it does under fewer sets, where it is shaped too.

Run as: uv run python -m engine.tools.deep_sweep, or through `make conform-deep`.

"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TypeVar
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline import conform, every_set, fingerprint, kern, run_build, table
from engine.pipeline.model import ResolvedSpec
from engine.pipeline.table import DecisionTable, Rule
from engine.tools import (
    console,
    cycle_paths,
    memory_budget,
    peak_rss,
    sweep_binary,
    sweep_facts_exec,
    sweep_run_exec,
)
from engine.tools.artifact_cycle import (
    CONFORM_MAX_LENGTH_DEFAULT,
    DEEP_REPLAY_MAX_LENGTH_DEFAULT,
    DEEP_SWEEP_MAX_LENGTH_DEFAULT,
    CycleStopped,
    clear_contradicted_green,
    conform_skip_files,
    conform_skip_fingerprint,
    deep_replay_green_path,
    deep_replay_structure_stamp,
    deep_sweep_skip_files,
    deep_sweep_skip_fingerprint,
    deep_sweep_skip_lines,
    deep_sweep_status,
    moved_inputs_note,
    read_green_record,
    record_deep_replay_green,
    record_deep_sweep_green,
    record_green,
    stop_signals,
    tables_imports_digest,
)
from engine.tools.cycle_timings import CheckResult, record_check
from engine.tools.green_record import _digest_lines

SUMMARY_NAME = "deep_sweep_summary.json"

CHECK = "conform-deep"

TARGETED_SUMMARY_NAME = "deep_sweep_targeted_summary.json"

TARGETED_CHECK = "conform-deep-targeted"

TARGETED_CLASS = "settle:bk1-la4"

TARGETED_COMMAND = "`make conform-deep ARGS='--targeted'`"

STALE_TABLES = "the build artifacts are stale relative to the runes on disk — run `make artifact-cycle` (or `make review-cycle`) first, so the deep sweep never shapes a font the sources have outgrown"

# The fewest texts in a targeted unit, all but each configuration's last, as the sweep driver cuts them (`plan_targeted` in engine/sweep-blood/sweep_targeted.blood). What a unit pays before its first text is small beside its shaping. The figures that follow are measured with the Rust program. On the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode, an `ams-sweep` process alone launches, reads the spec and the facts, opens the font and shapes one text in about 20 ms, and reads a list of this many texts in about 15 ms more, while among 18 at once a unit of this many texts takes a median 8.8 s of its process's CPU over about 13.5 s. A Python driver spent a median 0.04 s spawning each process and 0.04 s of its CPU spelling the unit's texts for its standard input, and the unit's slot held no process while it did. A unit's walk shares windows only within itself, but a unit sixteen times this size saves only 1% of the processes' CPU, so the size moves a run's time only through the slots it leaves idle, between units and at the end. Full targeted runs on that machine at width 18 in Low Power Mode, with the texts spelled at three times that cost, took 447.0 and 451.7 s at 16,384 texts a unit, 449.2 and 453.3 s at this size, 451.3 s at 262,144, and 475.8 s at 1,048,576, whose last units leave slots idle for the run's last 161 s. At that cost they took 450.9 s at 16,384, where four times as many processes take twice the parent's CPU, and 441.7 and 442.6 s at this size, the fastest size timed. The `conform-deep-targeted` check lines with those times in the cycle-timings journal also hold each configuration's highest unit peak, which grows with the unit's list of texts, from 0.02 GB at 16,384 texts to 0.13 GB at 1,048,576.
TARGETED_UNIT_TEXTS = 65_536

JOBS_ENV = "AMS_DEEP_SWEEP_JOBS"

REPORT_ENV = "AMS_DEEP_SWEEP_REPORT_SECONDS"

MEMO_WINDOWS_ENV = "AMS_DEEP_SWEEP_MEMO_WINDOWS"

REPORT_SECONDS_DEFAULT = 20 * 60.0

# What one settlement unit's `ams-sweep` process holds per window of its ceiling at its peak, the variable term of its price (`settlement_unit_bytes`). The walk memo is a hash table from a window key to its outcome (`WordMap` in `engine/kernel-blood/words.blood`), 8 bytes of key and 4 of outcome a bucket. The table holds at most 7/8 of its buckets and doubles them when it fills, holding the old table beside the new one while it moves its windows, so a walk's peak is its last doubling's two tables. Per window held that is highest just past a doubling: 1.5 times the new table's buckets, over the 7/16 of them that the old table filled, 41.1 bytes at 12 bytes a bucket. The constant is that figure at the 33 bytes a bucket of the Rust program's table, which DEEP_SWEEP_MEMO_WINDOWS's comment measures, 113.1 bytes, rounded up to the byte, so it books more than this table takes. A release empties the memo and keeps its table (`Walk.release`), so a walk at its ceiling holds the table that holds the ceiling and never allocates the next. Nothing else the process holds grows with the windows: the walk releases the engine's memos every `ENGINE_WINDOWS` settles (`engine/sweep-blood/sweep.blood`), and the settled records and their labels grow with distinct records. Every unit DEEP_SWEEP_MEMO_WINDOWS's comment measures peaks within DEEP_SWEEP_UNIT_BYTES of its last doubling's two tables at 33 bytes a bucket, so this constant holds however many windows the walk keeps; re-measure when the window key or outcome changes size or the walk's memo becomes another kind of table.
DEEP_SWEEP_WINDOW_BYTES = 114

# What one settlement unit's `ams-sweep` process holds besides its walk memo, the fixed term of its price (`settlement_unit_bytes`): the binary, the spec, the facts, the font HarfBuzz shapes with, the settled records and their labels, the split-buffer check's segment memo, which `SEGMENT_MEMO_LENGTH` in `engine/sweep-blood/sweep.blood` bounds whatever the maximum length, and the engine's memos between releases. In each run DEEP_SWEEP_MEMO_WINDOWS's comment measures, all of the Rust program, the peak less the walk memo's two tables at its last doubling (1.5 times the Rust table's 33 bytes a bucket of the larger) is 23.8 to 35.6 MB of footprint and 36.3 to 51.2 MB resident, the resident set the higher because it also counts the pages the binary and the font are mapped into. Those readings are of units without the split-buffer check's segment memo, which at maximum length 5 holds every segment `SEGMENT_MEMO_LENGTH` allows in every unit: `default`'s unit of ·Tea at maximum length 5, run alone three times with the memo and three without, interleaved, on the same machine in Low Power Mode on 2026-11-30, peaked at 87.0 to 88.7 MB of footprint and 105.6 to 108.5 MB resident with it against 75.8 to 82.2 MB and 95.5 to 99.7 MB without, and the memo whole adds 16.0 MB to a unit at maximum length 4 (`artifact_cycle.CONFORM_SWEEP_UNIT_BYTES`' comment). The constant is the highest reading above with that 16.0 MB beside it, 67.2 MB, plus a quarter, rounded up to the tenth of a gigabyte, because a cost that is too low pushes the machine into swap. A targeted unit also holds its list of texts, a few megabytes at TARGETED_UNIT_TEXTS texts, and in the targeted run DEEP_SWEEP_MEMO_WINDOWS's comment records each configuration's highest unit peaks whole at 30.2 to 33.3 MB of footprint, below this term alone.
DEEP_SWEEP_UNIT_BYTES = 100_000_000

# The most windows one settlement unit's walk memo holds (the binary's `--memo-windows`; `AMS_DEEP_SWEEP_MEMO_WINDOWS` states another through `sweep_memo_windows`). Before a text that could take its memos past the ceiling, the walk releases them and its engine's and continues, settling again the windows it meets after that (`engine/sweep-blood/sweep.blood`). It is counted in windows, not bytes, so a walk releases at the same point on every machine. The value is 7/8 of 2^23, the most windows a table of 2^23 buckets holds before it doubles, so a walk at the ceiling fills that table and never allocates the next (DEEP_SWEEP_WINDOW_BYTES). `settlement_unit_bytes` prices every settlement unit at its ceiling, 0.94 GB here, so every fleet machine sweeps as many units at once as it has cores at any maximum length and on any alphabet, which `engine/test_deep_sweep.py` checks. The next table size, 14,680,064 windows, would price a unit at 1.77 GB and narrow the 32 GiB HP desktop to 13 units, so this is the largest ceiling, and the fewest releases, at which every fleet machine sweeps on every core. Python walks of `default`'s ·Utter unit at maximum length 6 on the alphabet with ·Way (#497) took within 0.4% of each other capped at three ceilings, and less time capped than uncapped; no `ams-sweep` walk at maximum length 6 has been timed against its ceiling.
# Measured with the Rust program, as every `ams-sweep` run below is, on the 18-core M5 Pro 48 GiB MacBook Pro on the alphabet of all 44 letters, in Low Power Mode, by running `ams-sweep sweep-font` with `--cache-stats` under `/usr/bin/time -l` over the built font and its facts, seven units at once beside an eighth sampled every 2 s, and ·Tea's unit at maximum length 5 once more alone. At maximum length 5, `default`'s units of the texts that end in ·Pea, ·Tea, ·Eat and ·Utter hold 876,261 to 876,293 windows at their end, in tables of 2^20 buckets, and peak at 96.2 to 101.6 MB resident and 76.7 to 82.4 MB of footprint; the space's unit holds 778,018 and peaks at 90.6 and 71.1 MB; and ss03's ·Utter unit, which shapes only the texts that name a rune ss03 renames, holds 165,499 in 2^18 buckets and peaks at 49.3 and 42.9 MB. So no settlement unit at maximum length 5 holds more than an eighth of the ceiling or releases, and each peaks at a ninth of its price or less. A combination's unit is not among those readings: it walks its texts whole and can hold more windows than a settlement unit, as it does on the mini alphabet, so its peak is still to be measured. The ceiling bounds it as it does any other unit, so its price holds. ·Tea's unit with a ceiling of 458,752 windows, 7/8 of 2^19, releases, settles 4.6% more windows (9,115,979 against 8,715,193), and peaks at 67.6 and 55.1 MB with its table at 2^19 buckets, and with a ceiling of 100,000 it settles 53.9% more and peaks at 53.0 and 33.9 MB with its table at 2^17, so the release holds the memo to the ceiling's table. `default`'s ·Utter unit at maximum length 6 keeps the windows of its length-5 texts, which no longer spell out a whole text at its horizon, and passes 3,670,016 windows among them, doubling its table to 2^23 buckets there: stopped after 482 s it had peaked at 466.4 MB resident and 450.8 MB of footprint, and in a second run, sampled every 2 s, its footprint after the doubling stays between 0.30 and 0.33 GB through its first 19,403,681 texts of 234,330,768, against the 0.94 GB price. A third run of that unit, sampled every 60 s, holds 0.33 to 0.35 GB of footprint from the doubling to its last sample, at 233,706,401 of its 234,330,768 texts, and peaks at 0.45 GB, so the price holds to the end of a unit at maximum length 6. The first full run at maximum length 5 through `ams-sweep`, on the same machine and alphabet at width 18 in Low Power Mode, took 2,072 s against the last Python run's 4,008 s, with every settlement configuration's highest unit at 0.070 to 0.079 GB of footprint against the 0.94 GB price; the two runs' `conform-deep` check lines in the cycle-timings journal hold both. The first full run at maximum length 6 through `ams-sweep`, on the same machine and alphabet at width 18 in Low Power Mode, took 38,178 s over its 17,657,306,860 texts, with every settlement configuration's highest unit at 0.47 to 0.56 GB of footprint against the 0.94 GB price, which its `conform-deep` check line holds. The first targeted run through `ams-sweep` (`--targeted`), on the same machine and alphabet at width 18 in Low Power Mode, took 455 s against the last Python targeted run's 606 s, each beside one other single-core sweep, with every settlement configuration's highest unit at 0.030 to 0.033 GB of footprint against the 0.94 GB price; the two runs' `conform-deep-targeted` check lines hold both.
DEEP_SWEEP_MEMO_WINDOWS = 7_340_032

# What the `ams-sweep` process of the ss10 overlay or of a cosmetic configuration, each swept whole, holds at its peak, the estimate the run's check line records for those configurations: the binary, the spec, the facts and the font HarfBuzz shapes with, as a settlement unit's does, and for a cosmetic configuration the settled records, the engine's memos and the walk memo of its texts up to `conform.COSMETIC_MAX_LENGTH`, while the overlay settles nothing. Measured with the Rust program on the 18-core M5 Pro 48 GiB MacBook Pro on the alphabet of all 44 letters, in Low Power Mode, by running each unit's `ams-sweep sweep-font` process twice over the built font and its facts, one at a time beside one other single-core sweep: the overlay's 2,256 texts peak at 13.5 to 13.8 MB of footprint and 18.4 to 18.6 MB resident, and each cosmetic configuration's 106,079 texts at 20.6 to 20.9 MB and 25.6 to 25.9 MB. In the first full run at maximum length 5 that swept these units through `ams-sweep`, on the same machine and alphabet at width 18 in Low Power Mode, the overlay peaked at 13.7 MB of footprint and the cosmetic configurations at 25.3 and 26.0 MB, which that run's `conform-deep` check line in the cycle-timings journal holds. The constant is the highest, 26.0 MB, plus a quarter, rounded up to the tenth of a gigabyte, as DEEP_SWEEP_UNIT_BYTES is; re-measure when a cosmetic configuration's texts or `conform.COSMETIC_MAX_LENGTH` grow. It is no more than DEEP_SWEEP_UNIT_BYTES, the least a settlement unit is priced at under any ceiling, so a slot priced for a settlement unit holds one of these, which `engine/test_deep_sweep.py` checks, and the width is counted in settlement units alone (`sweep_width`).
DEEP_SWEEP_WHOLE_UNIT_BYTES = 100_000_000


@dataclass(frozen=True)
class SweepInputs:
    """What every run of the driver reads beside its request: the spec, the facts file the build binary wrote for the font (`sweep_run_exec.facts_written`), and the font."""

    spec: ResolvedSpec
    facts: Path
    font: Path


@contextmanager
def sweep_inputs(prefix: str) -> Iterator[SweepInputs]:
    """Load the spec and write the facts for engine/out/build's font into a scratch directory named with `prefix`, removed when the block ends, over the tables stamped from the sources on disk and the kern assignment beside the font (`build_kern_classes`). A refusal of the facts stops with its message (`sweep_facts_exec.SweepFactsRunError`)."""
    from engine.pipeline.spec_load import load_default_spec

    spec = load_default_spec()
    kern_classes = build_kern_classes()
    try:
        with sweep_run_exec.facts_written(
            spec, run_build.OUT_DIR, run_build.tables_inputs(), kern_classes, prefix
        ) as facts:
            yield SweepInputs(spec, facts, run_build.OUT_DIR / sweep_run_exec.FONT_NAME)
    except sweep_facts_exec.SweepFactsRunError as refused:
        raise SystemExit(f"deep sweep: the sweep's facts were refused: {refused}") from None


@dataclass(frozen=True)
class SweepPlan:
    """What the sweep settles before it starts any unit: the spec, how many units the driver cuts (`sweep_run_exec.plan`), the window ceiling each settlement unit's walk releases its memos at (`sweep_memo_windows`), the plan-time check's outcome (`sweep_triggers`): the runes whose texts alone each configuration that skips texts shapes, the trigger groups whose letters those texts hold, a combination's among them (`conform.trigger_letters`, `conform.combined_triggers`), and the records that failed the check in each configuration that failed it, the configurations the run covers (`conform.swept_configs`), the groups of runes a text of each combination names a rune of (`conform.combined_groups`), and the texts each configuration's units shape between them, which the plan and the answer must count (`sweep_run_exec.expected_texts`)."""

    spec: ResolvedSpec
    units: int
    memo_windows: int
    trigger_runes: Mapping[str, frozenset[str]] = field(default_factory=dict)
    unconfined: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    letters: Mapping[str, tuple[frozenset[str], ...]] = field(default_factory=dict)
    texts: Mapping[str, int] = field(default_factory=dict)
    configs: tuple[str, ...] = conform.ACCEPTANCE_CONFIGS
    combined: Mapping[str, tuple[frozenset[str], ...]] = field(default_factory=dict)


def sweep_triggers(spec: ResolvedSpec) -> tuple[dict[str, frozenset[str]], dict[str, tuple[str, ...]]]:
    """Return the plan-time check's outcome over the settlement configurations: the runes each configuration that may skip texts renames (`conform.renamed_runes`), and the records that failed the check (`conform.unconfined_feature_records`) in each configuration that failed it. A configuration that renames runes and passes the check settles and shapes a text that names none of them as `default` does: its stylistic sets' lookups rename only those runes, the font's settlement lookup is the same in every configuration, and no record or unlock row that reads its features fires on a window of such a text. `default` sweeps every text, so its units shape that text against the same font and the same settlement. A configuration that renames nothing, or that fails the check, shapes every text."""
    triggers: dict[str, frozenset[str]] = {}
    unconfined: dict[str, tuple[str, ...]] = {}
    for config in conform.SETTLEMENT_CONFIGS:
        records = conform.unconfined_feature_records(spec, config)
        if records:
            unconfined[config] = records
            continue
        runes = conform.renamed_runes(spec, config)
        if runes:
            triggers[config] = runes
    return triggers, unconfined


def _series(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def triggers_clause(plan: SweepPlan) -> str:
    """Return the plan line's clause naming the texts each settlement configuration shapes: every text, or only the ones that name the runes it renames, and for each configuration that failed the plan-time check, the records that failed it; then the texts each combination the run covers shapes."""
    groups: dict[frozenset[str], list[str]] = {}
    for config in conform.SETTLEMENT_CONFIGS:
        if config in plan.trigger_runes:
            groups.setdefault(plan.trigger_runes[config], []).append(config)
    whole = [
        config
        for config in conform.SETTLEMENT_CONFIGS
        if config not in plan.trigger_runes and config not in plan.unconfined
    ]
    parts = [f"{_series(whole)} {'shapes' if len(whole) == 1 else 'shape'} every text"] if whole else []
    parts += [
        f"{_series(configs)} only the texts that name {_series(sorted(runes))}"
        for runes, configs in groups.items()
    ]
    clause = "settlement configurations: " + "; ".join(parts)
    if plan.trigger_runes:
        clause += ", since every record gated on their features restricts a slot of its window to a rune they rename"
    for config, records in plan.unconfined.items():
        clause += f"; {config} shapes every text because {_series(list(records))} {'is' if len(records) == 1 else 'are'} not confined to the runes its feature renames"
    if plan.combined:
        clause += "; combined configurations, one unit each: " + "; ".join(
            f"{config} {f'only {named_groups(groups)}' if groups else 'every text'}"
            for config, groups in plan.combined.items()
        )
    return clause


def named_groups(groups: Sequence[frozenset[str]]) -> str:
    """Return the clause for the texts that name a rune of each of `groups`: `the texts that name qsIt and one of qsOwe and qsTea`."""
    names = [
        _series(sorted(runes)) if len(runes) == 1 else f"one of {_series(sorted(runes))}" for runes in groups
    ]
    return f"the texts that name {_series(names)}"


def settlement_unit_bytes(memo_windows: int) -> int:
    """Return what one settlement unit's `ams-sweep` process needs at its peak when its walk releases its memos before they pass `memo_windows`: DEEP_SWEEP_UNIT_BYTES plus DEEP_SWEEP_WINDOW_BYTES for each window of the ceiling, since the walk memo never holds more. A targeted unit is the same process over a list of texts and is priced the same."""
    return DEEP_SWEEP_UNIT_BYTES + memo_windows * DEEP_SWEEP_WINDOW_BYTES


def _width_cap(units: int, ncores: int | None) -> int:
    """Return the cap on units at once: the smaller of the unit count and the usable cores."""
    return min(ncores or memory_budget.usable_cores(), units)


def sweep_width(
    settlement_bytes: int,
    units: int,
    *,
    ncores: int | None = None,
    total_bytes: int | None = None,
) -> int:
    """Return how many of `units` units sweep at once: `memory_budget.how_many_fit` over `settlement_bytes`, one settlement unit's price, capped at the unit count and the cores, and floored at one. Every unit is an `ams-sweep` process in a slot of its own, and the overlay and the cosmetic configurations, which `run_sweep` starts first, hold less than any settlement unit is priced at (DEEP_SWEEP_WHOLE_UNIT_BYTES), so a slot priced for a settlement unit holds a unit of any kind and the width is counted in settlement units alone, in either mode. `ncores` and `total_bytes` are keywords so a test can compute the width for an invented machine."""
    return memory_budget.how_many_fit(
        settlement_bytes, cap=_width_cap(units, ncores), total_bytes=total_bytes
    )


def sweep_width_derivation(
    settlement_bytes: int,
    units: int,
    *,
    ncores: int | None = None,
    total_bytes: int | None = None,
) -> str:
    """Return `sweep_width`'s arithmetic as a clause for the plan line: `memory_budget.describe_fit` over the same terms."""
    fit = memory_budget.describe_fit(settlement_bytes, cap=_width_cap(units, ncores), total_bytes=total_bytes)
    return f"units at a settlement unit's price: {fit}"


def memory_shortfall(settlement_bytes: int, *, total_bytes: int | None = None) -> tuple[bool, str] | None:
    """Return None when one settlement unit's estimate fits this machine's memory less the reserve, the budget `sweep_width` divides. Otherwise the floor at one, not the memory, set the width, and this returns whether to refuse without a stated width and the sentence that says why. The run is refused when that need exceeds the machine's total memory, which no reserve or margin in the estimate can make fit, and only warned about when it exceeds the budget alone, since the estimate runs above the measured peak (DEEP_SWEEP_MEMO_WINDOWS's comment) and the unit may still fit. `total_bytes` is a keyword so a test can ask about an invented machine."""
    total = memory_budget.total_memory_bytes() if total_bytes is None else total_bytes
    reserve = memory_budget.os_reserve_bytes(total_bytes=total)
    if settlement_bytes <= total - reserve:
        return None
    gb = peak_rss.format_gb
    estimate = f"one settlement unit is estimated at {gb(settlement_bytes)} GB"
    if settlement_bytes > total:
        return True, (
            f"{estimate}, more than this machine's {gb(total)} GB in all, so the run would swap for its whole length"
        )
    return False, (
        f"{estimate}, more than this machine's {gb(total)} GB less its reserve of {gb(reserve)} GB, so the width is floored at one and the run may swap"
    )


def stated_jobs() -> int | None:
    """Return the width `AMS_DEEP_SWEEP_JOBS` states, floored at one, or None when it is unset. A value that is not a bare count raises, as `deep_replay.replay_threads` does for its own variable."""
    stated = os.environ.get(JOBS_ENV)
    if stated is None:
        return None
    try:
        return max(1, int(stated))
    except ValueError:
        raise RuntimeError(
            f"{JOBS_ENV}={stated!r} is not a width: it takes a bare decimal count of units to sweep at once"
        ) from None


def sweep_memo_windows() -> int:
    """Return the most windows each `ams-sweep` unit's walk holds before it releases them, a settlement unit's or a targeted unit's: `AMS_DEEP_SWEEP_MEMO_WINDOWS` when it is set, else DEEP_SWEEP_MEMO_WINDOWS. A set value must be a bare decimal count of at least one; anything else raises, as `deep_replay.replay_memo_windows` does for its own variable. The ceiling is in windows, not bytes, so a walk releases at the same point on every machine."""
    stated = os.environ.get(MEMO_WINDOWS_ENV)
    if stated is None:
        return DEEP_SWEEP_MEMO_WINDOWS
    if re.fullmatch(r"[0-9]+", stated) is None or int(stated) < 1:
        raise RuntimeError(
            f"{MEMO_WINDOWS_ENV}={stated!r} is not a window ceiling: it takes a bare decimal count of windows, at least one"
        )
    return int(stated)


def report_seconds() -> float:
    """Return the interval between progress reports: what `AMS_DEEP_SWEEP_REPORT_SECONDS` states, or REPORT_SECONDS_DEFAULT when it is unset. A value that is not a positive, finite decimal number of seconds raises, as `stated_jobs` does for its own variable."""
    stated = os.environ.get(REPORT_ENV)
    if stated is None:
        return REPORT_SECONDS_DEFAULT
    try:
        seconds = float(stated)
    except ValueError:
        seconds = math.nan
    if not (math.isfinite(seconds) and seconds > 0):
        raise RuntimeError(
            f"{REPORT_ENV}={stated!r} is not an interval: it takes a positive decimal number of seconds between progress reports"
        )
    return seconds


def tables_stamped() -> bool:
    """Return whether the serialized enumeration under engine/out/build was produced from the sources on disk, by the same `tables_inputs()` stamp `run_build_gates.run_font_conformance` checks. It checks the artifacts themselves, not a record of a past run, so tables from a `--gates-only` pass or from another machine qualify the same way as a local build."""
    return run_build.serialized_tables(run_build.OUT_DIR, run_build.tables_inputs()) is not None


def record_key() -> str:
    """Return this build's record key, or exit when the sweep would be meaningless. Without a behavior-class sidecar there is no key to record a green under. With a stale tables stamp, the Senior-Regular.otf on disk is not the font the runes on disk describe."""
    fingerprint = deep_sweep_skip_fingerprint(ROOT)
    if fingerprint is None:
        raise SystemExit(
            "no behavior-class sidecar under engine/out/build — run `make artifact-cycle` first so a build can leave one to key this sweep on"
        )
    if not tables_stamped():
        raise SystemExit(STALE_TABLES)
    return fingerprint


def build_kern_classes() -> Path:
    """Return the path of the kern assignment the build compiled engine/out/build/Senior-Regular.otf from (`kern-classes.json`), which every swept break is checked against, or stop with an error when the build left none that opens. The facts binary reads it and refuses one out of shape."""
    path = run_build.OUT_DIR / kern.KERN_CLASSES_JSON
    try:
        with path.open("rb"):
            pass
    except OSError as error:
        raise SystemExit(
            f"{path} is missing or does not read ({error}) — a finished build writes it beside the font; run `make artifact-cycle` first"
        ) from None
    return path


def _request(
    inputs: SweepInputs, summary: Path, jobs: int, texts: dict, memo_windows: int, report_every: float
) -> dict:
    """The driver's request for a run of the deep sweep over `inputs`, its summary written at `summary`."""
    return sweep_run_exec.request_document(
        inputs.spec,
        inputs.facts,
        inputs.font,
        summary,
        driver="deep",
        jobs=jobs,
        texts=texts,
        memo_windows=memo_windows,
        report_seconds=report_every,
    )


def plan_sweep(inputs: SweepInputs, max_length: int, memo_windows: int) -> SweepPlan:
    """Run the plan-time check (`sweep_triggers`), give each settlement configuration that may skip texts its trigger letters (`conform.trigger_letters`) and each combination the run covers its trigger groups (`conform.combined_triggers`), and ask the driver how many units it cuts to `max_length` with them (`sweep_run_exec.plan`), each settlement unit's walk releasing its memos at `memo_windows`. Raises `sweep_binary.SweepRunError` for a plan that counts other configurations or other texts for one than `sweep_run_exec.expected_texts` counts."""
    trigger_runes, unconfined = sweep_triggers(inputs.spec)
    configs = conform.swept_configs(inputs.spec)
    letters = {
        config: (conform.trigger_letters(inputs.spec, runes),) for config, runes in trigger_runes.items()
    } | conform.combined_triggers(inputs.spec)
    requested = sweep_run_exec.exhaustive_texts(max_length, letters)
    planned = sweep_run_exec.plan(
        _request(inputs, run_build.OUT_DIR / SUMMARY_NAME, 1, requested, memo_windows, REPORT_SECONDS_DEFAULT)
    )
    texts = sweep_run_exec.expected_texts(inputs.spec, max_length, letters)
    counted = sweep_run_exec.plan_texts(planned, configs)
    if counted != texts:
        raise sweep_binary.SweepRunError(
            f"sweep-run planned the texts {counted}, not the {texts} of every length each configuration sweeps"
        )
    return SweepPlan(
        spec=inputs.spec,
        units=len(planned["units"]),
        memo_windows=memo_windows,
        trigger_runes=trigger_runes,
        unconfined=unconfined,
        letters=letters,
        texts=texts,
        configs=configs,
        combined={
            config: conform.combined_groups(inputs.spec, config)
            for config in conform.combined_configs(inputs.spec)
            if config in configs
        },
    )


def run_sweep(
    inputs: SweepInputs,
    plan: SweepPlan,
    max_length: int,
    jobs: int,
    report_every: float = REPORT_SECONDS_DEFAULT,
) -> sweep_run_exec.Answer:
    """Sweep every unit of `plan` at `max_length`, `jobs` at a time, in the driver (`sweep_run_exec.run`), which writes the summary at SUMMARY_NAME and prints a progress report every `report_every` seconds, and return its answer, held to the texts and the units the plan counted (`sweep_run_exec.Answer.held_to`). A unit that failed, a count that did not add up or an answer to another run raises `sweep_binary.SweepRunError`, and a stop signal that reached the driver `artifact_cycle.CycleStopped`."""
    request = _request(
        inputs,
        run_build.OUT_DIR / SUMMARY_NAME,
        jobs,
        sweep_run_exec.exhaustive_texts(max_length, plan.letters),
        plan.memo_windows,
        report_every,
    )
    return sweep_run_exec.Answer.of(sweep_run_exec.run(request)).held_to(plan.texts, plan.units)


def refresh_deep_replay(max_length: int, runes: dict[str, str], structure: str, imports: str | None) -> int:
    """Record the deep replay as green at `max_length`, over the table the font's rules come from, for every rune at the digest in `runes`, under the structure stamp `structure` (`artifact_cycle.deep_replay_structure_stamp`) and the tables' imported windows `imports` (`artifact_cycle.tables_imports_digest`), which `main` reads between `record_key`'s check of the tables' stamp and its own second one, since a green sweep at that depth settled every text that names any of them and shaped it with the font, in `default` alone where a configuration that passed the plan-time check settles it as `default` does. The record is of the settlement configurations' own tables where the font is folded from them, and of the table `every-set` alone where a build ships that one (`artifact_cycle.deep_replay_green_path`): the sweep then holds nothing to the configurations' own tables, which the font does not have, so `make replay-deep` still owes them a walk. Return the maximum length the record holds, which `artifact_cycle.record_deep_replay_green` decides."""
    return record_deep_replay_green(runes, max_length, structure, path=swept_replay_green(), imports=imports)


def swept_replay_green() -> Path:
    """The deep replay's record a green sweep refreshes: the one of the table the font's rules come from."""
    return deep_replay_green_path(shipped=every_set.asked(conform.SETTLEMENT_CONFIGS))


def targeted_rule(rule: Rule) -> bool:
    """Return whether a table rule is in the `settle:bk1-la4` behavior class (`behavior_classes` in `engine/build-blood/emit_gsub.blood`): it reads one glyph before its input and four after it, so it can match only a run of at least six glyphs."""
    return rule.backtrack is not None and rule.look4 is not None


def targeted_tables() -> tuple[str, ...]:
    """The tables whose `settle:bk1-la4` rules the targeted mode takes: the one the font's rules come from, `every-set`, where a build ships it (`every_set.asked`), and otherwise each settlement configuration's."""
    return (every_set.TABLE,) if every_set.asked(conform.SETTLEMENT_CONFIGS) else conform.SETTLEMENT_CONFIGS


def targeted_configs(spec: ResolvedSpec) -> tuple[str, ...]:
    """The configurations the targeted mode shapes texts under: the settlement configurations, and every other combination of the stylistic sets (`conform.combined_configs`) where the rules are `every-set`'s, in the order the driver's request lists them."""
    combined = conform.combined_configs(spec) if every_set.asked(conform.SETTLEMENT_CONFIGS) else ()
    return (*conform.SETTLEMENT_CONFIGS, *combined)


@dataclass(frozen=True)
class TargetedPlan:
    """What the targeted mode settles before it starts any unit, from the driver's plan over the tables' heads (`sweep_run_exec.plan`): the spec, how many units the driver cuts, the `settle:bk1-la4` rules of each configuration's table (all of `every-set`'s for each, where the rules are that table's), those whose certificate is a guard certificate shaped under the configuration it names, and texts, and the window ceiling each unit's walk releases its memos at (`sweep_memo_windows`). The answer must count the same (`counts`)."""

    spec: ResolvedSpec
    units: int
    rules: Mapping[str, int]
    guards: Mapping[str, int]
    texts: Mapping[str, int]
    memo_windows: int

    def counts(self) -> dict[str, dict[str, int]]:
        """Each configuration's rules, guards and texts, as the answer's `targeted` counts them."""
        return {
            config: {"rules": self.rules[config], "guards": self.guards[config], "texts": self.texts[config]}
            for config in self.rules
        }


def _targeted_texts() -> dict:
    return sweep_run_exec.targeted_texts(run_build.OUT_DIR, TARGETED_UNIT_TEXTS)


_Driven = TypeVar("_Driven")


def _driven(call: Callable[[], _Driven], what: str = "the sweep") -> _Driven:
    """Make `call`, a plan or a run of the driver, stopping with `what` and the driver's message when the binary did not build or start, a unit failed, a count did not add up, the driver refused the request, or the plan or answer is not what was asked for (`sweep_binary.SweepRunError`), so a failed plan or run records nothing, as a red one records no green."""
    try:
        return call()
    except sweep_binary.SweepRunError as failed:
        raise SystemExit(f"deep sweep: {what} failed: {failed}") from None


def plan_targeted(inputs: SweepInputs, memo_windows: int, rules: Mapping[str, int]) -> TargetedPlan:
    """Ask the driver for the targeted mode's plan over the stamped tables' heads in engine/out/build, each unit walked under the window ceiling `memo_windows`. Raises `sweep_binary.SweepRunError` for a plan that counts other configurations than `targeted_configs`, in order, other texts for a configuration than its targeted counts give, or other rules than `rules`, the count of each of `targeted_tables`' heads, which the run is keyed on (`targeted_key`)."""
    configs = targeted_configs(inputs.spec)
    read = {config: rules[every_set.TABLE if every_set.TABLE in rules else config] for config in configs}
    planned = sweep_run_exec.plan(
        _request(
            inputs,
            run_build.OUT_DIR / TARGETED_SUMMARY_NAME,
            1,
            _targeted_texts(),
            memo_windows,
            REPORT_SECONDS_DEFAULT,
        )
    )
    texts = sweep_run_exec.plan_texts(planned, configs)
    counts = planned["targeted"] or {}
    if list(counts) != list(configs):
        raise sweep_binary.SweepRunError(
            f"sweep-run planned other than it was asked to: targeted counts for {list(counts)}"
        )
    plan = TargetedPlan(
        spec=inputs.spec,
        units=len(planned["units"]),
        rules={config: counts[config]["rules"] for config in configs},
        guards={config: counts[config]["guards"] for config in configs},
        texts={config: counts[config]["texts"] for config in configs},
        memo_windows=memo_windows,
    )
    wrong = [
        *(
            []
            if plan.texts == texts
            else [f"the targeted texts {plan.texts} against the configurations' {texts}"]
        ),
        *([] if plan.rules == read else [f"the rules {plan.rules}, not the {read} in the heads"]),
    ]
    if wrong:
        raise sweep_binary.SweepRunError(f"sweep-run planned other than it was asked to: {'; '.join(wrong)}")
    return plan


def run_targeted(
    inputs: SweepInputs, plan: TargetedPlan, jobs: int, report_every: float = REPORT_SECONDS_DEFAULT
) -> sweep_run_exec.Answer:
    """Shape every targeted unit, `jobs` at a time, in the driver, which writes the summary at TARGETED_SUMMARY_NAME, counting every configuration's texts there, and return its answer, held to the plan's configurations, texts, units, rules and guards (`sweep_run_exec.Answer.held_to`). Each configuration's units must shape every text planned for it before anything is written. A unit that failed, a count that did not add up or an answer to another run raises `sweep_binary.SweepRunError`, and a stop signal that reached the driver `artifact_cycle.CycleStopped`."""
    request = _request(
        inputs,
        run_build.OUT_DIR / TARGETED_SUMMARY_NAME,
        jobs,
        _targeted_texts(),
        plan.memo_windows,
        report_every,
    )
    return sweep_run_exec.Answer.of(sweep_run_exec.run(request)).held_to(
        plan.texts, plan.units, plan.counts()
    )


def targeted_rules_digest(decision: DecisionTable) -> str:
    """Return a hash of a table's settle:bk1-la4 rules in rule order: each one's input, backtrack and lookahead classes, outcome, and certificate. Provenance and the joint flag are left out, and so is the alphabet each context is also shaped after, so a new letter that changes none of these rules leaves the mode current."""
    rows = [
        [
            rule.input_glyph,
            *(list(slot or ()) for slot in (rule.backtrack, rule.look1, rule.look2, rule.look3, rule.look4)),
            rule.outcome,
            list(decision.certificates[index]) if index < len(decision.certificates) else None,
        ]
        for index, rule in enumerate(decision.rules)
        if targeted_rule(rule)
    ]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def targeted_key(root: Path = ROOT) -> tuple[list[str], dict[str, int]] | None:
    """Return the targeted mode's record key lines and, from the same reads, how many `settle:bk1-la4` rules the head of each of `targeted_tables` holds, which the driver's plan must count (`plan_targeted`). The lines are the deep sweep's (`deep_sweep_skip_lines`) and one `settle:bk1-la4[<table>]` line per table with `targeted_rules_digest` over the table head its build left, read from its head file through its windows head (`table.read_windows_head`). A rune edit that changes a settle:bk1-la4 rule or its certificate therefore makes the mode due, as does a change in the deep sweep's lines, and a rune edit that changes none leaves it current. None when there is no behavior-class sidecar or a head or head file is missing, unreadable or not what its head records."""
    lines = deep_sweep_skip_lines(root)
    if lines is None:
        return None
    out_dir = root / "engine" / "out" / "build"
    rules: dict[str, int] = {}
    for name in targeted_tables():
        try:
            _stamp, decision = table.read_windows_head(out_dir, name)
        except OSError, ValueError:
            return None
        lines.append(f"{TARGETED_CLASS}[{name}]\t{targeted_rules_digest(decision)}")
        rules[name] = sum(1 for rule in decision.rules if targeted_rule(rule))
    return lines, rules


def targeted_lines(root: Path = ROOT) -> list[str] | None:
    """Return the targeted mode's record key lines (`targeted_key`), or None when it has none."""
    keyed = targeted_key(root)
    return None if keyed is None else keyed[0]


def targeted_status(root: Path = ROOT) -> tuple[str, str]:
    """Return whether the targeted mode is current for what the build emits, as (status, note): `current` when its green record matches the key (`targeted_lines`), `due` naming what moved since, `never-run` without a record, and `unknown` when the build has left no key to compare. The artifact cycle does not run or report it."""
    lines = targeted_lines(root)
    if lines is None:
        return "unknown", "no behavior-class sidecar or table heads yet; they land with the next build"
    record = read_green_record(cycle_paths.TARGETED_SWEEP_GREEN)
    if record is None:
        return "never-run", f"no targeted sweep has been recorded; run {TARGETED_COMMAND}"
    if record["fingerprint"] != _digest_lines(lines):
        moved = moved_inputs_note(record, dict(line.split("\t", 1) for line in lines))
        return "due", f"{f'{moved}; ' if moved else ''}run {TARGETED_COMMAND}"
    return "current", f"every {TARGETED_CLASS} rule's certificate and contexts shaped"


def run_targeted_mode(args: argparse.Namespace, argv: list[str] | None) -> int:
    """`main` for `--targeted`: plan, shape, report, record a check line, and record the targeted green record on a green run whose key did not move while it ran, or clear a contradicted one on a red run. It refreshes no other record."""
    record_key()
    keyed = targeted_key(ROOT)
    if keyed is None:
        raise SystemExit(
            "no settlement table heads under engine/out/build — run `make artifact-cycle` first so a build can leave them"
        )
    lines, rules = keyed
    key = _digest_lines(lines)
    stated = args.jobs if args.jobs is not None else stated_jobs()
    report_every = report_seconds()
    memo_windows = sweep_memo_windows()
    with sweep_inputs("ams-deep-sweep-") as inputs:
        plan = _driven(lambda: plan_targeted(inputs, memo_windows, rules), "the plan")
        settlement_bytes = settlement_unit_bytes(plan.memo_windows)
        derived = sweep_width(settlement_bytes, plan.units)
        jobs = max(1, min(stated, plan.units)) if stated is not None else derived
        source = (
            f"stated by {'--jobs' if args.jobs is not None else JOBS_ENV}, where this machine's memory fits {derived}"
            if stated is not None
            else "from this machine's memory"
        )
        counts = "; ".join(
            f"{config} {console.fmt_count(plan.rules[config])} rules, {console.fmt_count(plan.texts[config])} texts"
            for config in plan.rules
        )
        scope = (
            f"over every combination of the stylistic sets, each combination the texts that hold a letter of each of its sets, by the rules of the one table {every_set.TABLE}"
            if every_set.TABLE in rules
            else "over every settlement configuration"
        )
        print(
            f"deep sweep: targeted at the {TARGETED_CLASS} rules, every rule's certificate and every text whose six positions take a family from its backtrack class, its input and its four lookahead classes, alone and after each of the {len(conform.spec_alphabet(plan.spec))} symbols, {scope} ({counts}) at {jobs} jobs {source}, one ams-sweep process per unit, {plan.units} units of at least {console.fmt_count(TARGETED_UNIT_TEXTS)} texts but each configuration's last; "
            f"a unit's walk releases its memos before they pass {plan.memo_windows} windows, so it is priced at {peak_rss.format_gb(settlement_bytes)} GB, {DEEP_SWEEP_WINDOW_BYTES} bytes a window beside {peak_rss.format_gb(DEEP_SWEEP_UNIT_BYTES)} GB; "
            f"{sweep_width_derivation(settlement_bytes, plan.units)}; a progress report every {console.fmt_duration(report_every)}",
            flush=True,
        )
        shortfall = memory_shortfall(settlement_bytes)
        if shortfall is not None:
            refuse, sentence = shortfall
            if refuse and stated is None:
                raise SystemExit(
                    f"deep sweep: {sentence}; pass --jobs 1 or set {JOBS_ENV}=1 to run it anyway"
                )
            console.warn(f"deep sweep: {sentence}")
        started = time.perf_counter()
        answer = _driven(lambda: run_targeted(inputs, plan, jobs, report_every=report_every))
    elapsed = time.perf_counter() - started
    summary, peaks = answer.deep_summary(), answer.peaks
    print(json.dumps(summary, indent=2))
    shaped = summary.get("sequences_by_config", {})
    for config in plan.rules:
        guarded = plan.guards[config]
        under = f" ({guarded} of them under the configuration their guard names)" if guarded else ""
        peak = (
            f", highest unit peak footprint {peak_rss.format_gb(peaks[config])} GB against an estimate of {peak_rss.format_gb(settlement_bytes)} GB"
            if config in peaks
            else ""
        )
        count = f"{console.fmt_count(plan.rules[config])} {TARGETED_CLASS} rules"
        certificates = (
            f"the certificates of {every_set.TABLE}'s {count} that its sets pick"
            if every_set.TABLE in rules
            else f"the certificates of its {count}"
        )
        print(
            f"deep sweep[{config}]: targeted, {console.fmt_count(shaped.get(config, 0))} texts, {certificates} among them{under}{peak}",
            flush=True,
        )
    print(f"[t] {TARGETED_CHECK} {elapsed:.1f}s", flush=True)
    green = answer.passed and not summary["divergences"]
    record_check(
        CheckResult(
            check=TARGETED_CHECK,
            outcome="green" if green else "red",
            status="green" if green else f"FAILED ({summary['divergences']} divergences)",
            failures=(
                []
                if green
                else [f"{summary['divergences']} font-vs-settle divergence(s) in the targeted sweep"]
            ),
            failed_ids=[],
        ),
        argv=list(argv) if argv is not None else sys.argv[1:],
        elapsed_s=elapsed,
        peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
        worker_peak_footprint_bytes=peaks,
        worker_estimate_bytes={config: settlement_bytes for config in plan.rules},
    )
    if not green:
        clear_contradicted_green(cycle_paths.TARGETED_SWEEP_GREEN, key)
        print(
            f"deep sweep: {summary['divergences']} font-vs-settle divergence(s) in the targeted sweep; see {TARGETED_SUMMARY_NAME}",
            file=sys.stderr,
        )
        return 1
    after = targeted_lines(ROOT)
    if after is None or _digest_lines(after) != key:
        print(
            "deep sweep: targeted green, but its inputs changed while it ran — green not recorded", flush=True
        )
        return 0
    record_green(cycle_paths.TARGETED_SWEEP_GREEN, key, files=dict(line.split("\t", 1) for line in lines))
    print(f"deep sweep: targeted green — recorded in {cycle_paths.TARGETED_SWEEP_GREEN.name}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the deep form of the font-vs-settle conformance sweep and record its green."
    )
    parser.add_argument(
        "--max-length",
        type=int,
        default=None,
        help=f"maximum sweep length (default {DEEP_SWEEP_MAX_LENGTH_DEFAULT}); anything below the per-edit sweep's own {CONFORM_MAX_LENGTH_DEFAULT} is refused, since the per-edit sweep already covers that on every edit",
    )
    parser.add_argument(
        "--targeted",
        action="store_true",
        help=f"shape only the texts derived from the {TARGETED_CLASS} rules, which no text up to maximum length 5 can fire: each rule's certificate and every text whose six positions take a family from its six classes, alone and after each symbol; it has its own green record, keyed on those rules, and takes no --max-length",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=None,
        help=f"for debugging only: how many units sweep at once, overriding {JOBS_ENV} and the width this machine's memory fits; narrowed to the unit count and never narrowed by memory; it also starts a run whose one settlement unit exceeds the machine's memory, which is otherwise refused",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print whether the deep sweep, or with --targeted the targeted mode, is current or due and exit, sweeping nothing (exit 0 when current)",
    )
    args = parser.parse_args(argv)
    with stop_signals():
        try:
            return run_mode(args, argv)
        except CycleStopped as stopped:
            print(
                f"deep sweep: stopped by signal {stopped.signum}, every unit's process killed — nothing recorded",
                file=sys.stderr,
                flush=True,
            )
            return 128 + stopped.signum


def run_mode(args: argparse.Namespace, argv: list[str] | None) -> int:
    """`main` once the arguments are read: the status query, the targeted mode (`run_targeted_mode`), or the exhaustive sweep, which plans, sweeps, reports, records a check line and records or clears the green records the module docstring describes."""
    if args.targeted:
        if args.max_length is not None:
            raise SystemExit(
                f"--targeted shapes the texts the {TARGETED_CLASS} rules give, not every text up to a maximum length; drop --max-length"
            )
        if args.status:
            status, note = targeted_status(ROOT)
            print(f"deep sweep, targeted: {status} — {note}")
            return 0 if status == "current" else 1
        return run_targeted_mode(args, argv)
    if args.max_length is None:
        args.max_length = DEEP_SWEEP_MAX_LENGTH_DEFAULT

    if args.status:
        status, note = deep_sweep_status(ROOT, args.max_length)
        print(f"deep sweep: {status} — {note}")
        return 0 if status == "current" else 1

    if args.max_length < CONFORM_MAX_LENGTH_DEFAULT:
        raise SystemExit(
            f"--max-length {args.max_length} is shorter than the per-edit sweep's {CONFORM_MAX_LENGTH_DEFAULT}, which already covers that depth on every edit"
        )
    runes = fingerprint.rune_digests(ROOT)
    deep_key = record_key()
    replay_structure = deep_replay_structure_stamp(ROOT)
    replay_imports = tables_imports_digest(ROOT)
    if not tables_stamped():
        raise SystemExit(STALE_TABLES)
    conform_key = conform_skip_fingerprint(ROOT, CONFORM_MAX_LENGTH_DEFAULT)
    stated = args.jobs if args.jobs is not None else stated_jobs()
    report_every = report_seconds()
    memo_windows = sweep_memo_windows()
    with sweep_inputs("ams-deep-sweep-") as inputs:
        plan = _driven(lambda: plan_sweep(inputs, args.max_length, memo_windows), "the plan")
        settlement_bytes = settlement_unit_bytes(plan.memo_windows)
        derived = sweep_width(settlement_bytes, plan.units)
        jobs = min(max(1, stated), plan.units) if stated is not None else derived
        source = (
            f"stated by {'--jobs' if args.jobs is not None else JOBS_ENV}, where this machine's memory fits {derived}"
            if stated is not None
            else "from this machine's memory"
        )
        print(
            f"deep sweep: maximum length {args.max_length} over every {'acceptance' if plan.configs == conform.ACCEPTANCE_CONFIGS else 'acceptance and combined'} configuration at {jobs} jobs {source}, one ams-sweep process per unit, {plan.units} units: the ss10 overlay and each cosmetic configuration whole at its own maximum length, and each settlement configuration once per symbol its texts end in; "
            f"a settlement unit's walk releases its memos before they pass {plan.memo_windows} windows, so it is priced at {peak_rss.format_gb(settlement_bytes)} GB, {DEEP_SWEEP_WINDOW_BYTES} bytes a window beside {peak_rss.format_gb(DEEP_SWEEP_UNIT_BYTES)} GB, and the overlay and a cosmetic configuration at {peak_rss.format_gb(DEEP_SWEEP_WHOLE_UNIT_BYTES)} GB, which run first in slots priced for settlement units; "
            f"{sweep_width_derivation(settlement_bytes, plan.units)}; {triggers_clause(plan)}; a progress report every {console.fmt_duration(report_every)}",
            flush=True,
        )
        shortfall = memory_shortfall(settlement_bytes)
        if shortfall is not None:
            refuse, sentence = shortfall
            if refuse and stated is None:
                raise SystemExit(
                    f"deep sweep: {sentence}; pass --jobs 1 or set {JOBS_ENV}=1 to run it anyway"
                )
            console.warn(f"deep sweep: {sentence}")
        started = time.perf_counter()
        answer = _driven(lambda: run_sweep(inputs, plan, args.max_length, jobs, report_every=report_every))
    elapsed = time.perf_counter() - started
    summary, peaks = answer.deep_summary(), answer.peaks
    print(json.dumps(summary, indent=2))
    estimates = {
        config: (
            settlement_bytes
            if config in conform.SETTLEMENT_CONFIGS or config in plan.combined
            else DEEP_SWEEP_WHOLE_UNIT_BYTES
        )
        for config in plan.configs
    }
    shaped = summary.get("sequences_by_config", {})
    for config in plan.configs:
        if config in peaks:
            texts = f"{console.fmt_count(shaped[config])} texts, " if config in shaped else ""
            only = (
                f"the ones that name {_series(sorted(plan.trigger_runes[config]))}, "
                if config in plan.trigger_runes
                else f"{named_groups(plan.combined[config])}, " if plan.combined.get(config) else ""
            )
            print(
                f"deep sweep[{config}]: {texts}{only}highest unit peak footprint {peak_rss.format_gb(peaks[config])} GB against an estimate of {peak_rss.format_gb(estimates[config])} GB",
                flush=True,
            )
    print(f"[t] {CHECK} {elapsed:.1f}s", flush=True)
    green = answer.passed and not summary["divergences"]
    failures = (
        []
        if green
        else [f"{summary['divergences']} font-vs-settle divergence(s) at maximum length {args.max_length}"]
    )
    record_check(
        CheckResult(
            check=CHECK,
            outcome="green" if green else "red",
            status="green" if green else f"FAILED ({summary['divergences']} divergences)",
            failures=failures,
            failed_ids=[],
        ),
        argv=list(argv) if argv is not None else sys.argv[1:],
        elapsed_s=elapsed,
        peak_rss_bytes=peak_rss.peak_rss_children_bytes(),
        worker_peak_footprint_bytes=peaks,
        worker_estimate_bytes=estimates,
    )

    if not green:
        clear_contradicted_green(cycle_paths.DEEP_SWEEP_GREEN, deep_key)
        print(
            f"deep sweep: {summary['divergences']} font-vs-settle divergence(s) at maximum length {args.max_length}; see {SUMMARY_NAME}",
            file=sys.stderr,
        )
        return 1

    if deep_sweep_skip_fingerprint(ROOT) != deep_key:
        print("deep sweep: green, but its inputs changed while it ran — green not recorded", flush=True)
        return 0
    recorded = record_deep_sweep_green(deep_key, args.max_length, files=deep_sweep_skip_files(ROOT))
    note = (
        f"{cycle_paths.DEEP_SWEEP_GREEN.name} keeps maximum length {recorded} from an earlier green over the same shapes"
        if recorded != args.max_length
        else f"recorded in {cycle_paths.DEEP_SWEEP_GREEN.name}"
    )
    print(f"deep sweep: green at maximum length {args.max_length} — {note}", flush=True)
    unchecked = (
        f"{_series(list(plan.unconfined))} failed the plan-time check, and a refresh stands for the texts a configuration skips only when the check passed in every configuration"
        if plan.unconfined
        else None
    )
    if args.max_length >= DEEP_REPLAY_MAX_LENGTH_DEFAULT:
        if unchecked is not None:
            print(f"deep replay: not recorded — {unchecked}", flush=True)
        elif fingerprint.rune_digests(ROOT) != runes:
            print(
                "deep replay: not recorded — the runes changed while the sweep ran, so the swept font does not describe the runes on disk",
                flush=True,
            )
        else:
            # The replay's own walk takes the combinations to its whole length, and the sweep takes them no further than theirs.
            settled = min(args.max_length, conform.COMBINED_MAX_LENGTH) if plan.combined else args.max_length
            replay_recorded = refresh_deep_replay(settled, runes, replay_structure, replay_imports)
            kept = (
                f", and {swept_replay_green().name} keeps maximum length {replay_recorded} from an earlier walk over the same runes"
                if replay_recorded != settled
                else ""
            )
            shipped = every_set.asked(conform.SETTLEMENT_CONFIGS)
            green_for = f"green for the table {every_set.TABLE}" if shipped else "green too"
            owes = (
                "has nothing to walk over that table unless they moved since, and still walks the configurations' own tables, which the font does not hold, when their record is due"
                if shipped
                else "has nothing to walk unless they moved since"
            )
            print(
                f"deep replay: {green_for} — every text up to length {settled} was settled here, in `default` alone where a configuration settles it as `default` does{kept}; the record names the sources read before the sweep, so `make replay-deep` {owes}",
                flush=True,
            )
    if unchecked is not None:
        print(f"gate:conform: not refreshed — {unchecked}", flush=True)
    elif (
        args.max_length >= CONFORM_MAX_LENGTH_DEFAULT
        and conform_key is not None
        and conform_skip_fingerprint(ROOT, CONFORM_MAX_LENGTH_DEFAULT) == conform_key
    ):
        record_green(
            cycle_paths.CONFORM_GREEN, conform_key, files=conform_skip_files(ROOT, CONFORM_MAX_LENGTH_DEFAULT)
        )
        print(
            f"gate:conform: green too — every per-edit sweep text up to length {CONFORM_MAX_LENGTH_DEFAULT} was swept here, in `default` alone where a configuration shapes and settles it as `default` does, so the next cycle skips it",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
