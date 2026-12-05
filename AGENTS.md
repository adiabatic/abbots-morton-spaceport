# Instructions for agents

- Ask clarifying questions when there are multiple valid ways to do something.
- Never commit without explicit user approval: show the changes and wait for the go-ahead.
- No worktrees in this repository unless explicitly asked.
- When creating a GitHub tracking issue with sub-issues, add the sub-issues in the order that suits the set (priority or dependency order, whichever fits) and do not repeat the list in the tracking issue body; the sub-issue list is the list.
- Never write a machine's hostname in code, docs, commit messages, or GitHub issues and pull requests. Name a machine by its model instead ("the M4 Pro Mac mini").
- `tmp/` is scratch and may be wiped between change sets; `var/` (gitignored too) holds what outlives a run: the cycle's build logs and hand-kept archives under `var/keep/`. Anything that must survive a `tmp/` wipe goes under `var/`.
- Never write a `why:` in `glyph_data/runes/qs*.yaml`: there it is the user's rationale in the user's voice.
- After any glyph or code change, run `make test`; `make test-engine` gates anything under `engine/`.
- Accept review units with `make review-accept ARGS=--apply` only when the user says so.

## Performance

- The Python and Rust here run against hard CPU and RAM limits: a routine that holds a little more per unit narrows a fan-out and lengthens every cycle after it. `engine/tools/memory_budget.py` has the width policy.
  - A change that moves a per-unit peak revises the `*_BYTES` constant and the docstring that argues it at the same call site; nothing else checks the widths derived from it.

## Python

- Codex sessions run no Claude Code hook, so there prefix `python` and `python3` with `uv run` yourself, and run `uv` from the repository root (`[tool.uv] cache-dir` in `pyproject.toml` says why).
- `engine/tools/fanouts.py` maps each fan-out width to its constant, its call site, and the environment variable that overrides it — never edit the checked-in values for a one-off run.

## Prose and Markdown style

- Say what you mean: mannered prose substitutes metaphor and flourish for direct statement ("a dial worth turning" for "a parameter worth varying"), makes the reader work harder, and drags in connotations the writer did not choose. When a literal phrase is available, use it.
- Capitalize **Tall**, **Deep**, and **Short** wherever they name the height classes of letters. Lowercase them only in an ordinary, non-class sense.
- Don't hard-wrap comments or docstrings; one long line per paragraph.
- Write joins between letter names in `data-expect` notation and no other: `~b~` for a baseline join, `~x~` for an x-height join, `|` for a break, `+` for a ligature, stance suffixes on the letter (`·It ~b~ ·Day.half`). `doc/data-expect.md` documents the grammar; `parse_expect` in `engine/validation/expect.py` is the authority.
  - When a sentence only means the pair or the junction, say that in prose ("the ·Tea·Utter junction") rather than joining the two names with a bare `~`.
- Always present suggested commit messages and join notation in inline code or fenced code blocks so Markdown preserves every literal character, including tildes.
  - When presenting several candidate commit messages, give each its own fenced block under a second-level heading that holds only its number in parentheses (`## (1)`, `## (2)`, …), numbered straight through every candidate, with no other label. Any comment on a candidate goes after its block.

### Markdown documents

- Sentence case for titles.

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
