# Abbots Morton Spaceport developer guide

## Making it go

```bash
make all
```

`make all` publishes the six fonts into `site/` (`engine/tools/build_fonts.py`): Mono and Junior built from the rune files and the other glyph files, and Senior copied from run_build's build under `engine/out/build/`, which it runs first when that build is stale. Dependencies are managed with `uv` and defined in `pyproject.toml`, and `.python-version` pins the Python minor version, which `uv run` installs where it is missing (a test in `engine/test_fingerprint.py` says why every machine runs the same one). The Senior's table build runs in the Rust crate under `engine/kernel-rs/`, so the tree needs a Rust toolchain (`cargo`, from [rustup](https://rustup.rs)) besides `uv`: without it you cannot build Senior, settle a window, or run the engine suite. `make kernel-build` builds the crate in release mode, and the pipeline builds it before it first runs it. On Linux cargo also needs the system's C toolchain to link with (`cc`; Debian's `build-essential`), and the review cycle finds its server with `lsof`. The build, the gates and the cycle run on Linux too, but the write meter and the launchd launcher behind `make fault-kit` and `make memory-series` need macOS, as does `make test-slowly`.

`make serve` serves `site/` on `http://localhost:7293/` and reloads the open pages when a font changes.

### Running the Blood programs

The spec loader, the kernel, the sweep binary and the build binary each exist twice: as a Rust crate (`engine/*-rs`), which the tools run by default, and as a Blood package (`engine/*-blood`) that takes the same command line and writes the same files. Set `AMS_PROGRAMS=blood` in front of any command to have it, and everything it starts, build and run the packages:

```bash
AMS_PROGRAMS=blood uv run python -m engine.pipeline.run_build
AMS_PROGRAMS=blood make test-engine
make blood-compare
```

This needs the Blood version that `engine/package.lock` pins, on the PATH or in `~/.blood/bin`. Before the first build, and after a change to that file, run `blood pkg fetch` in `engine/spec-blood` to download the package it pins. The programs are built into `engine/blood-target/` when their sources change, by `make kernel-build`, `make sweep-build` and the like too. A compile takes few workers unless `BLOOD_JOBS` and `BLOOD_THREADS` say how many; leave `BLOOD_THREADS` unset otherwise, since the programs read it too and run on that many threads. After an edit to `postscript_glyph_names.yaml`, copy its text into `engine/sweep-blood/glyph_names.blood`; until then the build stops with a line that says so. Nothing made with one language counts as current for the other, so the first command after a switch rebuilds the Senior under `engine/out/build/` and runs its gates again, and `make test` refuses the other language's Senior. The accept (`make review-accept ARGS=--apply`), a snapshot taken by hand, the draft release and the fault kit refuse to run with the setting on. `make memory-series`, `make conform-deep` and `make replay-deep` keep a record for each language, and `make cycle-timings` and `make job-costs` read the runs of the one they are run with. `make blood-compare` makes a whole build with each language in `tmp/blood-compare/`, one after the other, each with the time and memory of any whole build, and names every file that differs, without touching the current build. The module docstring of `engine/tools/programs.py` gives the rules.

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

The fonts are built here and GitHub publishes them: the Senior's table build needs more memory than a GitHub-hosted runner has, so `.github/workflows/deploy.yml` builds nothing and publishes the fonts a draft release holds.

Until the next version is chosen, what changed for the fonts' users can go under `### Unreleased`, above every other entry in `FONTLOG.md`.

1. Bump the version with `make bump-minor` or `make bump-major`, which renames `### Unreleased` to `### <version>`, or opens an empty `### <version>` section when there is none.
2. See that the section says what changed for the fonts' users. It becomes the release notes.
3. Commit, with the commit-time gates (`make artifact-cycle`), and push `master`.
4. Run `make all`, so that `site/` holds the six fonts of that commit, then `make draft-release`, a dry run that prints its checks and what it would upload. It refuses while `make test` or `make test-engine` has not passed over that commit, and while `### Unreleased` has text under it, which the release notes would leave out. `make draft-release ARGS=--apply` uploads the six fonts and their manifest, `fonts.json`, to a draft release for `release/<version>`, replacing any draft for that tag; `engine/tools/release_fonts.py`'s module docstring lists what it refuses.
5. Run the two commands it prints, `git tag release/<version> <commit>` and `git push origin release/<version>`. The push runs the workflow, which deploys the site and publishes the release with the `FONTLOG.md` section as its notes.

`site/print.pdf`, which `make all` typesets, is not deployed: git ignores it and no page links it.

Running the workflow by hand from the Actions page redeploys the site with the fonts of the latest published release, or of the release its `tag` input names (`release/12.000` or later).

### Rehearsing the release path

A rehearsal runs the workflow's GitHub steps on the tip of `master` without deploying the site, publishing a release or pushing a tag, so it needs no new version.

1. `make draft-release ARGS='--rehearse --apply'` uploads the six fonts and `fonts.json` through the release's own calls to a draft for `rehearsal/<version>-<commit>`, a tag the workflow's push trigger never matches. Bare `ARGS=--rehearse` is its dry run.
2. Run the command it prints, `gh workflow run deploy.yml --ref master -f rehearse=true -f tag=rehearsal/<version>-<commit>`, and follow the run with `gh run watch`. Once it has passed, re-running its `release` job (`gh run rerun <run-id> --job <job-id>`, with the job's id from `gh run view <run-id> --json jobs`) replaces the zip the first attempt attached, as a rerun after a failed publish does.
3. `make draft-release ARGS='--rehearse --delete --apply'` deletes the rehearsal drafts, each only once it reads back as a draft whose tag starts with `rehearsal/`. Bare `ARGS='--rehearse --delete'` lists them.

The header of `.github/workflows/deploy.yml` says what a rehearsal run proves and what only a tag push exercises.

## Understanding

Really, you ought to ask an LLM set to maximum thinking mode to give you the 10¢ tour. Anything written down here would probably be out of date by the time you read it.
