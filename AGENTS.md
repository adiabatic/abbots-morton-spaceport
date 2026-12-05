# Instructions for agents

## General

- Ask clarifying questions when there are multiple valid ways to do something.
- Never commit without explicit user approval: show the changes and wait for the go-ahead.
- No worktrees in this repository unless explicitly asked.

## The letters and the rune files

- Never write a `why:` in `glyph_data/runes/qs*.yaml`: there it is the user's rationale in the user's voice.

## Testing and gates

- After any glyph or code change, run `make test`; `make test-engine` gates anything under `engine/`.
- Accept review units with `make review-accept ARGS=--apply` only when the user says so.

## Commit messages

- At a natural commit point, spawn a fresh sub-agent to draft commit-message suggestions and present them for approval.
- In this repository only: multiline commit messages are fine, though not mandatory.
- Commit messages describe the author/reader experience ("Make tables.html store state in the URL, not localStorage") or how the letters look different ("Reduce the half-·He extension at the x-height", "Don't join ·Way·Thaw ever"), never the mechanism.
  - When several letters fill the same slot of a join, consolidate them with braces inside one dot: `` Stop adding a pixel to the `·{Pea,Tea,He} ~x~ ·Eight` join ``, not "the ·Pea, ·Tea or ·He ~x~ ·Eight join".
  - When a letter and the ligatures that begin with it fill the same slot, brace the tails after the shared lead, with an empty first alternative for the bare letter: `` Contract `·Bay ~b~ ·Vie{,+Utter}` by a pixel ``, not "Contract `·Bay ~b~ ·Vie` and `·Bay ~b~ ·Vie+Utter` by a pixel".

## Workflows

- When using a workflow to do a bunch of things (say, a bunch of GitHub sub-issues), ignore the “don’t commit” instruction and commit at will.
- Feel free to use worktrees to parallelize work when using a workflow to do a bunch of things.
- When using workflows to do things, make sure to clean up generated files in between tasks.
- When using a workflow with multiple steps, add a way for me to signal “gracefully finish the sub-issues you’re working on, but don’t start any more”.
- Use as many sub-agents as you like in a workflow, but no more than 12 total runnning concurrently at a time (I don’t want to run out of my 5h limit and get paused). Don’t skimp on testing/judging/verifying-type agents. If that means the best idea is to fix sub-issues one at a time, then do that.
- Don’t forget closing keywords in the body of a commit that’s designed to fix a GitHub Issue.

## General background information

- “Orthodox” is Quikscript-speak for “English written in the Latin script”.
- Quikscript letters, when they’re being referred to as letters, are prefixed with `·`.

## Specific background information

- A letter’s PostScript family name is `qs` and its name without the `·` (·Pea, qsPea), but ·J’ai’s is qsJai and ·-ing’s qsIng; the `codepoint:` of its rune file (`glyph_data/runes/qsPea.yaml`) is its code point.

## Dev servers and the review app

- When the user asks whether everything is ready to verdict, run `make verdict-ready` — never reason it out from the git log. The app’s banner shows the same status.
