# Instructions for agents

- Ask clarifying questions when there are multiple valid ways to do something.
- Never commit without explicit user approval: show the changes and wait for the go-ahead.
- Use a worktree in this repository only when several agents edit files at the same time, in a workflow or not, or when explicitly asked. Work done one piece at a time stays in the main checkout.
- Make a side tree, for a lane of parallel work or a before-and-after check, with `uv run python -m engine.tools.scratch_tree make NAME`, which puts it in memory, and run in it with the environment it prints, as `eval "$(uv run python -m engine.tools.scratch_tree make NAME || echo false)" && ...`, which stops when the helper fails, does not start or is killed; `env NAME` prints it again. Every agent on the machine shares the names, and `make` on a name resets the tree there even while another agent runs in it, so begin NAME with your lane's or task's name. Reuse your own tree by name rather than making a new one, and `drop` it when the work is done. `make` puts the tree at the commit `--at` names (HEAD by default) as the checkout or tree you run it from reads it; on a name that holds a tree it resets that tree, and `drop` removes it; both refuse a tree with uncommitted changes or commits no branch, tag or remote-tracking branch holds unless given `--discard`, which deletes them, and both delete what git ignores in it. A reboot or crash deletes the tree and its uncommitted changes; its commits stay in git, but those no branch, tag or remote-tracking branch holds only until `git gc` prunes the gone tree's entry (`gc.worktreePruneExpire`), so put a branch on any you want to keep. Never point `TMPDIR`, `--basetemp` or `BLOOD_CACHE_DIR` into the checkout.
- When creating a GitHub tracking issue with sub-issues, add the sub-issues in the order that suits the set (priority or dependency order, whichever fits) and do not repeat the list in the tracking issue body; the sub-issue list is the list.
- Never write a machine's hostname in code, docs, commit messages, or GitHub issues and pull requests. Name a machine by its model instead ("the M4 Pro Mac mini").
- `tmp/` is scratch and may be wiped between change sets; `var/` (gitignored too) holds what outlives a run: the cycle's build logs and hand-kept archives under `var/keep/`. Anything that must survive a `tmp/` wipe goes under `var/`.
- Never write a `why:` in `glyph_data/runes/qs*.yaml`, not even by copying in the user's own words: there it is the user's rationale in the user's voice, and only the user types it.
- After any glyph or code change, run `make test`; `make test-engine` gates anything under `engine/` except the Blood packages' own tests (`engine/*-blood/`), which locally only `make blood-check` runs.
- Accept review units with `make review-accept ARGS=--apply` only when the user says so.

## Note-taking

Git holds the history, so a checked-in note earns its place only by recording the live frontier, a durable design fact, or the user’s rationale.

- An in-flight batch keeps at most one progress file, and it stays bounded.
  - It holds only what is parked and why, design overrides, the verification recipe, and the resume commands; commit lists and verification tallies belong to git.
  - Delete it when the batch closes, lifting any surviving forward pointer into a GitHub issue.
- A count in prose names the artifact that reports it, never the number; definitional numbers are not counts.
- When a fact has an executable authority (a validator, a gate’s exempt list, a ledger, a keyboard map), the note names the authority and describes the shape instead of restating it.
- Reconnaissance and evidence dumps are scratch once the decision they informed has landed; keep evidence checked in only for a still-open fork or a live build input.
- `FONTLOG.md` is a log of what changed for the font's users, not a list of rulings: no entry in it constrains a later change, which may reverse what an entry describes.
  - An entry says how its version differs from the release before it, never the history behind that: no recap of what earlier releases did or how they looked (“stays where 17.004 put it”, “in 17.004 the hyphen touched ·Tea”).
- Notes, docstrings, and code comments state what exists, in present tense.
  - No “used to” / “no longer” / “retired” / “now” narration; rewrite the current state in place.
  - The before-and-after belongs in the commit message.

## Kerning

These are the user's preferences, not exact rules. When you can't tell whether a pair looks right, show it to the user and ask.

- Letters look one pixel apart.
- Letters' pixels don't touch, even diagonally, except where the letters join.
- A letter doesn't invade its neighbor's personal space, even where it could go closer without touching.
- Pairs with similar shapes are kerned alike. An exception needs a reason in the shapes: the bottom right of ·Roe is like ·At's, but not ·Ox's.
- Diacritical marks count as part of the letter's shape, wherever they are: above, below or through it. How close the ã of "fã" goes to the f depends on the tilde, and how close a j goes under ą depends on the ogonek. A mark touches nothing it shouldn't, and a letter may move in around one that isn't in its way, as in "naïve".
- When a punctuation mark is between two letters, like the hyphen in "a-b", the gaps on its two sides look the same size, and it touches neither letter. Marks of one family, such as the dashes, usually share a value, but ask before applying one to the whole family.

## Performance

- `doc/parallelism.md` says how to override a fan-out's width for a run and has the coding guidance on speed, working sets and SSD writes.

## Python

- Whatever agent you are, run `python`, `python3` and `pytest` only as `uv run …`, a one-off script or a heredoc included, and install with `uv add` or `uv pip`, never bare `pip`: a bare one runs outside this checkout's uv environment.
  - Claude Code's hook (`.claude/hooks/bare_python.py`) refuses a bare one before it runs, and the root `conftest.py` refuses a pytest session from another interpreter; under any other agent nothing stops a bare `python`.
- Run `uv` from the repository root (`[tool.uv] cache-dir` in `pyproject.toml` says why).

## Prose and Markdown style

- Use American English in code and comments, even though The Manual and other parts of the project are British.
- Say what you mean: mannered prose substitutes metaphor and flourish for direct statement ("a dial worth turning" for "a parameter worth varying"), makes the reader work harder, and drags in connotations the writer did not choose. When a literal phrase is available, use it.
- Capitalize **Tall**, **Deep**, and **Short** wherever they name the height classes of letters. Lowercase them only in an ordinary, non-class sense.
- Don't hard-wrap comments or docstrings; one long line per paragraph.
- Write joins between letter names in `data-expect` notation and no other: `~b~` for a baseline join, `~x~` for an x-height join, `|` for a break, `+` for a ligature, stance suffixes on the letter (`·It ~b~ ·Day.half`). `doc/data-expect.md` documents the grammar; the header comment of `engine/sweep-blood/expect.blood` specifies it, and `Grammar.parse` there implements it and is the authority.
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
- When using workflows to do things, make sure to clean up generated files in between tasks.
- When using a workflow with multiple steps, add a way for me to signal “gracefully finish the sub-issues you’re working on, but don’t start any more”.
- Use as many sub-agents as you like in a workflow, but no more than 12 total runnning concurrently at a time (I don’t want to run out of my 5h limit and get paused). Don’t skimp on testing/judging/verifying-type agents. If that means the best idea is to fix sub-issues one at a time, then do that.
- Don’t forget closing keywords in the body of a commit that’s designed to fix a GitHub Issue.

## General background information

- “Orthodox” is Quikscript-speak for “English written in the Latin script”.
- Quikscript letters, when they’re being referred to as letters, are prefixed with `·`.

## Specific background information

- A letter’s PostScript family name is `qs` and its name without the `·` (·Pea, qsPea), but ·J’ai’s is qsJai and ·-ing’s qsIng; the `codepoint:` of its rune file (`glyph_data/runes/qsPea.yaml`) is its code point.
