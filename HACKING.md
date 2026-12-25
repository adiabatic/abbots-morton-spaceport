# Abbots Morton Spaceport developer guide

## Making it go

```bash
make all
```

`make all` publishes the six fonts into `site/` (`engine/tools/build_fonts.py`): Mono and Junior built from the rune files and the other glyph files, and Senior copied from run_build's build under `engine/out/build/`, which it runs first when that build is stale. Dependencies are managed with `uv` and defined in `pyproject.toml`, and `.python-version` pins the Python minor version, which `uv run` installs where it is missing (a test in `engine/test_fingerprint.py` says why every machine runs the same one). The programs that load the rune files, settle the letters, build the fonts and check them are written in [Blood](https://github.com/anomalyco/blood), so the tree needs Blood besides `uv`, of the version that `engine/package.lock` pins, for the `blood` on the PATH or in `~/.blood/bin`: without it you cannot build a font or run either suite, unless you run the Rust programs instead (below), as an Intel Mac must, which Blood does not support. Where another version is the default, `blood toolchain install` adds the pinned one beside it. The first command that needs a program compiles it, after downloading the packages the lock pins where the machine lacks them, and so does the first one after an edit to its sources; `make spec-build`, `make kernel-build`, `make sweep-build` and `make build-build` compile one ahead. Blood links them with the system's Clang, which also compiles HarfBuzz into two of them (on macOS from Xcode's command line tools; on Linux the `clang` package, version 16 or later, with the C++ standard library). On Linux the review cycle finds its server with `lsof`. The build, the gates and the cycle run on Linux too, but the write meter and the launchd launcher behind `make fault-kit` and `make memory-series` need macOS, as does `make test-slowly`.

`make serve` serves `site/` on `http://localhost:7293/` and reloads the open pages when a font changes.

### The Blood programs and the Rust ones

The spec loader, the kernel, the sweep binary and the build binary each exist twice: as a Blood package (`engine/*-blood`), which the tools run, and as a Rust crate (`engine/*-rs`) that takes the same command line and writes the same files. The packages are checked against the crates, and where prose names a crate's file for what a program does, the package does the same. Set `AMS_PROGRAMS=rust` in front of any command to have it, and everything it starts, build and run the crates, which needs a Rust toolchain (`cargo`, from [rustup](https://rustup.rs); on Linux also the system's `cc`, Debian's `build-essential`):

```bash
AMS_PROGRAMS=rust uv run python -m engine.pipeline.run_build
AMS_PROGRAMS=rust make test-engine
make blood-compare
```

Without the setting only these need `cargo`: `make blood-compare` without `--against`, the crates' own gates (`make kernel-check`, `make kernel-gate`, `make sweep-check`, `make build-check` and `make spec-check`), and `make review-snapshot-remake`, with the cycle pass that starts with it, for a snapshot accepted at a commit whose own default is Rust.

- **A change to what a program does goes into both.** An edit to a package alone changes the fonts the tools build, and an edit to a crate alone changes only what `AMS_PROGRAMS=rust` runs. Run `make blood-check`, the packages' own gate, which needs no `cargo`, and the edited crate's gate, then `make blood-compare`, which makes a whole build with each language in `tmp/blood-compare/`, one after the other, each with the time and memory of any whole build, and names every file that differs, without touching the current build.
- **The packages' tests hold many outputs to goldens** under `engine/build-blood/fixtures/` and `engine/sweep-blood/fixtures/`. After a change that is meant to change an output, run `uv run python -m engine.tools.goldens`, with groups' names after it to write only those (`--list` names them), and read the diff: the goldens are the Blood code's own answers, so they say what it writes and not that it is right. It writes nothing when a test that writes goldens fails or does not compile. Whether a case passes or is refused is written by hand, so a change that turns a verdict fails and names the case and where to change it. A golden whose case is gone is deleted from its folder and printed as `removed`; an ordinary test run fails on one. The module's docstring says which expected values are written by hand or by another command.
- **The spec loader's rules are pinned case by case** in `engine/spec-blood/fixtures/cases/`, and the head of `engine/spec-blood/case_tests.blood` says what a case holds. After a change that is meant to change an answer, or for a new case, whose folder you make without an `expected.json`, run `uv run python -m engine.tools.spec_cases`, with cases' names after it to write only those, and read the diff. To delete a case, delete its folder and its line in `CASE_NAMES` of `case_tests.blood`. While the crate exists, its tests read a copy of the cases in `engine/spec-rs/tests/cases/`: copy a new or changed case's folder there, or delete the deleted one's, and keep the list of cases in `engine/spec-rs/tests/cases.rs` the same. `engine/test_spec_cases.py` fails while the folders differ.
- **A move to another Blood version** changes `engine/package.lock`, and with it the version and the two hashes in `.github/workflows/blood.yml`, and asks for `make blood-check` and `make blood-compare` too. `make blood-compare ARGS='--against 0.0.21'`, with the old version's number, builds the same sources with the old version and the new one, both of which have to be installed, and names every file that differs. If the move also changes the packages, so that the old version doesn't compile them, name the commit before the one that moved the lock (`--against COMMIT`): the old side then takes that commit's packages. A remake of an accepted snapshot needs the version pinned at the commit that accepted it, installed beside the current one.
- **Nothing made with one language counts as current for the other.** The first command after a switch rebuilds the Senior under `engine/out/build/` and runs its gates again, and `make test` refuses the other language's Senior. `make memory-series`, `make conform-deep` and `make replay-deep` keep a record for each language, `make fault-kit` plants its faults in the language it is run with and keeps each one's controls apart, and `make cycle-timings` and `make job-costs` read the runs of the one they are run with.
- **What goes out to other machines is made with the default.** The accept (`make review-accept ARGS=--apply`), a snapshot taken by hand, the draft release and its rehearsal refuse under `AMS_PROGRAMS=rust`.
- **`postscript_glyph_names.yaml` is held twice.** After an edit to it, copy its text into `engine/sweep-blood/glyph_names.blood`; until then the build stops with a line that says so.
- **A compile takes few workers** unless `BLOOD_JOBS` and `BLOOD_THREADS` say how many. Leave `BLOOD_THREADS` unset otherwise, since the programs read it too and run on that many threads.

The programs are built into `engine/blood-target/`. The module docstring of `engine/tools/programs.py` gives the rules.

## Where the letters live

- Each Quikscript letter and ligature is a rune file under `glyph_data/runes/`, whose grammar is `engine/schema/rune.schema.json`: its ductus, its stances with their bitmaps and join surfaces, its policy records and its kerning.
- The Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the font metadata and the Latin kerning rules are the other `glyph_data/*.yaml` files, and `postscript_glyph_names.yaml` maps glyph names to code points.
- The variation sequences and the stylistic sets are in the registry, `glyph_data/script.yaml`, the one file in `glyph_data/` that holds no glyphs.
- [doc/glyph-names.md](doc/glyph-names.md) maps each letter's name to its code point and PostScript name, and [doc/abbreviations.md](doc/abbreviations.md) lists the standard Quikscript abbreviations.

### Adding a stylistic set

Declare the set in `glyph_data/script.yaml`, then gate the joins it adds with an `unlocks:` entry on a stance, or a policy record with `feature:`, in the rune files of the letters it changes. The build makes one table, `every-set`, for every combination of the sets, in which each state of a changed letter is a letter of its own. That has two consequences for the records you write:

- A gated record of a letter that the set does not change needs a `right: family:` that names only letters the set does change, and a gated `prefer:` there has to be about the letter's `exit:` alone. The build refuses any other and says what to write.
- The build also reads windows that no text holds, where one letter stands with a set on beside another with it off. Where records conflict only there, or leave a letter no way to join or to stand there, the build leaves the window out and counts it. It stops on either wherever the letters agree on every set. That includes a window whose settled letter on the left is one only another set makes. No text holds it, and the message says so; a gated `resolve:` or `prefer:` can lead to one. Settle it as any other conflict, with a `resolve:` without `feature:` or a narrower `when:`.

## Testing

The artifact cycle plans the gates a change needs (`make artifact-cycle ARGS=--dry-run` prints the plan), and a green pass names those outside the cycle that the change still owes. In short: `make test` checks the published fonts, the `data-expect` pins on the site pages among them (`doc/data-expect.md`); `make test-engine` checks the pipeline under `engine/`; and `uv run python -m engine.pipeline.run_build` rebuilds Senior's tables and font after a rune or pipeline edit.

Open `site/index.html` (through `make serve`) to test the fonts interactively.

## Reviewing an edit

`make review-cycle` rebuilds what an edit touches, runs the gates, and serves the review app on `http://localhost:7294/`, whose Queue shows what the edit changed against the accepted build; `make review-accept ARGS=--apply` accepts the changes once each has a verdict. The module docstring of `engine/tools/artifact_cycle.py` is the runbook, and `make artifact-cycle` is the same verification without the server, for commit time.

## Cutting a release

A release is cut from any branch whose commit is on GitHub: the tag names the commit, and the workflow runs from the tag.

The fonts are built here and GitHub publishes them: the Senior's table build needs more memory than a GitHub-hosted runner has, so `.github/workflows/deploy.yml` builds nothing and publishes the fonts a draft release holds.

Until the next version is chosen, what changed for the fonts' users can go under `### Unreleased`, above every other entry in `FONTLOG.md`.

1. Bump the version with `make bump-minor` or `make bump-major`, which renames `### Unreleased` to `### <version>`, or opens an empty `### <version>` section when there is none.
2. See that the section says what changed for the fonts' users. It becomes the release notes.
3. Commit, with the commit-time gates (`make artifact-cycle`), and push the branch.
4. Run `make all`, so that `site/` holds the six fonts of that commit, and `make test` and `make test-engine` where the cycle has not, then `make draft-release`, a dry run that prints its checks and what it would upload. It refuses while `make test` or `make test-engine` has not passed over that commit, and while `### Unreleased` has text under it, which the release notes would leave out. `make draft-release ARGS=--apply` uploads the six fonts and their manifest, `fonts.json`, to a draft release for `release/<version>`, replacing any draft for that tag; `engine/tools/release_fonts.py`'s module docstring lists what it refuses.
5. Run the two commands it prints, `git tag release/<version> <commit>` and `git push origin release/<version>`. The push runs the workflow, which deploys the site and publishes the release with the `FONTLOG.md` section as its notes.
6. Merge the branch into the other one that releases are cut from (a release from `riib` into `master`, one from `master` into `riib`) and push it, before any other change there. The checkouts share the tags, and until that branch's `FONTLOG.md` holds the released entry, `make lint`, `make test` and the Lint workflow fail there and `make bump-minor` refuses.

`site/print.pdf`, which `make all` typesets, is not deployed: git ignores it and no page links it.

Running the workflow by hand from the Actions page redeploys the site: the pages of the branch or tag it runs on, with the fonts of the latest published release, or of the release its `tag` input names (`release/12.000` or later). The repository's `github-pages` environment takes a deployment only from `master` and from `release/*` tags, so after a release from another branch, run it on the release's tag (`gh workflow run deploy.yml --ref release/<version>`), which holds the pages that go with the fonts.

### Rehearsing the release path

A rehearsal runs the workflow's GitHub steps on the tip of the branch you release from without deploying the site, publishing a release or pushing a tag, so it needs no new version.

1. `make draft-release ARGS='--rehearse --apply'` uploads the six fonts and `fonts.json` through the release's own calls to a draft for `rehearsal/<version>-<commit>`, a tag the workflow's push trigger never matches. Bare `ARGS=--rehearse` is its dry run.
2. Run the command it prints, `gh workflow run deploy.yml --ref <branch> -f rehearse=true -f tag=rehearsal/<version>-<commit>`, and follow the run with `gh run watch`. Once it has passed, re-running its `release` job (`gh run rerun <run-id> --job <job-id>`, with the job's id from `gh run view <run-id> --json jobs`) replaces the zip the first attempt attached, as a rerun after a failed publish does.
3. `make draft-release ARGS='--rehearse --delete --apply'` deletes the rehearsal drafts, each only once it reads back as a draft whose tag starts with `rehearsal/`. Bare `ARGS='--rehearse --delete'` lists them.

The header of `.github/workflows/deploy.yml` says what a rehearsal run proves and what only a tag push exercises.

## Understanding

Really, you ought to ask an LLM set to maximum thinking mode to give you the 10¢ tour. Anything written down here would probably be out of date by the time you read it.
