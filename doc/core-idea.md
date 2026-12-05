# Core idea

This document states the author’s requirements, taken from interviews, for Abbots Morton Spaceport, a Quikscript Senior font generated from a YAML specification. It records _what the system is for_ and _what makes a design good or bad_. It does not say how to implement it; `doc/engine-design.md` does.

## Vocabulary

Why **stance**: “form” already has several meanings in type design (_letterforms_, _contextual forms_, _positional forms_), and a reader would bring the wrong one. “Stance” has no type-design meaning, and it suggests both things a stance is: a drawn shape (it _is_ a bitmap) and a fixed policy about joining (what it offers, accepts, and refuses).

Why **rune**: the things that own stances are characters _and_ ligatures, and “character-or-ligature” is clumsy. The nearby words are taken. A **glyph** is the compiled output shape. A **character** has a code point by definition, so a ligature is not one. _Letter_ and **form** carry type-design meanings. Every character here _is_ a Quikscript letter, but the document says “character” to keep the unit with a code point distinct from the glyphs that draw it. Unicode’s Runic block (U+16A0–16FF) holds real runes, but none appear in this Quikscript-only document.

## What we’re rebuilding, and why

The goal is a Quikscript Senior font whose rune shapes and, most importantly, whose **joins** (which pairs join, which don’t, and what each join looks like) are defined by a human-written YAML spec. A program reads the spec and produces a font that matches it.

The rebuild is mainly about the cost of _trusting_ a change, not the difficulty of _making_ one. A good design makes the effects of an edit cheap to see and cheap to verify.

## The load-bearing column: kill the whack-a-mole

One outcome would make the rewrite a failure: **the finished font is still about as unreliable, and still needs a lot of manual searching to _notice_ ugly joins and forbid them.** Most of the cost is in the **noticing**. Forbidding an ugly join once it is found is cheap. _Searching_ the corpus for it is slow.

So the success metric is: **the machine does the noticing, and the human only judges what is shown to them.** The defect detector finds every broken join, and the review app shows every relevant change. The author should never have to search for something that got worse without notice. Every other decision in this document serves this goal. A choice that does not reduce manual noticing is not justified.

## The OpenType ceiling is a hard wall

The product is **a real font that people can use on today’s computers**, with the rendering software they actually have. So **OpenType is a permanent constraint.** If OpenType can’t shape something, the author can’t have it, and it **must not be expressible in the spec.** Every capability, join, veto, extension, stylistic set, and pin in this document is limited to what OpenType (GSUB and GPOS: `calt`, `liga`, `ssXX`, anchors) can produce. Most of what the author wants has turned out to be possible within those limits.

## The stance set’s truth is held jointly by ductus _and_ bitmaps

The stance-list authoring model depends on each rune’s full set of motions. **Two equal sources** define that set, and neither contains the other:

- the **ductus**, which lists _how_ the rune is drawn (the strokes, their order, and the number of distinct motions), and
- the **bitmaps**, the pixels that realize those motions. They are authoritative on their own, and none is derived from another.

A stance set can be called “closed” (the property the authoring model depends on) only if the ductus that lists it is complete. The failure this prevents: you write down four of a glyph’s motions and forget the fifth. The bitmaps are equally authoritative, but the ductus is the list that shows the bitmap set is complete and not missing a fifth stance.

## The deepest principle: discovery, not declaration

This principle underlies all the specifics. **Much of this project is _discovering_ what looks good, what looks bad, and which rules produce good results.** The author is not transcribing a finished design. So the spec must never require a boundary to be drawn correctly _in advance_. Each important classification is **discovered over time and changed in place**, and the tooling should make that change easy:

- **unpinned → pinned:** when the author looks at a pair he never considered, he finds that he cares about it.
- **one-off tiebreak → grouped resolve:** a conflict resolved by hand recurs, and the author turns the pattern into one named rule.
- **ugly-with-a-signature → broken invariant:** a recurring ugliness turns out to have a structural sign, and the author adds it to the machine-checked set.
- **broken → accepted:** a join the detector rejects looks fine, and the author records the exception.

This is a confirmed design decision, not a side effect of an unfinished font. The system is a tool for _finding_ the right rules. Its defaults are permissive _where that is safe_ (the selection level: pairs start unpinned, and more joins are better) and opt-in where they must be (the capability level: nothing joins until a stance declares that it can). Its boundaries can move, and “I couldn’t have known that in advance” is a supported workflow. Read every “default”, “veto”, “pin”, and “forbid” below with this in mind.

## Where the authority for “correct” lives

No single source decides correctness. Correctness has **tiers**, and each tier has a different source. This matters because the verification cost comes from treating all joins the same.

1. **Mandatory joins: the canonical document.** The Quikscript Manual marks near-mandatory joins with `data-expect` attributes. A core goal of this font is to show that OpenType tooling can produce a font that joins **exactly as the Manual does**. For these pairs, correctness is objective and external: the font is right if and only if it matches the Manual.

   **Caveat: the Manual is not self-consistent.** No single consistent rule set reproduces it. The Manual writes some words one way and other words another way, and a single font can match **both** only with **stylistic sets**: some words are written with a set enabled and others without. So the mandatory tier depends on **configuration**. “Matches the Manual” means “matches it under the stylistic-set configuration the Manual uses at that spot”, not under one global default. So stylistic sets are required even for the mandatory tier, not only for taste.

2. **Objective defects: joins that are broken.** Even within the permitted rules, shaping can produce results that are plainly wrong, for example:
   - Two near-vertical runes set immediately adjacent, so the join reads as one thick stroke instead of two runes.
   - A rune drawn in a stance _shaped to join_ its neighbor at a particular height, when the neighbor can’t accept a join at that height. The join reaches for an attachment that does not exist.

   These are not matters of taste. A good design makes them structurally impossible or detects them automatically. The author should never have to find them by eye.

3. **Discretionary joins: taste.** Many joins are _permitted_ by the rules, but the author **disallows** them because they would be awkward to write by hand or look ugly. The author’s judgment decides these. The to-do-list verdicts map onto the tiers: “wrong” is a violated mandatory join or an objective defect; “right” and “fine either way” are discretionary calls that match taste or are acceptable.

The “fine either way” verdict matters: for some pairs, _more than one_ outcome is acceptable. A spec that pins every pair to one exact result would report false failures on acceptable changes. A spec that pins nothing misses real regressions. The rebuild must let the author say how tightly each pair is _pinned_ and how much it is left _free_.

## Unpinned is the default — and it’s discovered, not declared

In ordinary text, most pairs are unpinned. A sequence of four or five characters might have one or two firm requirements from the Manual, and the author does not want to specify the rest.

The author **cannot reliably classify** a pair as unpinned or pinned in advance. A pair stays unpinned until the author looks at a result and decides that he cares. So the spec must not require an up-front verdict for every pair. It must support **incremental pinning**: start permissive, and let the author mark a pair as cared-about when he notices something, recording the verdict then.

This changes the to-do list. Only a few kinds of change should need human attention:

- **Pinned (mandatory) breakage**: never on the to-do list. A pin can occasionally be relaxed, for example when it can be satisfied only by enabling an otherwise unwanted stylistic set for part of it. The author relaxes a pin rarely, and only after an agent has tried at length and failed. It is never the default.
- **Objective defects**: never on the _human’s_ to-do list. They are detected automatically so an agent can fix them. They take more of the author’s time than anything else (see below).
- **A previously blessed discretionary pair that changed**: this is the only legitimate item on the to-do list.

A changed unpinned pair is not an error. It is shown for a quick review (see “Trusting a change”). The author acts only on pairs he already cares about and on defects the machine finds.

## The real job: cleanly express what each rune may and may not do

The author’s main complaint about the current design is that it **does not clearly express what a given rune may and may not do.** Most of the debugging of cases with several permitted outcomes happens here, and fixing it is the rebuild’s central task.

A rune’s join behavior depends largely on **how the rune is physically written**, not on taste. These are structural capabilities.

So each rune, and each stance, has a **join surface**: which entry heights it accepts, which exit heights it offers, and which _combinations_ of the two are legal at once. Stylistic sets can allow combinations that are otherwise not allowed. If the join surface is modeled clearly and accurately, two things follow. The shaper can never select a stance that reaches for an attachment its neighbor can’t provide, so that class of defect becomes impossible by construction. And the free choices are clearly separated from the combinations that are not allowed.

## Contextual preference is a first-class, common pattern

A common case with several permitted outcomes: a stance is **preferred in isolation**, but should give way when another stance improves the surrounding joins. Example: `·It·No.alt` is preferable to plain `·It·No` on its own. **But** if plain `·It·No` improves the wider context, by allowing a baseline join into ·It before it or an x-height join out of ·No after it, then plain `·It·No` should win. The spec must be able to say “prefer X in isolation, but switch to Y when Y gives a better neighbor join”, without special-purpose machinery for each case.

## Defects must be found by the machine, not the eye

Defective pairs take **most** of the author’s debugging time. Detecting them automatically, so an agent or the author can fix them, is a top-priority requirement, about as important as readability. The two named kinds of defect so far:

- **Collision / false stroke:** near-vertical runes set adjacent, so the pair reads as one thick stroke.
- **Reaching join with no acceptor:** a stance shaped to join at a height the neighbor can’t accept.

Both can be derived from accurate capability and geometry data, and neither should require the author to see it.

## The unit of authoring is the written stance (stance-list authoring)

The spec uses **stance-list authoring**, not capability-matrix authoring. A rune is written as a small, **closed, explicitly declared set of stances**: the real motions a hand would draw it with. ·May, for example, can be written counterclockwise or clockwise, and each motion needs its own bitmap to look right. The author wants to state that ·May has _only these N motions_ for being written and joined, and no more.

Two properties are required, and they pull against each other:

- The stance set is **finite and named**: you can read a rune’s complete set of stances and know there are no others.
- The stance set **changes**. As the font is refined to match what a real Quikscript writer would do, stances are added, refined, or removed. “Closed” means _fully listed now_, not _fixed forever_.

The legal join surface (which entry and exit heights, and which combinations, a rune supports) is **derived** from the stance set and shown to the author, not declared separately. The readability of a heights-first view is kept as a _derived display_, while authoring stays based on real written stances.

## Attachment heights

The attachment heights are:

- **baseline**
- **x-height**
- **y=6**, used only for the ·See·Pea and ·Pea·Pea joins (currently, and likely always)
- **top**, for example the ·See·Tea join

## Reaching often requires extension — and extension must be controlled

Matching attachment _heights_ is necessary but not sufficient. To reach an awkward attachment point, a stance’s connecting stroke sometimes has to be **extended** (or, less often, **contracted**). This is a separate capability from which heights a stance offers.

This is also a current source of bugs: an LLM does not reliably extend _exactly_ the strokes that should extend and leave the others alone. The author’s preferred fix is in the workflow as well as the data: the tooling should **ask the author** when an extension or contraction is in question, and not guess. (This applies the project rule to ask when there are several valid choices.) Whether an extension is a stance or a separate adjustment is settled below.

## What a stance is — and the category error behind the accretion

The author’s definition: **a stance belongs in a rune’s stance list if and only if it specifies a bitmap together with everything that is possible with it and how it should join to other things.** A stance fully describes one real motion for writing the rune and all its join capability.

### Where the pressure goes when stances stop carrying it

Split what an override stance does into its parts, each with its proper place:

- **A different written shape** stays a stance, because it has its own bitmap and the definition above requires it to be a stance. But its _triggering context_ must not be part of its identity or name.
- **The same shape, extended to reach** an awkward attachment, is an **extension/contraction**, not a new stance.
- **The binding of a stance to a context** (“when does this stance apply”) and **pure suppression** (“don’t join ·X·Y this way, or at all”, with no shape change) are relational join rules **written on the runes themselves** (see “Locality of reference” below), over the clean stance set. They are not new stances.

## Locality of reference: at most two places

This is a decided, hard constraint. To understand whether and how a pair of runes joins, a reader looks in **at most two places: the left rune (its bitmaps and stances) and the right rune (its bitmaps and stances).** There is **no separate relational file**, because a third place to look breaks locality.

Consequences:

- **Suppression is written on one of the two runes.** “·Way·Thaw must never join” is written on ·Way or on ·Thaw, with a **weak preference for the left rune (·Way)**. That matches how the author thinks, and OpenType also processes text left to right by default.
- A relational rule is a rule a _rune_ owns about its neighbors, not a separate pair object. The set algebra and the conditional-selection language exist so that an _existing_ stance, or the family, can hold these rules, and contextual overrides stop requiring new stances.

## Extension is a parametric adjustment, authored, owned by a stance

For joins, an extension is a **parametric adjustment, not a stance.** ·Jay has _one_ exit. “Extend by 1 toward ·Exam” is a small directive that the build applies to generate the geometry. This keeps the stance set small: there is no `·Jay-exit-extended-1px` stance.

- **Trigger: declared by the author by default.** Extensions and contractions are _declared_. Some could be triggered by a detected need, but the **extension amount** (1px or 2px) is an aesthetic judgment, and the author decides it. The machine may _propose_ an amount.
- **Placement: on a stance, preferably the left one.** Extensions are written on one or more stances, so locality holds: they are on one of the two runes. The author prefers the **left** rune, but the **right** rune is sometimes clearer, and one extension may be **split** across both sides, partly or fully.

### A mis-scoped extension can be a symptom of an under-fleshed stance set

A recurring bug: an extension directive applies to **the wrong set of motions for writing a rune**. It extends the intended stroke _and also_ one that should not change. There are two different causes, and it matters which one applies:

- **Wrong scope**: an author or LLM error in the current YAML. The directive’s target set is wrong, and the fix is to narrow it.
- **Too few stances**: two different motions for drawing the rune are still combined in one stance, so the directive has no precise target. The fix is to **split the stance** into the motions it needs, then aim the directive at the right one.

This is the ductus precondition again. When the stance set does not distinguish enough motions, extension directives have no precise target and spill onto sibling stances. A complete ductus gives every directive an exact target, so an extension cannot accidentally apply to a second stroke.

### The extension amount has a tolerance band, and “don’t join” is a real outcome

An extension amount is **too short** (a _hard_ error: usually still an off-anchor touch, so still broken), **OK** (a _range_ of values), or **longer than needed** (a _lesser_ error: tolerable but flagged). Sometimes **no** extension amount looks right, and the correct fix is **not to join**, which is a suppression. So an off-anchor contact is fixed by one decision: _put the extension in the OK range, or drop the join._

This reconciles asking the author with an automated loop. The loop can stop at **OK**, or tolerably at _longer than needed_, but never at _too short_. The range lets it reach a stable, shippable state without the author choosing exact pixels. The workflow the author wants:

- **Extension amounts are chosen by a fully automated loop** that aims for the OK range. It acts first and is reviewed afterward. It does not stop to ask during the loop.
- **A review app shows every resulting change** for a quick **approve or reject**. The loop runs unattended, and the author reviews _every_ change it makes afterward.

## The readability bar: local completeness, even if the length is crazy-long

The decided definition of clear, easy-to-understand YAML is **local completeness, not minimal size.** Reading one rune’s entry from top to bottom tells you everything the rune does and every join it permits or forbids. Understanding a _pair_ may require **both** runes open at once: one rune per editor pane, two panes. That is what it means for a pair to be described entirely in its two rune files.

Two admissions:

- What this font tries to do has a **large amount of irreducible complexity**, even before OpenType adds more, because its limitations must be worked around at every step. The rebuild does **not** promise short or simple YAML.
- **Long single-rune entries are accepted**, reluctantly, as the least bad option. A long entry is **not** evidence of a design failure.

### So have we just re-accreted in a new costume? No — and here’s the test

Because length is acceptable, the warning sign is not long entries. It is **scatter and mystery**: behavior spread across many context-named sibling stances (`*_after_it_and_vie`) or into a third relational file, and lines whose reason the author has forgotten. A healthy entry, however long, passes two tests: it is **locally complete** (everything the rune does is in it), _and_ **every line is explainable** (the author can say in a sentence why each line exists). A long entry that passes both holds irreducible complexity. A long entry that fails either is made of patches. The rebuild assumes that the same complexity, organized this way, passes both tests.

## Stylistic sets are dual-purpose, user-facing, and they enable joins that are off by default

A stylistic set serves **two different purposes** through the same OpenType `ssXX` mechanism:

- a **cosmetic alternate**, such as the gapped ·Owe of `ss06`, that does not affect joining; and
- a **capability unlock** that enables joins or entry/exit combinations that are _off by default_ because they are awkward but sometimes wanted.

**Audience:** mainly **document authors** writing text in the font, though readers can use any set that exists. So stylistic sets are a shipped, user-facing feature. The font author also uses them while authoring, for example to satisfy an otherwise impossible pin.

**They add to what is declared capable, so what is _allowed_ depends on the configuration.** In the ·Tea case below, a stylistic set does not lift a default veto (whether one can is undecided). It **enables a join that no stance declared by default**, consistent with opt-in capability: nothing joins until something says it can. By default ·Tea does **not** both enter and exit at the baseline, because that would double the stroke back over the rune. With a stylistic set enabled it may, and the Manual does this once.

## The condition vocabulary is closed

A join rule may depend only on a fixed set of context axes, the keys `when:` takes in `engine/schema/rune.schema.json`. The author believes the list is complete after much experimentation, and it is **closed**.

Closing the list serves two goals. A small fixed set is **learnable**, which helps readability. And it makes the **depth bound enforceable**: the language has no way to refer to anything beyond the window. Adding an axis is a considered **language change**, not a quick workaround. This keeps the condition language from growing one patch at a time.

### Dynamic dependence is real, and it’s exactly what the depth bound contains

The neighbor’s stance means its **resolved** stance: the one it takes in context, not the stances it _could_ take. That is a **dynamic result** of the neighbor’s own resolution. So the spec _does_ allow rules that depend on a resolved decision. It must, given cases like ·It and ·Vie exiting at the baseline only sometimes. The **depth bound is what stops that dependence from chaining without limit.**

## Kerning: stance-aware, yet a plain pair table — reconciled by what it’s keyed on

Kerning is **both** a global and a per-pair fact:

- **Global:** the Senior font looks better with _every_ rune kerned one pixel tighter, as one uniform adjustment.
- **Per-pair:** as in most fonts, some pairs need their own kerning on top.

It must also be aware of _resolved stances_, so it is not a static table. ·No·Pea needs no special kerning, but ·No.alt·Pea only looks right two pixels tighter. ·No·Tea needs none, but in ·No.alt·Tea.half·It the ·No.alt and ·Tea.half should sit closer because the ·Tea “isn’t anywhere near the baseline anymore.”

These two facts seem to conflict. Stance-aware kerning seems to need the full rule machinery, yet kerning should stay a table simple enough for a tool to edit.

**The reconciliation: key kerning by _resolved-stance pairs_.** This follows from how OpenType is staged: _all_ substitution (GSUB: `calt`, `liga`, `ssXX`, and the extension substitutions) finishes before _any_ positioning (GPOS: cursive attachment and `kern`) begins. So when kerning runs, every rune has resolved to its final glyph, and the kern lookup sees only that final sequence. A table keyed by post-shaping glyph identities (for example `qsNo.alt qsTea.half`) is therefore both **flat** (a plain two-glyph table that a tool can edit) _and_ **context-aware** (a resolved stance already encodes the context that selected it). Two views of the same point:

- **General:** in **·A·B·C where ·C changes the shape of ·B**, ·B resolves to ·B′ during GSUB, so the kern stage reads the pair `(qsA, qsB′)`. The special kern is keyed on that pair, and kerning never needs to know about ·C.
- **Concrete:** in **·No.alt·Tea.half·It**, ·Tea has _already_ resolved to `.half` because ·It follows, so the flat key `(qsNo.alt, qsTea.half)` holds the tighter spacing without mentioning ·It. (·It is ·C, ·Tea is ·B, and `.half` is the changed shape.)

Context dependence is **handled earlier**, in stance selection. Kerning only reads the resolved pair and needs none of the rule machinery, only resolved-glyph keys. So kerning can stay a flat, reliably editable list of records and still depend on context.

## How the two runes negotiate a join

Both sides have rules about the same join: what each side offers, accepts, or refuses there. The model must reconcile them. These rules belong to the **stances, the individual motions for writing a rune**, not to the rune as a whole. In particular, **no rune ever _requires_ a join**. Only a specific stance may carry a requirement, for a motion that only makes sense when joined. So “the two runes negotiate” means “their selected stances negotiate.” Confirmed rules:

- **Precedence among permitted options is decided case by case.** It is _not_ a fixed “left rune always wins”. Sometimes the follower’s preference should win, and the author is confident that research would find clear cases of this. So the model must not favor the left rune.

### When rules are incomparable (specific along different axes)

Specificity gives a _total_ order only when conditions nest. Two rules can be **incomparable**: ·Way’s rule conditioned on word position and ·Thaw’s on the following rune, with neither contained in the other. The decided handling:

- **Default: don’t guess.** An incomparable conflict is a **hard build error**. The author must record an explicit tiebreak, which becomes a readable, more specific rule on the two runes. The build never resolves such a conflict silently, so a wrong outcome is caught by the machine and not left for the author to see. A fixed axis-priority ordering (a global ranking of which condition axes outrank which) is **rejected as the foundation**, because the author is confident he would never get such an ordering correct and complete.
- **Known risk:** refusing to guess can produce a large number of hand-recorded tiebreaks, and a long rule list is itself hard to read (“there’s just _so much there_”). Without a way to group them, the tiebreaks could become another set of special cases added one patch at a time.
- **The remedy: grouped resolves using set algebra.** The author thinks in terms of **“ill-defined case groups”**: clusters of conflicts that should resolve the same way but whose membership isn’t yet stated precisely. The author can _name_ such a group, define its membership with set **union and subtraction** over stance and context sets, and attach **one** resolution to the group. This replaces many individual tiebreaks with one readable rule. It provides sensible defaults, and it is **group-based, not axis-based**, because a global axis ordering will never be complete. Like pinning, these groups are **discovered incrementally**: start with explicit hand-recorded tiebreaks, and turn a recurring pattern into a named group once it appears. A small, fixed axis-priority default may be added later for a few universal cases, on top of the groups, never beneath them.

## Trusting a change

This is the hardest part. After a change rebuilds the font, the results fall into four levels:

1. **A pin broke.** The build fails, like a failing test. Not a to-do item.
2. **A defect appeared** (collision, capability mismatch). Reported automatically, and must be fixed. Not a judgment call.
3. **A previously pinned pair changed.** Reviewed.
4. **An unpinned pair changed.** **Shown by default**, and reviewed quickly.

### The review workflow: fast, keyboard-driven, opinion-stamping

Level 4 is shown by default, not hidden, because hiding it would lose the _moment of discovery_ when an unpinned pair turns out to matter. The author has had good results with **keyboard-driven web apps that record many opinions quickly**, so the review app is one: every change is shown, and the author marks each with a **verdict from a small, mostly standard vocabulary**. The vocabulary has two requirements:

- Verdicts **can be copied into to-do lists** that drive the next round of agent edits.
- Verdicts eventually **become pinned assertions**, concretely `data-expect` assertions that fix the behavior. Generating the right assertion is easy in simple cases and hard in complicated ones, and the tooling should do as much of it as possible.

So the loop is: change, render everything, record verdicts quickly, and turn the verdicts into a to-do list (for fixing) and new pins (for locking behavior in).

#### This is a real application, not a textarea

The rest of the design depends on the review app. It must let the author judge **moderately large batches, up to hundreds of decisions (not thousands)**, on whether a change, a stance, or a join is good.

The editing tools split by data shape:

- **Flat data** (kerning) is edited in the review app. The browser sends a pair and a number, and the server rewrites only the `kern:` block at the end of a rune file, a flat list of one-line records. This keeps the editing “boringly reliable.”
- **Nested structures** (the rest of the spec) can’t be edited safely that way, and no web app edits them: the author and agents edit them as text.

### Pins assert minimal properties, never snapshots

A decided preference: a pin asserts the **weakest property that captures the intent**, as the existing `data-expect` assertions do. **Brittle tests are to be avoided.** The author does not think of “blessing” an exact rendered result. He thinks of _pinning behavior with the smallest test that still catches what he cares about_. This is why “fine either way” is common and must stay cheap: a snapshot pin would report a failure on every acceptable variation.

### The combinatoric wall — and the separability that could break it

In the hard cases, the thing being pinned is a **pair in context**, and that is where the cost grows fastest. To lock a pair ·X·Y _regardless of its surroundings_, the current setup appears to need a sweep of **two of every symbol before and two after**. The sweep alphabet is the 44 letters plus `space`, the namer dot and the zero-width non-joiner (ZWNJ), 47 symbols, so the sweep is on the order of **47⁴ combinations**. The reason is that a neighbor’s stance can depend on _its_ neighbor, so influence passes along the chain.

The author wants to **provably shrink the test basis**, ideally to `47³ × 2` combinations or fewer. The property that would allow this is **separability of left and right influence**. If a join’s dependence on its left context is provably independent of its dependence on its right context, then sweeping the left fully with a minimal right, and the right fully with a minimal left (two on one side and one on the other, twice), is _sufficient_, and the full left × right product never needs to run. Establishing that bound, and the chain depth that requires the second neighbor, is a **core requirement**: it determines both the testing cost _and_ how far a rule’s conditions may reach.

### Reality check: joint dependence is real, and depth is bounded by what you can afford

Design-imposed separability and the cheap `47³ × 2` basis are a **goal, not a guarantee.** The current position:

- **Approach: aim for locality imposed by the design, and fall back to exhaustive testing.** The author would _like_ the language restricted so that the cheap basis is sufficient by construction. Getting there is “an involved factfinding mission”, and what he wants **may not be possible.** The fallback, which the author accepts, is to **spend CPU on exhaustive testing.**
- **Real joint dependence exists, and it breaks separability.** Example: in ·Utter·Gay·Low·It (“ugly”), the correct ·Gay stance is the one that is joined by ·Utter at the x-height _and_ joins ·Low at the baseline. Each constraint is one-sided (entry from the left, exit to the right), but the **stance is chosen by priority among the _intersection_** of the left-compatible and right-compatible stances. The highest-priority member of an intersection **can’t be computed** from each side’s own highest-priority stance. With a minimal right neighbor, the left sweep would choose a _different, higher-priority_ ·Gay than the two-sided case needs. That is why a context-specific stance like this ·Gay “might be pretty low down on a priority list”: it only wins when both constraints apply together. So simple left/right separability fails wherever contextual priority meets a two-sided constraint.
- **The chain depth is limited by cost, not proven.** Testing two neighbors on each side has found bugs that one on each side missed.

For the rebuild, this means: enforce a **depth bound by construction**, and reject any rule that would reach past the tested window. Then **find separability by region**: run the cheap one-sided sweeps where left and right provably don’t interact, and fall back to the full product only where the dependence is joint, like ·Gay in “ugly”. The build should **flag** which rules require the expensive path, so the cost is visible.

### Whole-word assertions are the cheap, preferred lock where they fit

Many of the Manual’s `data-expect` assertions are word-initial, word-final, or whole-word, which is what whole-word assertions are for. Their advantage is cost: **each needs one render**, while a context-free pair lock needs a large sweep. So whole-word assertions are the natural place for the mandatory tier and for any behavior that can be stated at word scale. The expensive pair-in-context sweep is the fallback when a word-scale assertion can’t capture the intent.

### The corpus is mostly generated nonsense

Most of what is rendered and compared is **generated nonsense**: synthetic character sequences that cover every pair and deeper combinations. This is the separability sweep described above. It must be synthetic because **most of the constraints the author wants to correct never appear in real words.** The Manual’s text and its `data-expect` attributes provide many required constraints, but they are a **minority**: there are far more constraints _outside_ the Manual than in it. Real prose never reaches most of the problem pairs.

Consequences for verification:

- The Manual corpus is the cheap, authoritative **required** subset. The generated corpus is the **exhaustive** bulk that finds the bugs.
- Changes shown by default are therefore mostly _synthetic_ combinations. That is why the review application must handle **hundreds** of decisions in one review session, and why the success metric (the machine notices, the human only judges) depends on that tool.

## Selection is local and explainable — and the real activity is saying no

**Selection is local and explainable.** At each position, the system picks the highest-priority stance whose two-sided constraints can be satisfied given its neighbors, and every choice can be explained in those terms. Global join maximization is possible in theory but **rejected**, because a real Quikscript writer does not plan far ahead either, and won’t restructure a whole word to make it slightly faster to write. The font should follow how a person writes, which is locally. So a locally best choice that leaves a neighbor slightly worse is _accepted_. The system never rearranges a word for a global optimum.

**“More joins are better” is only a weak tiebreaker.** Among otherwise equal options, the one that joins is preferred, but taste overrides it. ·He’s exits leave out ·Owe only because, joined, ·He·Owe “is ugly and kind of awkward to write”, and the author would never write it that way by hand, even though joins are generally preferred.

### Two levels: opt-in capability, then forbidding within it

The work is _not_ all forbidding, and the base is _not_ permissive. There are **two separate levels**, with opposite defaults:

- **Capability is opt-in.** By default, _no rune can join its neighbors anywhere_. A join is possible only where a stance **explicitly declares** it. This is a positive declaration: nothing joins until you say it can.
- **Within declared capability, the work is forbidding.** _Among the pairs that can join_, the weak “more joins are better” preference applies, and most daily authoring is saying “not this one” to declared-capable joins that turn out ugly or broken.

So “the project has a lot of saying no” is true of the **selection layer**, not the **capability layer**. Global optimization is out of scope at both levels. Knowing that a better global assignment existed “might be nice”, but the author doesn’t expect to act on it.

This changes how the spec is judged. Its quality is mainly **how cleanly it lets the author forbid joins** at the pair, context, and group levels, without adding stances. There are two kinds of forbidding, with very different costs:

- **Broken**: collisions, reaching joins with no acceptor, height mismatches. Objective. The machine _should find these_, so this work shrinks toward zero as detection improves.
- **Ugly**: ·He·Owe and similar pairs. A matter of taste, but _not entirely_ beyond machine checks (see below). The remaining cases have no machine signature. The author finds them by eye in the review workflow and is the only judge.

### Broken is an agent loop you are not in

For at least one workable definition of “broken”, **all** broken joins can be detected automatically, at least in theory. The intended result: broken joins are **fixed by an agent that runs `make test` in a loop, possibly many times, not by the human.** The human leaves the broken-join loop entirely: the machine detects, fixes, retests, and repeats until clean.

### What “broken” means — and the line against “ugly”

“Broken” is defined structurally, without taste: **a join whose rendered geometry violates a structural invariant that can be checked from the bitmap and anchor data.**

Two further points define the system’s approach:

- **Broken is rejected by default, and the author can override it.** If a join the detector calls broken looks fine, it can be **accepted** as an explicit, recorded exception.
- **The line between broken and ugly is structure versus taste.** _Broken_ asks “does it connect correctly?” _Ugly_ asks “does it look and feel right?”, even when it connects. So **orientation mismatch (the ·No horizontal-versus-vertical case) is _ugly_, not broken**: the machine only _flags_ it, and the author decides. Keeping broken purely structural is what lets its detection be complete and its fixing automatic.

### Some “ugly” has machine signatures

Some kinds of ugliness have detectable signatures and should be flagged by the machine (and sometimes fixed by it), not left to the eye:

- **Off-anchor contact**: two runes touch at a point that is _not_ their anchor points. This almost always calls for an **extension of one or more pixels** to separate them or to route the contact through a real anchor, “unless something unforeseen comes up.” So a fix can be _proposed_ automatically, but “unless something unforeseen” is where the tooling should **ask** instead of applying it silently (see the extension sections).
- **Orientation mismatch**: some runes join best with **horizontal** strokes and look awkward with **vertical** ones; ·No is the standard example. This generalizes the “two near-verticals read as one thick stroke” defect into a property of each rune.

The second case adds a dimension to the capability model: a stance’s join surface includes not only _where_ it attaches (height) but _how_, meaning the **stroke orientation** it needs at that attachment. The model needs that dimension so the machine can flag orientation mismatch instead of leaving it to taste.
