# What next

## Before the next release

**A second checkout needs two steps after it pulls.** Move its untracked `rebuild/out` to `engine/out`, so the build and the cycle find their records, and move a verdict store stamped for a review corpus that no longer exists (`verdicts-autosave.json` at the repo root) under `var/keep/`. Its next pass installs the accepted snapshot `engine/review-snapshot.json` names by itself.

## Open forks

**Forced stances that join.** Settlement reads only the raw cmap glyphs, so the glyph a variation sequence selects (`glyph_data/script.yaml`'s `variation_sequences`) joins neither neighbor in Senior, where the old font's `calt` went on to join the stance it selected. Whether settlement gains forced-stance letters is the author's call. No page needs it: The Manual's transcription types a selector only where the letter stands unjoined, and Senior settles the half and alternate stances its joined words need without one.

**The review diff's long-context gap.** The table diff finds a settlement change by shaping the changed rules' certificates and every text that holds the letter, of at most three letters in a cycle pass's corpus and of at most four in the accept's sweep (`doc/review-design.md` §2.3), so a change that only a text longer than four letters shows can be missed and accepted unseen. Diffing the window rows themselves would close the gap.

**How should a gate see a rule that matches across a ZWNJ?** HarfBuzz skips a ZWNJ that a context class does not name, and the ZWNJ lock leaves a rune without an entry (·She and some ligatures) raw after a ZWNJ, so for those windows the emitted rule order is the only protection. The shipped-order walk matches `uni200C` literally and cannot see the skip, so such a fault surfaces only in the conformance sweep or the deep sweep, and not at all when it needs a text longer than the deep sweep's maximum length. The candidates are an emit-time scan that first-matches every real window containing a ZWNJ under the skip, with each raw-after-ZWNJ glyph placed after it, and moving the crate's third-slot boundary row ahead of its block's fourth-slot rows (`rulefold.rs`), as the other slots already do.

**Should a pin edit rerun the build's pin gate?** The build's key holds none of the pin pages (`corpus.PIN_PAGES`), so an edit to a pin leaves the build skipped and `engine/out/build/manual_pins_summary.json` as the last build wrote it. `make test`, whose key holds the pages, checks the edited pin through the same checker, and `run_build --gates-only` rewrites the summary. The candidates are leaving the pins to `make test` and adding the pages to the inputs that plan a gates-only rerun.

**How the cycle splits the cores between its lanes.** While the build lane runs, gate:make-test's pool takes the gate lane's share of the cores (`memory_budget.split_cores`, `artifact_cycle.make_test_pool_width`), and under the overlap policy the conformance sweep and the engine suite subtract that pool. gate:make-test starts once run_build's gate passes, and from then on the build lane holds only the corpus build's one process and the land, so most of its share sits idle while the gate lane's pools wait on theirs. The candidates are keeping the split and giving gate:make-test every core less the corpus build's process. Only the 18-core machine has timed the split; `make cycle-timings ARGS='--critical-path'` shows which lane ends each pass on each machine.

**The land's end-to-end checks.** A pass keeps the review server running: it builds beside the served corpus and lands the corpus and the store together (`doc/review-cycle.md` § The server and the pass). No automated test drives a browser across a land, so these checks are made by hand on real passes: two open tabs verdicting during the build and the land, a tab closed and reopened mid-pass, a Ctrl-C during the land, and a `kill -9` of the land's child inside its locked section, whose store the next save carries onto the served corpus. The store's lock hold time is the land step's `[t] land-locked` line (`make cycle-timings ARGS='--inner'`). Issue #204, a worktree pass beside the main checkout's server, is answered by the same design: a worktree pass's land takes the worktree store's own lock, and `/capabilities` names the main checkout's server as another checkout's, so the pass leaves it alone and builds its corpus in place. A pass in a scratch clone bears that out, and the issue closes once a worktree pass confirms it, since a clone exercises nothing specific to git worktrees.

**What a kern-only pass still redoes.** The pass reuses the compiled GDEF and GSUB (`compile_font`'s layout base), and it still emits the GSUB plan and reads the reused GSUB back against it, which together are about half of what is left of the pass (`make cycle-timings ARGS='--inner'` shows the `emit_gsub_gpos` and `readback` lines under `build:kern-only`). Skipping both needs a key over what the emission reads that is computed without emitting, the plan kept on disk under it for read-back's GPOS checks, and a record that read-back passed on those GSUB bytes for that plan. Whether that second kept artifact is worth the seconds depends on how a kerning session goes with the pass as it is.

**Kerning a letter against a Latin letter or a digit.** The registry's kern glyphs are punctuation marks of `glyph_data/punctuation.yaml` (`doc/kerning-design.md` §9), so a Latin letter or a digit beside a Quikscript letter takes no kern record. The font's one kerning between a rune and such a glyph is `leave-space-for-j` in `glyph_data/opentype-features.yaml`, which reaches every glyph before Latin `j`. Opening the list to the other glyph files means reading their drawings into the tables' stamp, since the kern inventory draws them, and giving a glyph with an advance of its own an ink position the stage can compute.

**How the kern records reach Junior.** Junior's letters never join, so its pairs are the ones ss10 reaches, and the author's ruling is that they kern (`doc/kerning-design.md` §1). Junior is built from each letter's isolated cell (`engine/pipeline/build_family.py`) and carries no kerning of the runes, so which of a rune's records Junior reads, and on top of which default spacing, since Junior lacks the Senior tightening, is open.

**Can a stylistic set lift a refusal?** In `doc/core-idea.md` a stylistic set adds capability: an unlock enables a join that no stance declares by default, as ss05 does for ·Tea's both-baseline pairing, and taste vetoes are a separate layer on top of what is allowed. Whether a set can also lift a veto is undecided. The rune grammar cannot express such a lift: a `when:` condition's `feature:` names a single active `ssNN` (`featureTag` in `engine/schema/rune.schema.json`), so a `refuse` can be limited to configurations where a set is on, but never to those where it is off.

**How do extensions that are not for joins behave?** Core-idea makes a join extension a parametric adjustment that a stance owns, and the `extend` and `contract` records (`doc/engine-design.md` §3.3) always target an entry or exit at a named height. Whether an extension made for some other reason works the same way is undecided.

## The author's

**The `why:` in `glyph_data/runes/qsTea_qsOy.yaml`'s resolve** names the `oy-it-baseline` grouping, an id no review corpus has. Agents never write a rune `why:`.

## The rune-schema hover documentation

The side-quest beside the work above: write and clean up the hover documentation in `engine/schema/rune.schema.json`. These are the JSON Schema `description` strings that VS Code (through the Red Hat YAML extension) shows as tooltips while authoring `glyph_data/runes/*.yaml`. The only audience is the owner, so the text explains the schema-specific machinery without re-teaching font internals the owner already knows. The hover text lives only in `rune.schema.json`.

`engine/schema/BETTERRUNESCHEMA.md` is the tracker and holds everything else: the governing decisions D1–D6 (D6 is the one-hover-per-round drafting loop), the walk status and the command that lists which `$defs` are still bare, what the walk does next, and the open leans to react to. Don't restate any of that here. This section keeps the side-quest visible from the main to-do list without a second copy of its state.

One standing authorization lives only here: per-round commits are pre-authorized for this effort.

## Where the state lives

`make verdict-ready` and the app’s banner report whether the corpus, the gates, the snapshot and the verdict store are ready and count the unaccepted changes, `engine/review-snapshot.json` names the accepted snapshot and `var/keep/review-snapshot/` holds it, `engine/out/cycle_summary.json` is the last cycle’s record, and `doc/note-taking.md` § Counts and drifting state and `doc/review-cycle.md` name the other records.
