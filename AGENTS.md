# Instructions for agents

- Ask clarifying questions when there are multiple valid ways to do something.
- Never commit without explicit user approval: show the changes and wait for the go-ahead.
- No worktrees in this repository unless explicitly asked.
- Never write a `why:` in `glyph_data/runes/qs*.yaml`: there it is the user's rationale in the user's voice.
- After any glyph or code change, run `make test`; `make test-engine` gates anything under `engine/`.
- Accept review units with `make review-accept ARGS=--apply` only when the user says so.
