# The guard tables

Commit `d23c0a87`, the last before the rune engine replaced it, holds the old Senior engine's code and data. `demote-oracle.md` describes how its `calt` commits a stance early and repairs it later; this chapter covers the other half, the rules that keep a substitution from firing where a later lookup would undo it, and the checks that policed what those rules missed.

Ahead of a contextual substitution, the old engine writes `ignore sub` rules naming the contexts in which a later lookup is known to strip the join that the substitution is made for, often a wall of them per lookup. The emitter derives most of them from its own plan; the backward-entry guards it cannot derive, so `_PENDING_BK_ENTRY_GUARDS` holds them by hand. Two checks police what the guards miss: the neighbor join filter, a contract on each contextual rule that drops from its context every neighbor the variant does not join, and the leak gate, a sweep of every letter sequence up to three or four letters that compares each non-joining break with the two sides shaped alone and fails on a bad leak outside its checked-in backlog.

## Why it was abandoned

A guard is a prediction that some later lookup will undo a join, and it is only as right as its author's reading of a chain of hundreds of lookups; the hand-written table exists because the emitter could not derive its own guards. The leak investigation found that most visible leaks are emergent: they come from several lookups and a ligature together, with no single rule naming both sides of the break. A per-rule contract such as the neighbor join filter cannot see them, a static scan of the FEA cannot find them without reimplementing the shaper, and no sweep depth is provably complete. So the gate could only freeze a backlog and report what moved, and the leak-fixing loop its definition called for was never built.

## What replaced it

A join that does not happen mid-word is not isolated by definition, and the author ruled that the rune engine has no leak gate; a pin's `|` is where a break that must isolate is asserted.
