# Engine design: stance surfaces, policy records, and the settled pipeline

This is the design of the engine that builds the fonts from the rune files, whose requirements are in [core-idea.md](core-idea.md). Core-idea says _what the system is for_; this document says _what the YAML looks like and what the code does_.

## 1. The architecture: settle in the kernel, transcribe to OpenType

- The Rust kernel's **settlement function** is the engine of record. Given a rune sequence and an active stylistic-set configuration, it computes ligation, the stance and join-surface cell of every position, every join height, and every extension amount.
- The FEA emitter is a **transcription** of the settlement function's decision table. Every emitted rule is a final, positive substitution whose context is already settled when the rule runs. No rule is committed and later repaired, because there are no later repair rules.
- Conformance is **empirical**: the compiled font is shaped through HarfBuzz and compared with the settlement function. The pipeline never predicts what a chain of substitutions will do by reading the emitted FEA.

This gives the two-part definition of “broken” that core-idea asks for, and it says where the fault lies. A **spec defect** is the settlement function's own output violating a structural invariant, which can be checked exhaustively against bitmaps and anchors with no font built. A **compiler defect** is HarfBuzz disagreeing with the settlement function, which is always a pipeline bug and never an authoring problem.

**A note on “the old font.”** In this document _the old font_ means the Senior font the old engine built from its one YAML file of letter families and stances, together with that engine and the FEA it emitted. It never means the engine's output. Commit `d23c0a87` is the last that holds the old engine, and `doc/abandoned-designs/` describes its demote oracle and guard tables (§13), so every mention of the old font below describes that record.

## 2. File layout

There is one file per rune, so a pair can be read in two editor panes, as core-idea asks (“one rune per editor pane, two panes”). `glyph_data/script.yaml` holds registries only, never policy, and its **predicate classes** are the only cross-rune sets. Classes keep shared sets from turning into per-rune copies, as the old font's most-shared context sets (`halves_exit_xheight`, `talls`) were.

To understand a pair, open the two rune files; there is no third place to look.

## 3. The rune file

### 3.1 Stances and ductus parity

Stance IDs name the pen motion (`loop`, `half`, `flipped`, `grounded-loop`), never a neighbor, boundary, or feature.

**Ductus parity** makes the closed set of motions mechanical: every stance names a motion in the ductus, and every ductus motion has a stance. Ductus values are prose strings, so a motion that is not drawn yet cannot be listed. A rune cannot be written in this format until its ductus is written. This departs from core-idea, as §15 records. Core-idea says to finish all of the ductus prose before starting the rewrite, and this design instead makes each rune wait on its own ductus. The reason is that unenforced prose written up front produced the old font's defective entries: in the old font's YAML, qsPea's ductus stops mid-sentence, and qsMay's omits the counterclockwise motion that core-idea names.

**Drafting ductus prose.** A stance gets a motion of its own only for a different pen motion, and several valid drawing orders are `-` bullets within one motion. Join constraints are never ductus: they are `pairings` and `unlocks` data, and a ductus sentence that states one moves into that data. Ink that changes only at a join is a §3.2 binding on the same motion, not a motion of its own, or ductus parity would require a stance for it. An agent drafts from the bitmaps, The Manual's Writing section (it has no per-letter stroke prose), `doc/core-idea.md`, and the old font's ductus entries (`glyph_data/quikscript.yaml` at commit `d23c0a87`). A motion whose prose the author has not signed off carries a trailing `# DRAFT — pending author sign-off` comment on its key line, a typo fix counting as an edit, and the author's sign-off removes it. The rune files are the sign-off list: grep for `# DRAFT`.

### 3.2 The surface

The surface is the stance's complete join capability, written as data; `$defs.surface` in `engine/schema/rune.schema.json` is its grammar.

- **`toward:` / `from:`**: an optional positive neighbor scope on an exit or entry row. The old font's positive allowlists are these scopes, one line each: ·Roe's baseline exit joins only a named list of families. Without them, every allowlist would be inverted into complement refusals, and join-count ranking would join hundreds of pairs that the old font leaves unjoined, a systematic inversion rather than an incidental mismatch (·Roe·It and its siblings).
- **`unlocks`**: stylistic-set rows that add an entry, an exit, or a pairing under a feature, each with an optional narrowing `when:`. The narrowing is needed in practice. Every one of the old font's stylistic-set stances is context-scoped (ss05's ·Tea both-baseline form only after ·Et, ss02's ·Tea x-height entry only after ·I), and an unlock without its context would widen behavior without anyone noticing. A context-free unlock is the exception, and a deliberate one: ss05 grants ·Tea's both-baseline pairing whatever the neighbors.
- **`require`**: the stance exists only when joined on the named sides. The ductus decides between a required stance and a binding. ·Fee's joined form is a different pen motion (it loops the other way), so it is a stance with `require`. ·Gay's joined baseline entry is the same motion redrawn, so it is a `joined:` binding (`reachable-at-the-baseline`) on its `sole` stance's baseline entry row. Only a stance may carry a requirement, per core-idea.

**The per-rune capability report (not built).** The per-rune capability report is a designed, generated, diffable report of each rune's complete capability matrix (entries × exits × pairings × unlocks × row scopes, per stylistic-set configuration). It is the join surface that core-idea says is “derived from the stance set and shown to the author”, and it is meant to be the first thing a reader or agent consults. No target generates it yet.

### 3.3 Policy records

`$defs.policy` in `engine/schema/rune.schema.json` is the grammar of the policy records, and none of them adds a stance.

- **`prefer`**: `mode: yields-to-joins`, the default, suspends the preference whenever the candidates' window join counts differ. That makes core-idea's “prefer X in isolation, but switch to Y when Y gives a better neighbor join” the default meaning of every preference. `mode: absolute` outranks join count and requires a `why:`. It is the rare, explicit case where taste overrides joining.
- **`extend` / `contract`**: where only one stance offers the targeted side and height, the stance name is left off. **`bind:`** names one of the stance's hand-drawn `bitmaps:` siblings as the drawing to use. It is for neighbor-conditioned junction ink that is more than a longer connector: ·Roe's `shortened-top` drawing after the climbing-loop ·Ye (an extend) and swept-up ·Out's `low-bend` drawing after ·See (a contract). §4's designed per-rune counts include bound shapes. Different amounts for different followers are separate records on the same stance, never sibling stances.
- **`why:`** is required on every resolve and every `mode: absolute` prefer, and encouraged everywhere else.

### 3.4 Conditions: the closed vocabulary

A `when:` object admits only the keys of `$defs.when` in `engine/schema/rune.schema.json`, which sets `additionalProperties: false` at every level.

Left-facing family lists are ligature-transparent (`spec_load._expand_ligature_lefts`). Without it, each new ligature would need an edit to the `from:` scope of every follower its trailing component already reaches, and a missed edit would lose the join without any error. Right-facing lists (`toward:` scopes, `when.right` and its `then:` chains) are not expanded, so a letter that joins into a ligature names the ligature in its `toward:` scope (·Gay's x-height exit lists `qsJai_qsUtter` and `qsJay_qsUtter`).

`space` and `zwnj` split runs and so determine word position. A condition cannot name `space` or `zwnj` on its own (`boundaryValue` in `engine/schema/rune.schema.json`), so no record can treat a letter beside one differently from the same letter at a text edge. A letter after a ZWNJ is therefore word-initial by definition.

The difference between the two directions bounds the lookahead depth. `left` may read resolved state, because the left neighbor is already settled, and it stands for all the context further left; it is the system's only memory. `right` may read only static capability plus a static `then:` chain. The grammar reads no further than the fourth raw token, so verification to depth 4 covers every rule that can exist.

The window grew past the original depth-2 bound because of the orphaned-·Tea windows. In ·Day·Tea·Utter·Low and ·Oy·Tea·Utter·Low, the predecessor's yield has to see the ·Low that makes qsUtter veto ·Tea's entry, and no record-level scope can express that. Depth 4 is needed for the same reason: in ·Day·Tea·Utter·Tea·X, the yield has to read the fourth raw token to keep the middle ·Utter from being left joined on neither side. The module docs of `engine/kernel-rs/src/deep_slots.rs`, `liveness.rs` and `fiber.rs` say which windows a deep token splits and how the table enumerates them.

Reading resolved right state, or reading past the fourth token, would be a schema change and needs a design review.

## 4. The stance-vs-accretion line

Core-idea calls this line the central question of the design: **a stance is a motion the hand makes to write the rune; everything that varies with the neighbors instead of with the hand belongs to the surface, the parametric layer, or policy.** Four checks enforce it:

1. **Ductus parity** (§3.1): a stance cannot be added until the motion it draws is written in the ductus.
2. **One unique hand-drawn bitmap**: the comparison runs anchor-normalized over all of a rune's hand-drawn bitmaps, `bitmaps:` siblings included. Two drawings whose ink differs only by connector or stub pixels at declared attachment rows are a build error that names the mechanism already expressing the difference (a surface row, an extension, or a stub), which keeps bound shapes from becoming free-form. The `padded-left-N` bitmaps that `pad_left` derives are not hand-drawn and stay out of the comparison. No build check implements this yet.
3. **Context-free identity** (§3.1): the triggering context lives in policy records that reference the stance.
4. **Complete in itself**: the surface states everything the stance can do, so reading the stance answers "what can this motion do?" with nothing outside the rune's own policy block.

The five-step decision procedure from the reform design classifies any record:

1. It differs only in which neighbors summon it: a `prefer`, a `refuse`, or a row scope.
2. It differs only in which anchors are live: a cell.
3. Its ink differs only as a join-local consequence of an anchor being live or declined: a `stub`, `joined`, `unjoined`, or `cells:` binding.
4. Its ink differs as reach toward one specific neighbor: an `extend`, parametric, or bound with `bind:` when the redraw exceeds connector arithmetic.
5. Otherwise the pen moves differently: a stance, named after the motion.

The discriminator between steps 3 and 5 is the ductus: a join-summoned redraw of the same motion is a binding, and a different motion (·Fee's reversed loop) is a stance.

The readability test still applies: entries may be long, but every line is one of a fixed set of explainable kinds, scatter is impossible because there is no third place, and `why:` one-liners explain what structure alone cannot.

Prefers, bound junction shapes, refusals, and resolves are the policy records that could accumulate again. The per-rune capability report is designed to show per-rune counts of each, and a linter is designed to flag pileups. These add visibility on top of the structural checks. Neither is built yet (§3.2).

## 5. Worked examples

The settlements that no record names a context for, ·It·No's three behaviors among them, are pinned as `EMERGENT_CELL_ROWS` in `engine/test_settle.py`, and `glyph_data/runes/` is the authority on what each rune holds.

### 5.7 Ligature formation

Formation runs before stance selection. In the model, formation is a settlement decision, and a guarded one. A ligature yields to its components in a window when the trailing component, left unformed, would join the follower and the formed ligature could not join it under any capability configuration. The module doc of `engine/kernel-rs/src/guard.rs` gives the verdict's semantics, `emit_gsub._formation_lines` compiles it, and `engine/test_settle.py` checks how each configuration's verdict map relates to the quantified one the font ships. Junctions on the left side are exempt: formation may still cost the predecessor its join (`qsTea_qsOy`), as it does in the old font.

#### Preserved outgoing strokes

A ligature stance's `outgoing.stance` maps it to the final sequence component's stance, and the ligature inherits that stance's outgoing permissions and applicable exit policy beside its own records, which coexist with them under the ordinary specificity order. `$defs.outgoing` in `engine/schema/rune.schema.json` is the grammar, `spec_load.outgoing_policy_record` decides which of the component's records apply, and `engine/pipeline/ligature_outgoing_check.py` checks at build time that each mapped stance keeps the component's outgoing joins.

### 5.8 An incomparable conflict, recorded

When prefers gathered at the two positions of a junction demand different outcomes, the build fails with `E-INCOMPARABLE`, an example window, and a paste-ready resolve stub, and the author records a `resolve` on one of the two runes (`$defs.resolveRecord` in `engine/schema/rune.schema.json`, and `Engine::apply_resolution` in `engine/kernel-rs/src/engine.rs`). `engine/test_settle.py` pins both live shapes: qsTea_qsOy's resolve against qsIt's `withhold-before-no-after-oy`, and at a doubled letter qsNo's resolve against its own `flipped-before-gay`. §6.2 gives the remedy for every other conflict.

## 6. Selection semantics

### 6.1 The settlement function

Settlement runs per run (boundary to boundary), after formation, left to right. At position i, the unit being ranked is the **pair candidate**: a cell of rune i together with the junction state toward i+1, which is a height or none. `engine/kernel-rs/src/engine.rs` is the only implementation, and its docs are the authority on each step.

1. **Entry binding.** A committed junction is bilateral and final. If position i−1 committed an exit at height h, only entry-h cells of rune i are candidates; entry-none cells are candidates only when the left junction committed no join. The follower cannot decline a committed junction, and an acceptor always exists, because step 2's lookahead closure at position i−1 found one.
2. **Lookahead closure** (`Engine::acceptor_exists`).
3. **Refusals**, which eliminate candidates before ranking.
4. **Ranking**, strictly lexicographic:
   1. Absolute prefers from both junction positions, most specific first (§6.2).
   2. **Window join count** (`Engine::prospect`). `flag_prospect_joints` in `engine/kernel-rs/src/fold.rs` flags as `joint` the rows whose scored prospect differs from the follower's settled choice.
   3. Yielding prefers from both junction positions, most specific first (`Engine::apply_prefers`).
   4. The runes' declared `order:`.
   5. **The final tiebreak** (`tiebreak_key` in `engine/kernel-rs/src/engine.rs`): a deterministic default for ties no record decides, so unpinned windows never become build errors. Ties settled here show up as table-diff rows, which keeps core-idea's "unpinned is the default, discovered not declared."
5. **Commitment.** The cell and junction state are final, and settlement moves to the next position. There is no revisiting and no repair pass.

### 6.2 Specificity, formally — and extensionally

A record's specificity is computed **extensionally**, as its match set: every combination of axis values its `when:` admits. Record A outranks B when A's match set is a strict subset of B's. Equal sets rank equal, and every other pair is incomparable, disjoint sets included. The module doc of `engine/kernel-rs/src/specificity.rs` is the authority on the model. A syntactic rank (resolved cell before stance before family) would disagree with extensional inclusion on real records and is undefined for mixed conditions.

Nested conflicts resolve silently between two extend records or two contract records on one rune, or two prefers gathered at one junction position: the one whose conditions nest inside the other's wins. Conflicts between prefers gathered at the two positions never do (`Engine::other_position_causes` in `engine/kernel-rs/src/engine.rs`). Non-nested conflicts within one position and every conflict between prefers at the two positions are hard errors, and the kinds of the colliding records decide the remedy. Prefers at two positions raise `E-INCOMPARABLE`, whose message carries a paste-ready resolve stub, and a recorded `resolve` on either record's rune settles the conflict (`Engine::apply_resolution` in `engine/kernel-rs/src/engine.rs`); at a doubled letter that is the rune's own resolve against its record at the follower's position. Two prefers at one position raise `E-AMBIGUOUS`, and two extend records or two contract records on one rune that co-match a window with different demands raise `E-INCOMPARABLE` (`specificity::pick_most_specific`), as do an extend and a contract that bind one side to different drawings (`adjustment_tokens` in `engine/kernel-rs/src/engine.rs`). A resolve cannot settle either, because the engine consults resolves only where prefers at two positions collide; the author edits the records instead, narrowing one record's `when:` so the conditions nest (the narrower record wins) or no longer overlap, making the records demand the same outcome (for two bindings, the same drawing), or removing one. A resolve can itself raise `E-INCOMPARABLE`, when two matching resolves pick differently or a matching resolve's `pick:` admits no surviving candidate, and the author then edits the resolves.

A bug in this order would look like a change of taste rather than a failure, so the order has extra tests: the `mod tests` of `engine/kernel-rs/src/specificity.rs`, and `engine/test_spec_load.py`.

### 6.3 Explainability and the emergence compensation

Emergent behavior has no authored line: reading qsMay.yaml does not say that ·May takes no exit before ·They+Utter. The design answers this with three compensations:

- (a) The explain CLI (`engine/pipeline/explain.py`) replays settlement with the full candidate table, every elimination attributed to a file and record, and the ranking stage that chose the winner.
- (b) Every emitted settlement rule carries a comment naming the rune records that shaped it, so reading the FEA leads back to one explainable decision.
- (c) The per-rune capability report cross-references policy on the other rune of every pair, so reading both sides of a pair does not depend on memory. It is not yet written (§3.2).

### 6.4 What the real records exercise

The rune files exercise these parts of the grammar:

- allowlist polarity: qsPea's x-height entry `from:` scope, which names families only, since the row's own height is implied, and which the ·Utter ligatures match through left-family transparency;
- a left resolved-state condition in policy, with a predicate class and an `except` carve-out: qsPea's baseline-exit refusal after a y6 join, `when: {left: {joined_at: y6}, right: {class: can-enter-at-x-height, except: [...]}}`;
- an explicit `cells:` row with a per-cell anchor override (qsOy's `open-on-the-left` loop) and a side-binding anchor override (qsMay's `joined_x: 2`);
- both stub polarities: qsPea's dips ink only when joined, and qsMay's grounded loop has base-drawing ink that its join removes;
- the flagged oddity `ink_y` (qsPea.half, qsThey, qsWay, qsZoo, qsThey_qsZoo) and the y6 height (·Pea·Pea, so all four `curs` lookups);
- the `self:` condition (qsIt's exit extension when entered) and a stylistic-set-gated extend (qsMay toward qsTea under ss03);
- unlocks in each capability set: ss03's, ss04's and ss07's narrowed by a `when:` (qsTea, qsIt, qsOwe), ss05's with no context (qsTea), and the composite markers of ss03+ss05 on qsTea;
- `pairings: only:` (qsIt) and `never:` (qsTea, qsMay);
- the predecessor's unjoined exit before an entryless ligature, and the §5.7 late-formation guard (`qs_formation_guarded` in `emit_gsub`);
- `bind:` and `trim:` at settlement (qsOut, qsOut_qsTea, qsRoe);
- `pad_left` (half qsTea before ·J’ai);
- `resolve` in its against-a-named-record form (qsMay, qsNo, qsTea_qsOy);
- the ss10 overlay.

No rune exercises a positive `word:` record, an `is: namer-dot` condition, `selectable: false` (only the fixture spec's qsTea.half top entry uses it), or `x_off_convention`.

## 7. Compilation to OpenType

`emit_gsub`'s and `emit_gpos`'s module docstrings give the lookups in the order they apply, and `pack_gsub`'s how the settlement lookup is written after compilation.

| Format construct    | OpenType realization                                                                                                                                                                                                                                                                                                                      |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Settlement          | The decision table transcribed as chained-context single substitutions: backtrack matches _settled_ classes (GSUB backtrack sees post-substitution glyphs), lookahead matches _raw_ classes. Positive rules only, no selection-semantics `ignore sub`                                                                                     |
| Word position       | Fallback-row ordering for word-final defaults; the substitute-then-revert lookup pair is kept in reserve for positive `word: final` records                                                                                                                                                                                               |
| The ss10 overlay    | Under ss10 nothing forms, settles, or attaches (the user's ruling: "ss10 join suppression also means don't ligate"), and no settlement table is built for the configuration (`conform.OVERLAY_CONFIGS`)                                                                                                                                   |
| Variation sequences | A cmap format 14 subtable (`compile_font.add_variation_sequences`) maps a letter followed by a selector of the registry's `variation_sequences` to a glyph drawn from the stance the selector names. Settlement reads only the raw cmap glyphs, so the selected glyph settles nothing and joins neither neighbor, by design (§15 item 12) |

**The sound factorization is subtables, never per-family lookups.** The §7 GSUB encoding is one settlement lookup, split into per-family **subtables** for size and dispatched to nested lookups for speed (`engine/pipeline/pack_gsub.py`). Subtables share the lookup's single left-to-right pass, so backtrack still sees settled neighbors; the shaping spec defines this within-lookup behavior, and the old font already relies on it. The dispatch's nested lookups share that pass too: no feature registers them, and the outer lookup applies one at the position its pass has reached. Per-family **lookups** are unsound: each lookup finishes the whole buffer before the next starts, so a rune whose family's lookup runs first would see a raw left neighbor, and because left adjacency between families is cyclic, no lookup order fixes this. The only sound multi-lookup factorization is the two-strata fallback below.

**Four shapers give a nested lookup the context outside its outer rule's input.** The dispatch depends on it: the nested rules carry the whole backtrack and lookahead, and the outer rule's input is one glyph. The OpenType specification does not say whether a shaper must, so each shaper is asked directly, with a test kit that `engine/tools/nested_lookup_kit.py` builds. The kit's first part shapes small fonts that give a different glyph name when a nested lookup cannot read outside the outer input: lookahead of one to four glyphs, backtrack that reads a glyph substituted earlier in the same pass, nested lookups in each chained-context format, Extension on either or both lookups, and nesting two and three levels deep. The table records the runs on issue #639, the Windows ones among them, whose second part compares a dispatch derived from a built font, outside the build, with the font it came from.

| Shaper      | The kit's small fonts | The derived dispatch against its font                 |
| ----------- | --------------------- | ----------------------------------------------------- |
| HarfBuzz    | every case right      | the same on random texts in every smoke configuration |
| CoreText    | every case right      | the same on random texts in every smoke configuration |
| DirectWrite | every case right      | the same in every configuration the kit ran           |
| Uniscribe   | every case right      | the same in every configuration the kit ran           |

Uniscribe differs from HarfBuzz on some texts of the built font for reasons unrelated to nesting (issue #644), so its counts in the kit's second part fall short. No shaper outside those four has been asked, Adobe's own among them.

The designed fallback is two-strata staged-wave emission: stratum 1 over raw facts and stratum 2 keyed on stratum-1 output classes, always two passes and never an empirical fixpoint. Chains within a stratum still rely on within-lookup sequencing, so the last-resort fallback is one wave per dependency rank, bounded by the longest settled chain. In every case the guard, demote, and repair categories stay deleted, and only emitted size is at stake.

## 8. Generated artifacts

The build writes two diff-stable tables per settlement configuration under `engine/out/build/`, so a change in the font's behavior shows up as a table diff: the settlement table (`settlement-<config>.tsv`) and the join table (`joins-<config>.tsv`). The crate's `engine/kernel-rs/src/artifacts.rs` writes both, `engine/pipeline/table.py` reads them, and `engine/pipeline/kern.py` writes the kern table beside them.

The capability matrices, one per rune and configuration, are the §3.2 per-rune capability report. They are designed but not emitted. The settlement table's `joint` flag already marks the rows where the left's choice depends on the right context (§6.1).

## 9. Defect detection

`defects.run_gates`, which `run_build` runs, checks the tables and the realized glyph bitmaps before any font exists: `E-UNREALIZED` (`geometry.junction_gap`), `E-DANGLE` (`geometry.verify_unjoined_safe`), `E-CONTACT`, `E-EXTENSION-BAND`, `E-ANCHOR` and the dead-policy report, which `engine/pipeline/defects.py`'s module docstring describes. The crate's `E-UNACCEPTED-EXIT` stops the table build before them. Nothing reports a signature listed in `engine/contact-allow.yaml` whose finding has gone away.

These defects have no gate, or only part of one:

| Defect                         | Mechanism                                                                                                                                                                                                                                                                                                                                                                                                                                   | Disposition                                                                                                                |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| Collision / false thick stroke | Designed: facing vertical runs of the same orientation within 1 px of each other over at least K rows, joined or not, found from `stroke:` and ink columns                                                                                                                                                                                                                                                                                  | Not built. Designed as a flag with a signature, promotable to a refuse                                                     |
| Orientation mismatch           | Designed: join rows pairing orientations that a small per-rune table of dislikes rejects (the ·No case)                                                                                                                                                                                                                                                                                                                                     | Not built. Designed as a flag only, with a per-detector severity override that can promote a flagged class to a hard error |
| Cross-break leakage            | Across a run-splitting boundary (space, ZWNJ), settling the whole run equals settling its halves by definition, and the conformance sweep's split-buffer check compares each such text with its segments shaped alone. Mid-word non-join adjacencies are _not_ isolated by definition, because the left's resolved state can condition the right. A bad/benign leak classifier over the table's break rows is designed; the engine has none | Split-buffer check in the conformance sweep; leak classifier not built                                                     |

A font is broken when any reachable window produces an `E-` error. An agent fixing defects in a loop rebuilds the tables, which needs no font, and each fix is a one-line record change: a refuse, an extend amount inside its band, an unjoined shape, or a resolve.

## 10. Testing and pinning

Five tiers, cheapest first. The first two need no font.

1. **Spec validation** (`spec_load.load_spec`).
2. **The font-free enumeration.** The crate's fixpoint settles every reachable window over the alphabet and the boundaries, and the §9 defect gates read the result. This tier takes minutes and is the agent's inner loop.
3. **Structural comparison with the plan, and reachability, checked on every build**: read-back (`engine/pipeline/readback.py`), the crate's fold (`fold::assert_outcome_partition`), the witness stage (`run_build.run_rule_witnesses`) and the shipped-order walk (`run_build.run_emitted_order`).

   A rule missing from the font fails read-back, and an unreachable rule fails the fold or the witness stage. Neither check depends on a sweep's maximum length, so the sweeps carry no coverage obligation. Where the deep slots are enumerated at class grain, a witnessed row stands for a fiber of label windows, and the build checks that the fiber's members settle alike (the partition check, the member cross-check and the fiber check) instead of assuming it.
4. **The string replay, then the HarfBuzz sweeps**: the string replay on every build (`run_build.run_replay_strings`), the per-edit conformance sweep (`engine/pipeline/conform.py`), the deep sweep and its targeted form (`engine/tools/deep_sweep.py`), and the deep replay (`engine/tools/deep_replay.py`).

   Compared with shaping every edit through HarfBuzz, this arrangement compares the font's structure with the plan on every build and reaches deeper texts, and it samples shaper interactions less often: an interaction visible only at length 5 waits for the deep sweep instead of the next cycle.
5. **Pins.** The data-expect notation and the Manual corpus are the pins (`doc/data-expect.md`, `engine/validation/check.py`). Planned backward-compatible additions: an any-of connective in the corpus (its current form is `check.assert_expect_any`), in-string stylistic-set scoping for single connections, a word-position scope marker, and an optional extension-band assertion. Whole-word assertions remain the preferred cheap check.

**The window locality rule** is what the per-edit checks depend on. For one configuration, the engine's result for a window (the settled left, the input and its four raw right slots) is a function of these inputs and nothing else:

- the crate and `glyph_data/script.yaml`;
- the rune files of the families the window names, including every ligature rune whose `sequence` is a contiguous run of the raw tokens;
- their closure under `spec_load.rune_closure`, which adds a ligature's trailing component and the transitive `resolve.against` targets;
- the cross-rune structure that `spec_load.spec_structure_digest` and `capability_features` state.

It holds because the condition vocabulary is closed (§3.4), the engine reads no slot beyond the four raw slots a case line carries (`Engine::cond_matches_right` returns `None` for a condition that needs a slot outside the window, and `deep_slots.rs` relies on that), refusals are decidable one position to the left, and the formation guard is a pure function of the ligature and its two raw slots.

There are three exceptions, and all are computable:

- **Class-ranked specificity.** `specificity::outranks` orders records by match-set inclusion, so a rune joining or leaving a predicate class re-ranks every record that names the class, including in windows that name neither rune. That is why class and group membership are part of the structure digest the string replay is keyed on, so a membership change walks every text there.
- **Reachability.** An edit can make a cell of another rune unreachable or newly reachable. This changes which windows exist and not what any window settles to, and every window that exists only after an edit is reached by a text naming the edited rune.
- **Imported windows.** A configuration's rules for a pair of letters can change because another configuration's rows changed, since each table takes in the windows other configurations keep live (§14.1), whatever the texts reaching the pair name. No window's settlement changes, but the rules a replay walks do. The string replay and the deep replay record the tables' imported windows (`run_build.imports_digest`) and walk every text when they move.

`run_build.replay_structure_stamp` is the whole-store half of the replay's key: the non-rune data, the build-side code and the crate, the semantics tokens, the structure digest, the capability features and the maximum length. While it is unchanged, a build walks only the texts naming a rune whose digest changed, closed under `rune_closure`. The settle memo's key depends on the same rule, so a counterexample would be a bug in all of them. Across configurations, the rule gives this: under a given configuration, a window that names no rune with an unlock or a `feature:`-conditioned record under that configuration settles identically to `default`.

**Which gate catches what, measured by fault injection.** Each fault below was injected as an uncommitted edit, built with `run_build`, swept with the conformance sweep, and reverted. `engine/perf/faults.yaml` is the executable authority on the rows some gate catches at the current head: each row's patch, the gates that catch it there, the steps that reach them and what their messages must say, which `engine/tools/fault_kit.py` re-injects (`doc/perf-check.md`).

| #  | Fault                                                                                                                                                  | Injected in                                                      |
| -- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------- |
| 1  | a live third slot forced dead for one context (·Ah before ·Gay·No)                                                                                     | `liveness.rs`, `third_live`                                      |
| 2  | one product row dropped before the fold (·Awe after `qsAh.sole.ex-y5`, before ·At·May)                                                                 | `fold.rs`, `Prepared::new`                                       |
| 3  | a wrong slot restriction: `qsYe.loop.ex-y0` before ·See admitted alongside right1 labels no producing window had                                       | `fixpoint.rs`, the successor enqueue                             |
| 4  | one class-grain row's member cross-check skipped while a member settles differently at its actual left (·Bay after an extended ·Utter, before ·Gay·It) | `fixpoint.rs` member cross-check, `engine.rs` `transition_trace` |
| 5  | two rules of one input swapped in the FEA text alone                                                                                                   | `emit_gsub._settle_lines`                                        |
| 6  | the same two rules swapped in the plan, text and mirror together                                                                                       | `emit_gsub._ordered_settle_rules`                                |
| 7  | one glyph moved between two lookahead classes of a packed subtable                                                                                     | `pack_gsub._format2_subtable`                                    |
| 8  | the ZWNJ-explicit boundary row omitted for one input (·Ah before ·Fee)                                                                                 | `emit_gsub._settle_lines`                                        |
| 9  | one rule's third lookahead emitted as the boundary class                                                                                               | `emit_gsub._settle_lines`                                        |
| 10 | one curs anchor dropped from the GPOS text (`qsAh.sole.ex-y5` at y5)                                                                                   | `emit_gpos.emit_gpos`                                            |
| 11 | a rule shape no earlier build emitted (a ZWNJ in one committed backtrack)                                                                              | `emit_gsub._ordered_settle_rules`                                |
| 12 | a different uharfbuzz pinned in `uv.lock`                                                                                                              | `uv.lock`                                                        |
| 13 | a wrong slot restriction: `qsPea.full.ex-y0` before ·Roe admitted alongside right1 labels no producing window had                                      | `fixpoint.rs`, the successor enqueue                             |
| 14 | a window of `default`'s snapshot served to a delta whose exclusion refuses it (the key test and the read test skipped)                                 | `engine.rs`, `shared_memo_entry`                                 |

Row 13 of the fault kit reaches the fold's certificate check, and row 3 stops in the enumeration before the fold runs. Row 13 proves one branch of that check, the unsupported right slot at the second slot. The refusal's left and producer forms, the completion refusal and the guard refusal have no row, and the kit counts the `fold` gate as reached for any crate change, so a change that breaks one of them passes row 13. No row reaches the witness stage: row 1 stops at the string replay, which `run_build` raises before the witness stage starts, and row 13 stops in the fold, which writes no table for the stage to read. The witness stage has no standalone entry, so the kit reports a change that touches it as `unreached: witness` beside the rows it runs. The witness stage's gap is accepted. Row 14 is the one row whose patch reaches the memo code: the enumeration's member cross-check refuses a delta that reads a window its exclusion refuses before the string replay, which would read the wrong table, is reached.

What the table shows. On the data side, the replay caught both faults reachable at maximum length 4 (rows 1 and 2), and the conformance sweep, once the build was allowed to produce a font, caught the same texts and nothing more. The slot faults divide by kind: the wrongly forced liveness (row 1) was caught by the witness stage through the successor's rule, and the wrong slot restrictions by the crate before it writes a table, row 3 in the enumeration and row 13 in the fold, which names the row and the unsupported right slot that no producing window had. So keying the conformance sweep on code (tier 4) loses nothing at the conformance sweep's maximum length that the replay and the witness stage do not already check.

Row 4 is the kind of fault every per-edit gate misses. At maximum length 4, a text puts a letter in the third slot only behind a boundary left and never puts a letter in the fourth slot, so a fault confined to the deep slots behind a letter left can only be found at a greater depth. The deep replay is the deep sweep's cheap form for that case: a per-family `replay-strings` walk at maximum length 5 costs minutes per configuration, against a length-5 HarfBuzz sweep's wall time, which each `make conform-deep` run prints as its `[t] conform-deep` line and records as the `elapsed_s` of its check line in `engine/out/cycle-timings.ndjson`, and the cycle marks it due on the crate edits and rune edits that could have caused such a fault.

On the emitter side, read-back caught every fault in the transcription from FEA text to bytes (rows 5, 7, 8, 9 and 10), and the conformance sweep caught every fault that changes shaping. Row 6 needs the shipped-order walk. Its fault class also arises from the tables alone: a configuration's fold treats a window it never reaches as a don't-care, so one of its rules can match a window only another configuration reaches, give it another outcome, and ship ahead of that configuration's own rule. The table build closes that case before it writes any table (§14.1), and the walk checks every row the case can reach and every continuation of a row's open slot. The emitted order is decided in the plan, by `_ordered_settle_rules`' stable sort over the configurations' fold, and none of the per-configuration checks read it: read-back compares the font to the plan, `_assert_fold_sources` counts sources without order, the witness stage first-matches in each configuration's own table order, and the string replay walks the tables' rules. Without the walk, only the conformance sweep would check the shipped first-match order, and the conformance sweep's key does not change on a rune edit. The walk replays `ordered_fold`'s order against every configuration's rows on every build, keyed on the same inputs as the tables, so an ordering fault that a rune edit exposes without adding a behavior class fails that build instead of waiting for the next code change or deep sweep. The walk matches `uni200C` as a literal label, and the ZWNJ lock makes that reading exact for settlement: every rune after a ZWNJ is its lock output, which no class names and whose rules carry no backtrack, so HarfBuzz's ZWNJ skip lets no rule match across a ZWNJ and no ordering fault hides behind the skip (`emit_gsub._assert_no_match_across_zwnj`). The one subtlety is the deep classes: a rule folded from another configuration's fiber partition can admit part of a class of this one, and the walk checks such a row member by member instead of through a representative. On the shaper side (rows 11 and 12), neither fault changes any shaping, and each one changes the deep sweep's record key, which is what the tier-4 design requires.

No sweep reads the settlement table's `joint` flag: the conformance sweep and the string replay cover every text up to length 4 whatever the flag says. For pure refactors of the emitter, byte identity of its output is the check. Across spec changes, behavioral equivalence is the settlement-table diff.

## 12. Kerning

The module docstrings of `engine/pipeline/kern.py`, `engine/pipeline/emit_gpos.py`, `engine/pipeline/kern_inventory.py`, `engine/review/kern_routes.py` and `engine/review/kern_writer.py` hold the contracts (the record, facing pairs, the kern stage, the compilation, the editor and the gates); this section holds the design facts.

**Kerning moves only pairs that do not join.** A joined pair's length belongs to `extend` and `contract` (§3.3).

**A pair's kerning lives in the leading rune's file**, in a top-level `kern:` block beside `policy:`. It is outside `policy` because policy shapes settlement and kerning reads settlement's result.

No other record may read a settled right neighbor (§3.4); a kern record may because GSUB resolves fully before GPOS, so both glyphs are settled when kerning is evaluated. The same staging makes a key on a settled pair context-aware at no cost: `flipped` before `half` ·Tea encodes the ·It that caused the half.

## 13. The outside checks and the old font

Two checks hold the engine to something outside itself: the `data-expect` pins (§10, tier 5), which the build's pin gate and `make test` replay against the fonts, and the review corpus's diff against the accepted snapshot, in which every visible change is a unit until the author accepts it with `make review-accept`. The diff is a readiness row and a summary line, never a red gate. The review queue's blanks gate an accept, not a build or a release, and the engine has no counterpart to the old font's leak gate (`doc/abandoned-designs/guard-tables.md`): the author's rulings. What this arrangement gives up is a fixed outside reference, since a mistake that is accepted becomes the reference, so the pins are the check that stays fixed. A pin the engine disagrees with stays as the author wrote it and is marked pending until the author rules (`doc/data-expect.md` § Pending pins).

The rune files hold the old font's letters, and three rules govern what they keep of it:

1. **No patch layers.** The rows of the old font's three override tables (`restore_isolated_form_overrides`, `predecessor_demote_overrides`, `trailing_demote_overrides`), `_PENDING_BK_ENTRY_GUARDS`, and the guard, demote and isolated-restore passes have no counterpart. A behavior of theirs that the runes keep is an explicit refuse, prefer or resolve with a written reason.
2. **Old outcomes are not preferences.** Where the old font's outcome rests on modifier-count and emission-order accidents, the build raises `E-INCOMPARABLE` or `E-AMBIGUOUS`, and the author settles each conflict with the remedy §6.2 gives for its kind, which is a recorded `resolve` only where prefers gathered at two positions collide. No tool proposes those resolves.
3. **The kerning is the old font's, as the author refines it.** The rune files' `kern:` blocks hold the old font's Senior kerning (§12) as the author refines it in the review app's kerning view.

## 14. Pipeline modules

Each pass is small and testable on its own, with an artifact that can be dumped between stages. The modules live under `engine/pipeline/`, and each module docstring states its role.

### 14.1 The kernel crate: design facts from the port

These are the facts measured during the port of settlement to `engine/kernel-rs/` that the crate's structure follows from.

- **Packed keys give the speedup, not the language.** CPython beats both Rust and Go at inserting a ten-slot _string_ key, because it caches string hashes. The same insert on a packed integer key is an order of magnitude faster. A port that kept string keys would lose most of the gain. A fast non-cryptographic hasher without a finalizer measured _far slower_ than SipHash on these keys. A finalized hasher measured _far faster_, and every map and set in the crate uses it (`engine/kernel-rs/src/hash.rs`).
- **Rust, not Go.** Rust's speedup stayed flat as the problem grew, while Go's shrank as its garbage collector scanned a larger live heap. A memoized fixpoint whose whole working set stays live until the build ends is the worst case for a tracing collector and the best case for an arena.
- **The kernel interface is a serialized dump, and `engine/pipeline/kernel_io.py` is its contract.** PyO3 is worse on every count: its only advantage over a dump is saving a serialization measured at a small fraction of the build, and passing Python objects across the kernel interface rebuilds the object graph the packing exists to remove. `spec_load.py` is outside the runtime closure and is not ported.
- **Each configuration's table answers the windows the others keep live, wherever the shipped order would let its own answer fire first** (`engine/kernel-rs/src/crossconfig.rs`). A `#NA` after a letter is read as every label in that slot and every later one (`fold::open_slot`); the shipped-order walk reads it the same way and checks it independently (§10). A window two configurations settle differently, or one that overlaps another configuration's window through such a slot with another outcome, is a build error naming both, since no lookup can give both. The overlap counts every continuation of an open slot as live, even one the source configuration never reaches. The walk assumes the same, so relaxing only the exchange would move the error into the walk, after the table build and with a less pointed message, and relaxing both would need each continuation's reachability in the source, computed inside `build-tables` at the run's memory peak. The widened ss05 is the worked example: ss05 and ss03+ss05 take in `default`'s window for ·See before ·At·May after an unexited ·Tea, which splits that ·Tea left out of the block whose rule answered it. Leaving the shipped order out of the criterion would also move every window that a marker copy's head start, or an earlier configuration's identical rule, already protects: on the current spec that takes millions of windows into every configuration and multiplies the exchange's time and the build's peak memory, so the criterion keeps the shipped order.
- **The risk concentrates in the liveness probe** (`liveness.rs`). Most of the runtime is in this one module, and it is the subtlest and the easiest to get wrong without noticing: a liveness verdict that opens too little omits windows, and the font is then wrong in a way no per-row assertion can see. The check for this is the `replay-strings` subcommand (`replay.rs`), which `run_build` runs on every build (§10, tier 4).
- **No Python twin.** There is no Python settlement engine. Keeping one for independent verification meant writing every settlement change twice, which was the port's largest real cost. Correctness is checked by gate:conform, which shapes the compiled font through HarfBuzz and compares it with a re-settle, and by the string replay. The author-facing tools (`explain`, `probe`, the review corpus) reach the same crate through `settle-cases`, so reproducing any build or explanation needs both `uv` and `cargo`.
- **The trace memo is the unit of sharing across configurations** (`engine/kernel-rs/src/memo.rs`). The measurement (`--cache-stats`'s `shared_memo_hits` beside `trace_cache`) shows that the wall-clock time of a delta is spent not on the traces it skips but on the memo hits it still performs and the per-context derivations it re-runs. Most of what memo sharing gains is memory, and a cheaper hit path is the next thing to optimize.
- **What a port does not fix.** At the full alphabet the conformance sweep is Θ(alphabet^max_length), and no change of language touches that exponent. `--conform-max-length` is a coverage setting that changes numbers a rewrite cannot reach. The fixpoint's cost grows steeply with the alphabet, and a port changes the constant and not the exponent, so growth that outruns a speedup calls for skipping work whatever the language. `make memory-series` measures the table build's CPU time and memory on the whole alphabet. The class-grain deep slots reduce the row count but not the run time, because per-window cost rises by almost exactly the reduction factor, so their benefit is what fewer rows save downstream, not seconds.

### 14.3 The schemas

`engine/schema/rune.schema.json` and `engine/schema/script.schema.json` (JSON Schema draft 2020-12) are the only source of the structural rules. `spec_load`'s module docstring says how it validates the rune files and the registry against them, and names the rules it checks that the schemas cannot express.

### 14.4 The sweep crate: design facts

`engine/sweep-rs/src/main.rs` describes `ams-sweep`, the crate that runs every HarfBuzz sweep's per-text loop.

- **A unit is one process.** uharfbuzz builds with `HB_NO_MT`, so a process shapes on one thread, and a unit is one process. The define is not what keeps a unit a process: compiled without it HarfBuzz shapes the same slots at the same speed on one thread, and under it a font object a thread is safe only with every font and buffer created and destroyed under one lock, since they count references on function tables the process shares. Threads would have nothing to save. Starting a unit (the spawn, and reading the spec dump, the facts and the font) takes about a hundredth of a second, against the seconds a per-edit unit runs and the minutes a deep unit does. Both sweeps price a unit so that memory admits more units than the machine has cores, on every fleet machine (`artifact_cycle.conform_job_budget`; `engine/test_deep_sweep.py` for the deep sweep at its window ceiling), so what threads would share buys no width. Units of one configuration settled through one walk settle about 6% fewer windows, and settling is a few percent of a unit. A process also gives each unit a peak footprint of its own, which the sweeps record and the `*_BYTES` prices are measured from, and keeps one unit's failure from the units beside it.

## 15. Honest weaknesses and open questions

1. **The settlement emitter carries the most risk.** It is built and shipping: one `useExtension` settlement lookup, which `pack_gsub` writes before the font is saved as a dispatch on the glyph after the input, an outer lookup and nested lookups whose rules it regroups into shared-ClassDef format-2 subtables, refining each rule within its group, which keeps each lookup's subtable count to what its rules' bytes need. The remaining risk is emitted size, not feasibility: the refined rules, and the rules the dispatch repeats in every bucket that can match them, grow the OTF as the alphabet grows. The dispatch also rests on shapers giving a nested lookup the context outside its outer rule's input, which no specification requires; the four shapers asked do (§7), and no other has been asked. The two-strata fallback of §7 stays designed and unbuilt as the deeper reserve; §7 notes that it still relies on sequencing within a lookup. The module docstring of `engine/pipeline/pack_gsub.py` describes how rules are bucketed, grouped and ordered. The packing favors subtable-offset headroom; read-back checks each input glyph's buckets and their per-glyph rule order against the plan and enforces `readback.SUBTABLE_OFFSET_HEADROOM_FLOOR`, on the subtable offsets and the LookupList's alike, and `readback.GROUP_RULE_BYTES_CEILING`.
2. **Emergent behavior lives off the page.** Two of the three §6.3 compensations exist: the explain CLI and the per-rule provenance comments. The per-rune capability report, which cross-references both sides of a pair, is not written, so until it is, reading both sides of a pair depends on running `explain` one sequence at a time.
3. **Cells could become the new sprawl.** The number of minted cells is bounded by the real join states, which OpenType has to store anyway, but the readability claim depends on the derived matrices staying small. The per-rune capability report is the designed check.
4. **Greedy left-to-right settlement disagrees with the old font in unpinned spots.** The systematic source, allowlist polarity, is handled by the `toward:`/`from:` scopes (§3.2). The disagreements a pin or regression check names wait on the author's ruling, and the rest show only where an edit's review diff reaches them, so some old emergent outcomes the author preferred without saying so will be rediscovered slowly.
5. **The specificity order fails quietly if it fails.** Hence extensional semantics, stratified evaluation, and a regression suite with named cases. This is the one component with a budget for extra testing, spent in `engine/kernel-rs/src/specificity.rs`'s `mod tests` and the real-YAML pins in `engine/test_spec_load.py`.
6. **Prefers, bound shapes, and resolves are the policy records that could accumulate, bringing back rules added one patch at a time.** Required targets and required `why:` fields make that growth visible, and the designed pileup lints and per-rune counts (§4) would add to that; neither is built. None of these prevents the growth.
7. **Stylistic-set composition is sampled, not proven.** The model defines behavior for every combination (unlock rows compose by union). Conformance checks each set alone, each combination the registry declares under `interactions:` in `glyph_data/script.yaml` (`conform.SETTLEMENT_CONFIGS` lists them), and the Manual's configurations. Undeclared combinations ship best-effort and documented: they are not a build error, because the font is user-facing, and they are not silent. A set that no unlock row names (a policy-only set) can gate policy records alone, so its only effect is to veto or prefer. A policy-only set gives marker copies to every rune that owns a record gated on it, so in an undeclared combination with another set the joins beside those runes can break even outside the windows its records name.
8. **Ligature formation depends on resolved context, and one kind of guard verdict cannot be expressed.** The §5.7 late-formation guard decides formation per window from the runes' join surfaces. It is configuration-blind and derived, not authored (·Day·Utter·Low is the worked counterexample). A verdict that blocks at every boundary second slot while releasing specific letter seconds compiles through §5.7's forming-rows-first inversion; ·Day·Utter·See·Low and ·Day·Utter·See·Utter need it. A verdict that blocks at some boundary second slots but not all cannot be expressed in the pre-marker formation lookup and is a hard emitter error. A verdict that differs across capability configurations is not an error: `engine/kernel-rs/src/guard.rs` quantifies the verdict over the powerset of capability features and blocks only where every configuration agrees. The powerset covers capability features only, so a policy-only set's formation verdicts are checked by `engine/test_settle.py`'s per-configuration guard sweep, which requires the set to sweep the map default sweeps. The conform sweep cannot check them, because both of its sides form ligatures from the same quantified verdicts.
9. **The orientation vocabulary is coarse** (`horizontal|vertical|diagonal`). Its values are author judgments with no ground truth but the eye, and wrong values would produce confidently wrong flags. Suggestions from bitmap gradients could help seed it.
10. **The ductus gate is resequenced from core-idea’s stated want.** Core-idea says to finish all ductus before the rewrite; this design gates per rune instead (§3.1), giving up the global up-front pass in exchange for mechanical enforcement per rune. Residual risk: motions with neither bitmap nor prose are caught by neither order, and writing the hardest enumerations under conversion pressure may bias the prose toward the bitmaps. This departs from a recorded author decision and is pending sign-off.
11. **Deleted knowledge can be lost without notice in corners no gate reaches** (the archive documents real depth-5-only regressions). Read-back's structural comparison with the plan and the witness stage's reachability check close the structural and reachability part of this risk by construction. Where the deep slots are class-grain they do so per equivalence class, which detects a dead class but not a dead label combination inside a live class. The build's check that every member of a fiber settles the same way keeps that narrowing sound. The per-edit depth-4 sweep covers shaper semantics, and the periodic deep sweep (`make conform-deep`) looks at depth 5 and beyond at an affordable cost. It is outside the per-edit budget, so it can go as deep as an overnight run allows, and it falls due whenever the emitted lookup gains a new behavior class. The accepted remaining cases: an interaction visible only at depth 5 or more waits for the deep sweep instead of the next cycle, and some taste will still be rediscovered by eye later.
12. **A variation sequence cannot join.** The selected glyph is in no settlement input (§7), so in Senior a forced stance joins neither neighbor, where the old font's `calt` joined it. Settlement has no forced-stance letters, by the author's decision. The selectors exist to show a stance on its own (the README's "Variation selectors" section), The Manual's transcription types one only where the letter stands unjoined, and settlement reaches the half and alternate stances that joined words need without one. A forced-stance letter would widen the settlement alphabet, and with it every enumerated window, every sweep, the review corpus and the GSUB, and would need a ruling on whether a forced stance overrides the refusals that keep settlement from choosing it.
13. **Chromium shapes the namer dot alone.** Chromium ends a shaping run at U+00B7, so a Chromium page draws the dot unlowered before a Short letter, since the lowering rule reads the letter after the dot (`doc/abandoned-designs/namer-dot-chrome-itemization.md`). The review app draws its samples through a stand-in code point that keeps the run whole (`namer_dot_stand_in_font` in `engine/review/serve.py`); the fonts have no such stand-in.

Open questions left for implementation: whether the locked-copies ZWNJ optimization ever replaces the ZWNJ-lock-plus-coverage-transform, and the namer-dot Chrome itemization issue, which stays in `doc/abandoned-designs/`.
