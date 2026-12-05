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

## General background information

- “Orthodox” is Quikscript-speak for “English written in the Latin script”.
- Quikscript letters, when they’re being referred to as letters, are prefixed with `·`.

## Specific background information

- A letter’s PostScript family name is `qs` and its name without the `·` (·Pea, qsPea), but ·J’ai’s is qsJai and ·-ing’s qsIng; the `codepoint:` of its rune file (`glyph_data/runes/qsPea.yaml`) is its code point.

## Dev servers and the review app

- When the user asks whether everything is ready to verdict, run `make verdict-ready` — never reason it out from the git log. The app’s banner shows the same status.
