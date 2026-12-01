# What next

## The author's

**The `why:` in `glyph_data/runes/qsTea_qsOy.yaml`'s resolve** names the `oy-it-baseline` grouping, an id no review corpus has. Agents never write a rune `why:`.

## The rune-schema hover documentation

The side-quest beside the work above: write and clean up the hover documentation in `engine/schema/rune.schema.json`. These are the JSON Schema `description` strings that VS Code (through the Red Hat YAML extension) shows as tooltips while authoring `glyph_data/runes/*.yaml`. The only audience is the owner, so the text explains the schema-specific machinery without re-teaching font internals the owner already knows. The hover text lives only in `rune.schema.json`.

`engine/schema/BETTERRUNESCHEMA.md` is the tracker and holds everything else: the governing decisions D1–D6 (D6 is the one-hover-per-round drafting loop), the walk status and the command that lists which `$defs` are still bare, what the walk does next, and the open leans to react to. Don't restate any of that here. This section keeps the side-quest visible from the main to-do list without a second copy of its state.

One standing authorization lives only here: per-round commits are pre-authorized for this effort.

## Where the state lives

`make verdict-ready` and the app’s banner report whether the corpus, the gates, the snapshot and the verdict store are ready and count the unaccepted changes, `engine/review-snapshot.json` names the accepted snapshot and `var/keep/review-snapshot/` holds it, `engine/out/cycle_summary.json` is the last cycle’s record, and `doc/note-taking.md` § Counts and drifting state and `doc/review-cycle.md` name the other records.
