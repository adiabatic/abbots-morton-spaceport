# Dispatch plan: the settlement lookup dispatched on the glyph after the input

HarfBuzz tries an input glyph's settlement rules in order until one matches, and a base letter has thousands. `pack_gsub` writes the settlement lookup as an outer lookup that reads the glyph after the input and calls a nested lookup holding only the rules that glyph allows, so a shaper rejects far fewer rules on the way to the one that matches.

## What exists

The dispatch is built and on in every build: `compile_font` calls `pack_gsub.pack_font` with `dispatch`, and read-back checks the font through the outer lookup (`readback._check_settle`). A settlement lookup too small to qualify, which only a narrowed alphabet compiles, stays as feaLib wrote it and is compared as one lookup. `doc/engine-design.md` §7 holds its design facts: what a bucket is and why equal first lookahead sets are not enough, how a ZWNJ after the input reads, why only the outer lookup's context ClassDefs are arrays, and the shapers asked, with issue #639 holding the test kit and the Windows runs. §10 there says what read-back checks, and the module docstring of `engine/pipeline/pack_gsub.py` specifies the encoding and has the measurement.

The single-lookup path, `pack_lookup` and `pack_font` without `dispatch`, stays in `pack_gsub`, and `engine/test_pack_gsub.py` exercises it; no build takes it.

## Steps

1. `make conform-deep` on the dispatched font. The dispatch changes no glyph or position, so a divergence the deep sweep finds is a defect in the dispatch.
2. Once the deep sweep is green and the open decisions below are settled, delete this file, moving anything still open into a GitHub issue.

## Open decisions

### Whether the kit's builder is checked in

The kit is built by scratch scripts. As a tool under `engine/tools/` it would let anyone with a Windows machine repeat the DirectWrite leg against a later font.

### Whether the single-lookup path is removed

No build packs the settlement lookup as one lookup, so `pack_lookup`, `pack_font` without `dispatch`, and the tests in `engine/test_pack_gsub.py` that go through them are code the font does not depend on. Keeping them keeps the baseline the dispatch's measurement was taken against. Removing them means moving the tests of grouping and refinement that go through `pack_lookup` onto the dispatch, which shares that code (`pack_gsub._group_rules`).
