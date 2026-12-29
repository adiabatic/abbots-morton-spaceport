---
name: expand-or-contract-a-join
description: Lengthen or shorten one already-joining pair by N pixels. Pick one side, write the extend or contract record, probe, and run the gates. Use when the user asks to extend, contract, lengthen, shorten, or add a pixel to a ·X·Y join, or runs /expand-or-contract-a-join.
argument-hint: "[·X·Y] [by N] [baseline|x-height]"
---

This skill makes a pixel change on one pair that already joins. The record goes on a rune under `glyph_data/runes/`. Opening a join that currently breaks is a different task.

`engine/schema/rune.schema.json` (`extendRecord`, `contractRecord`) defines the record shape.

## 1 — identify the pair, height, and amount

- In the pair `·X·Y`, ·X is the left letter and ·Y the right. The height is probably `baseline` or `x-height`; a probe of the pair shows the current junction. The amount defaults to 1.
- Look up the codepoints in `doc/glyph-names.md`. Confirm that both runes already list each other at that height (`toward:` / `from:`).

## 2 — look for an opposing adjustment first, then pick one side

An extend on one side of a junction and a contract on the other both apply; they do not cancel out. Before adding a contract, search **both** runes' `policy.extend` for a record that already covers this pair at this height with the same `feature:` / `self:` / `then:` guards the user scoped (pair-wide means no extra guards). If one exists, reduce that extend by N. Either drop the family from its list (delete the record when the list becomes empty), or, if its `by` is larger than N, lower `by`. Author a new contract only for any amount left over. Do the same in reverse when the user asks to extend and a covering contract already exists.

When adding, use the side the user names ("·Key's foot", "like the other ·Key contractions"). Otherwise:

- **Extend `·X·Y`:** qsX, `exit: <height>`, `when.right` includes qsY.
- **Contract `·X·Y`:** qsY, `entry: <height>`, `when.left` includes qsX.

If that side already has a record at this height with a **different** `by` that covers this pair, move the family out of it and into a record on the same side with the new total. Extra pixels on the other side would not show: when the left letter's exit is already extended, the kernel drops the right letter's entry extension. If the record covers only other families, put the new `by` on the other side of the junction instead.

Do not add `self:` / `then:` / `feature:` guards unless the user scoped the change. When a `bind:` cannot coexist with a cell (its drawing would overwrite an onward exit's connector), keep the unbound amount on a separate record so the extension itself stays pair-wide, and guard only the bound record.

## 3 — probe

`uv run python engine/tools/probe.py E6XX:E6XX E6XX:E6XX …` takes every window in one call. Before the edit, capture the pair and the neighbors that must not change in one invocation, written to a file. After the edit, run the same invocation and diff:

- The pair itself: in the `cells` line, the adjusted cell gains or drops `en-ext-N` / `ex-ext-N` / `en-con-N` / `ex-con-N`, and the `junctions` line is unchanged. When the contraction is made by dropping an extend of N, the cell loses `ex-ext-N` / `en-ext-N` and does not gain a contract token.
- A neighbor that must not change, on each side (a different left into Y, a different right out of X), stays byte-identical to the pre-edit probe.
- If you changed a shared list, probe another family still on it. Its output must not change.

## 4 — gates and commit

Follow just-verdicted-now-what's steps 4–5, which end with the cycle pass, the commit, and telling the user where the landed corpus is served. Step 4's pass builds the review corpus; don't build it by hand.

A new `E-CONTACT` / dangle in `defect_errors` needs a signature in `engine/contact-allow.yaml` in the pattern of that file's existing signatures. Copy the signature whole from `defect_errors`: a fault that a drawing edit can make larger has its size at the end (`:reach2`, `:gap-1`, `:overlap:px4`), so an edit that changes the size of an accepted fault reports it again, and its entry needs the new signature in place of the old one. When a cell variant already has one (the `qsGay.sole.en-y0.en-con-1` dangle from ·No), reuse that signature instead of copying it.

The commit message names the letters and how the join looks (`Contract ·Key ~b~ ·Gay by a pixel`, `Extend ·Gay ~x~ ·J'ai by another pixel`).
