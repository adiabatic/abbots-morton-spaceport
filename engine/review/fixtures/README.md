# Review-corpus contract fixture

A small hand-written table-diff corpus that the review app's node tests (`engine/review/jstests/render.test.js` and `corpus.test.js`), `engine/test_review_build.py` and the sweep package's contract check tests (`engine/sweep-blood/review_check_tests.blood`) assert against; the last run the check that every corpus build runs over it, so `make blood-check` is the gate that a hand edit owes. The units under `units/` are source files: no run of `engine.review.build` produces them. A real build needs a snapshot of an accepted build, a build and both fonts, the provenance stamps (`generated_at`, `repo_head`, `inputs_fingerprint`) cannot be injected, and these units carry stub summaries, round-number highlight geometry and short provenance that the corpus build (`UnitWriter.write` in `engine/sweep-blood/review_fragment.blood`) does not write. The manifest's `row_count`s and `totals.rows`, which the contract check compares only with each other, are set by hand and checked against no rows.

## `ink/before.otf` — the ink comparator's other font

The font the sweep package's ink tests (`engine/sweep-blood/review_ink_tests.blood`) compare the mini bundle's font with: the Senior that `make all` built at commit `d23c0a87`, subset to the code points those tests shape (·Pea, ·Tea, ·Day, ·Roe, ·May, ·Oy, ·Low, ·Fee, ·Eight, the space, ZWNJ and the middle dot) with every layout feature kept. Over those code points it shapes every text of one to four characters as the whole font does, in every acceptance configuration (`conform.ACCEPTANCE_CONFIGS`), kerned and not. The tests' docstrings name the differences between it and the mini bundle's font that their readings rest on, so it is never rebuilt, and a regenerated mini bundle can need those readings restated.

## `verdict-record-samples.json` — the verdict record rule

A fixture unrelated to the corpus: verdict records, each with the answer `engine.review.verdict_store.well_formed` gives it. A change to the rule adds the samples that show it.

## `delta-set-samples.json` — the delta set rule

Also unrelated to the corpus: autosave delta sets, each with whether `engine.review.verdict_store.parse_delta_payload` takes a delta holding it, a rule that is not the record rule above. A change to the rule adds the samples that show it.

## `kern-inventory.json` and `kern-values.json` — the kerning view

`kern-inventory.json` is a slice of a built kern inventory (`engine/build-blood/kern_inventory.blood`) to the rune pairs among ·No, ·Tea and ·It, with every glyph, side, facing pair, joined group and text their entries and witnesses name; a facing pair that only a kept text's other gaps name keeps its member and loses its witness. A test of the build package's shape check holds it to the inventory's shape (`engine/build-blood/inventory_shape.blood`). `kern-values.json` is an answer of the review server's `GET /kern` (`engine/review/kern_routes.py`) over it, written by hand: the rune files set flipped ·No before half ·Tea to −1, by that facing pair's own record, and the built font has loop ·No before full ·Tea at −1. Its `decided` part lists the first of those as set by hand, and its `feed` part keeps the second pair at 0 against a suggested −1. Its `accepted` part has the accepted build at −1 for the second pair alone, so both pairs are changes, and its `approved` part approves the first one's.

## `accept-sweep/finds.json` — a whole sweep with finds

The record of the accept's sweep of the engine suite's mini builds, the edit that removes ·Tea's x-height entry extension against the accepted build, both with every certificate taken out of their windows heads, at a corpus-build context of 0, with its scan two threads wide: one change no candidate shows, found in the witness `·Day·Utter·Tea` under each configuration the change holds under, which the record's `configs` lists. What depends on the fonts' and tables' bytes or on the run is left out: when it ran, its times and peaks, and the snapshot's digest and the font's sha256 in its key. `engine/test_review_accept_sweep.py` holds the binary's sweep to it. A change to the mini fixture spec, to the pipeline's tables or to what the sweep finds rewrites it from the binary's record, with those fields taken out, and checks the rewrite by hand: each find is a cell change the window diff makes under a configuration the change holds under, its text the shortest witness that spells a window of it, and no candidate of a context-0 corpus build, the letter alone, shows it.
