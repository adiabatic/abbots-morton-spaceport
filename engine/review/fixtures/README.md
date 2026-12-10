# Review-corpus contract fixture

A small hand-written table-diff corpus that the Python contract tests and the review app's node tests (`engine/review/jstests/render.test.js` and `corpus.test.js`) assert against. The units under `units/` are source files: no run of `engine.review.build` produces them. A real build needs a snapshot of an accepted build, a build and both fonts, the provenance stamps (`generated_at`, `repo_head`, `inputs_fingerprint`) cannot be injected, and these units carry stub summaries, round-number highlight geometry and short provenance that the corpus build (`fragment` in `engine/sweep-rs/src/review_fragment.rs`) does not write. The manifest's `row_count`s and `totals.rows`, which `check_shards` compares only with each other, are set by hand and checked against no rows.

## `ink/before.otf` — the ink comparator's other font

The font the crate's ink tests (`engine/sweep-rs/src/review_ink.rs`) compare the mini bundle's font with: the Senior that `make all` built at commit `d23c0a87`, subset to the code points those tests shape (·Pea, ·Tea, ·Day, ·Roe, ·May, ·Oy, ·Low, ·Fee, ·Eight, the space, ZWNJ and the middle dot) with every layout feature kept. Over those code points it shapes every text of one to four characters as the whole font does, in every acceptance configuration (`conform.ACCEPTANCE_CONFIGS`), kerned and not. The tests' docstrings name the differences between it and the mini bundle's font that their readings rest on, so it is never rebuilt, and a regenerated mini bundle can need those readings restated.

## `verdict-record-samples.json` — the verdict record rule

A fixture unrelated to the corpus: verdict records, each with the answer `engine.review.verdict_store.well_formed` gives it. A change to the rule adds the samples that show it.

## `delta-set-samples.json` — the delta set rule

Also unrelated to the corpus: autosave delta sets, each with whether `engine.review.verdict_store.parse_delta_payload` takes a delta holding it, a rule that is not the record rule above. A change to the rule adds the samples that show it.

## `kern-inventory.json` and `kern-values.json` — the kerning view

`kern-inventory.json` is a slice of a built kern inventory (`engine/pipeline/kern_inventory.py`) to the rune pairs among ·No, ·Tea and ·It, with every glyph, side, facing pair, joined group and text their entries and witnesses name; a facing pair that only a kept text's other gaps name keeps its member and loses its witness. `kern-values.json` is an answer of the review server's `GET /kern` (`engine/review/kern_routes.py`) over it, written by hand: the rune files set flipped ·No before half ·Tea to −1, by that facing pair's own record, and the built font has loop ·No before full ·Tea at −1.
