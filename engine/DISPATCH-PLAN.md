# Dispatch plan: the settlement lookup dispatched on the glyph after the input

HarfBuzz tries an input glyph's settlement rules in order until one matches, and a base letter has thousands. This plan has `pack_gsub` write the settlement lookup as an outer lookup that reads the glyph after the input and calls a nested lookup holding only the rules that glyph allows. The font shapes every text as it does without the dispatch; what changes is how many rules a shaper rejects on the way to the one that matches.

## What exists

`pack_gsub.dispatch_lookup` writes a qualifying lookup as an outer lookup and its nested lookups, `pack_gsub.per_glyph_buckets` decompiles one, and `engine/test_pack_gsub.py` holds both to the lookup they came from. No build asks for it: `compile_font` calls `pack_gsub.pack_font` without `dispatch`, so the font's settlement lookup is packed into shared-ClassDef format-2 subtables, read-back reassembles each input glyph's planned rules from that one lookup (`readback._check_settle`), and `compile_font` measures every packed group before the save.

A prototype derived a dispatch variant from a built font, outside the build. Issue #639 holds its test kit, with the variant and the font it came from, and the kit's results under DirectWrite.

## Why

`doc/engine-design.md` §14 says where a sweep unit's time goes: with the per-text loop in `ams-sweep`, HarfBuzz is most of a unit, and most of HarfBuzz's time on a text goes to the settlement rules it rejects. The prototype's replay of HarfBuzz's scan counts thousands of rules tried for a base letter in the font as built and a few dozen in the variant, outer and nested together, and HarfBuzz shapes random five-symbol texts with the variant in about a quarter of the time.

The cost is size and build time. The same shortening reaches every application that shapes the font, so the font's users get it too.

## What makes it safe

A nested lookup called from a chained-context rule must be given the glyphs outside the outer rule's input: the nested rules carry the whole backtrack and lookahead, and the outer rule's input is one glyph. The OpenType specification does not say whether a shaper must. The kit of issue #639 asks each shaper directly, with small fonts that give a different glyph name when a nested lookup cannot read outside the outer input: lookahead of one to four glyphs, backtrack that reads a glyph substituted earlier in the same pass, nested lookups in each chained-context format, Extension on either or both lookups, and nesting two and three levels deep.

| Shaper      | The kit's small fonts | The variant against the font as built                                       |
| ----------- | --------------------- | --------------------------------------------------------------------------- |
| HarfBuzz    | every case right      | the same on random texts in every smoke configuration                       |
| CoreText    | every case right      | the same on random texts in every smoke configuration                       |
| DirectWrite | every case right      | the same with default features; the stylistic sets are rerun (see below)    |
| Uniscribe   | every case right      | the same in every configuration the kit ran                                 |

The first DirectWrite run handed `hb-shape` a stylistic set alone as its feature list, and DirectWrite applies only the features it is handed once it is handed any, so those rows shaped without `calt` and compared nothing. Issue #639 holds a corrected kit that names `calt` and `ccmp` beside each stylistic set.

The dispatch ships once the corrected DirectWrite run on issue #639 is clean. No shaper outside those four has been asked, Adobe's own among them, and the dispatch does not wait on one.

## Decisions

### A bucket is the rule list one next glyph allows

For an input glyph `g` and a glyph `n`, the rules that can match when `n` follows `g` are those whose first lookahead slot holds `n` and those with no lookahead. Two next glyphs that allow the same ordered list share a bucket. So a glyph's buckets have disjoint next-glyph sets by construction, each bucket keeps its rules in the glyph's original order, and first-match-wins picks in a bucket what it picks in the whole list.

Grouping a glyph's rules by equal first lookahead sets is not enough. Refinement cuts a slot by the sets beside it in its group, so one glyph's first lookahead sets overlap without being equal, and a rule left out of a bucket it could match in loses its place in the order: a variant bucketed that way shapes random texts differently from the font it was derived from.

- The outer lookup takes the settlement lookup's place in the LookupList, so the stage order read-back checks does not move. For each input glyph it holds one rule per bucket, with no backtrack, the bucket's next-glyph set as its one lookahead slot, and one lookup record at sequence index 0. A last rule with no lookahead calls the bucket of the rules with no lookahead; it serves the end of the text and any next glyph no rule names.
- Nested lookups are appended to the LookupList and reached only through the outer lookup's records, which is how `readback._reach` already counts a lookup as the plan's.
- A rule with no lookahead is repeated in every bucket of its glyph. A rule whose first lookahead set spans several buckets is repeated in each. Each nested rule keeps its full backtrack and lookahead, so a nested lookup read alone still states when its rules fire.
- Bucketing reads the compiled format-3 rules, before refinement: `pack_lookup` then packs the outer lookup and each nested lookup as it packs the settlement lookup today, and the refinement cuts a bucket's rules only by the sets beside them in that bucket.
- Which buckets share a nested lookup is a packing choice with no effect on shaping. The prototype puts every glyph's k-th bucket in nested lookup k, which keeps the lookup count at the largest bucket count of any glyph.

### A ZWNJ after the input needs no bucket of its own

HarfBuzz skips a ZWNJ that a context slot does not hold and tries the slot on the glyph beyond; CoreText and DirectWrite do not skip it. The outer rules add a lookahead slot to every input glyph, so the question is whether HarfBuzz can read an outer rule through a ZWNJ into the bucket of the glyph beyond. It cannot, for the two reasons no settlement rule matches across a ZWNJ (`doc/engine-design.md` §7, the ZWNJ row):

- The glyph after a ZWNJ is a lock output, which no lookahead class names, so no outer set names it either: an outer set is built from the glyphs the rules' first slots name.
- Every lookahead class that names `space` or `periodcentered` names `uni200C` beside them. The three then allow the same rule list and share a bucket, so the outer set that holds a boundary glyph matches the ZWNJ itself, and no outer set that lacks `uni200C` names a boundary glyph to find beyond one.

So the ZWNJ's bucket holds the rules whose first slot names it and the rules with no lookahead, which are exactly the rules the font as built can match there. `pack_gsub` writes that bucket's outer rule first for its glyph all the same, so that a lookup without those two properties is still read the way a shaper that skips nothing reads it. Read-back states the second reason as a check on the outer lookup: an outer set that names `space` or `periodcentered` names `uni200C`.

### The dispatch lives in `pack_gsub`, and the plan does not know it

The crate plans rules, `emit_gsub` writes them, and feaLib compiles them, all unchanged. The dispatch is encoding, as the format-2 repack is, so the settle memo's key and the tables' stamp move only through `pack_gsub.py`'s own place in the code paths, and conformance tests one code path because every build takes it.

### Context ClassDef arrays in the outer lookup only

`pack_gsub` writes each packed subtable's backtrack and lookahead ClassDefs as arrays because HarfBuzz reads a class for every rule it rejects, and in the font as built that is thousands of reads a letter. The outer lookup keeps the arrays: it has few subtables, and every input glyph scans it. The nested lookups take fontTools' own choice, the sorted ranges: a dispatched glyph rejects few rules there, and the nested lookups hold many times the outer lookup's subtables. Measured on a variant derived from the built Senior Regular, with HarfBuzz shaping random five- and seven-symbol texts, arrays in every nested subtable make the OTF well over half again as large for about a seventh less shaping time, and arrays in the outer lookup alone cost a few percent of the OTF for a few percent of the time. With them in the outer lookup only, the OTF is smaller than the font's as built. The WOFF2 grows by about a sixth whichever is chosen, since arrays compress to little and the repeated rules do not.

### Read-back reassembles through the outer lookup

Read-back stays a structural comparison on the written bytes that never calls the packer.

- Per input glyph, the outer rules have the shape above, their next-glyph sets are pairwise disjoint, the rule whose set holds `uni200C` is first and the rule with no lookahead is last, and a set that names `space` or `periodcentered` names `uni200C`.
- Each bucket's rules, decompiled through `pack_gsub.per_glyph_sequences` and reassembled by `readback._reassemble`, are the plan's rules for that glyph that the bucket's next glyphs allow, in the plan's order. Read-back derives that expectation from the plan and the outer rule's set, not from the packer's buckets.
- Every nested lookup is reached from the outer lookup and from nothing else, and its lookupFlag is zero.
- `checked.gsub_budget` reads the LookupList's offset headroom beside the subtable-offset headroom, and the group ceiling applies to the outer lookup and every nested one.

## Open decisions

### Whether the kit's builder is checked in

The kit is built by scratch scripts. As a tool under `engine/tools/` it would let anyone with a Windows machine repeat the DirectWrite leg against a later font.

## Steps

1. Read-back through the outer lookup, and `compile_font` asking `pack_font` for the dispatch, with `engine/test_readback.py` holding a perturbation for each new divergence: overlapping sets, a bucket missing a rule, a bucket out of order, an orphan nested lookup, an outer set that names `space` without `uni200C`.
2. Measure on the built font: HarfBuzz time a text and a sweep unit's wall time, OTF and WOFF2 size, the subtable-offset headroom, and the build's added time and peak footprint. A peak that moves revises the `*_BYTES` constant at its call site and the docstring that argues it (`doc/parallelism.md`).
3. The gates: `make test`, then `make artifact-cycle`. The dispatch changes no shaping, so it adds no unit to the cycle's `review diff:` line, and a unit it does add is a defect in the dispatch. Then `make conform-deep`.
4. Rewrite in place what describes the settlement lookup's encoding: `pack_gsub`'s and `readback`'s module docstrings, `doc/engine-design.md` §7, §14 and its fault table, and `doc/testing.md` where a gate's answer changes. The surviving design facts of this plan go to `doc/engine-design.md`, and this file is deleted.
