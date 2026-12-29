# Abbots Morton Spaceport developer guide

## Making it go

```bash
make all
```

`make all` publishes the six fonts into `site/` (`engine/tools/build_fonts.py`): Mono and Junior built from the rune files and the other glyph files, and Senior copied from run_build's build under `engine/out/build/`, which it runs first when that build is stale. Dependencies are managed with `uv` and defined in `pyproject.toml`, and `.python-version` pins the Python minor version, which `uv run` installs where it is missing (a test in `engine/test_fingerprint.py` says why every machine runs the same one). The programs that load the rune files, settle the letters, build the fonts and check them are written in [Blood](https://github.com/anomalyco/blood), so the tree needs Blood besides `uv`, of the version that `engine/package.lock` pins, for the `blood` on the PATH or in `~/.blood/bin`: without it you cannot build a font or run either suite. Blood does not support Intel Macs, so none of that runs on one. Where another version is the default, `blood toolchain install` adds the pinned one beside it. The first command that needs a program compiles it, after downloading the packages the lock pins where the machine lacks them, and so does the first one after an edit to its sources; `make spec-build`, `make kernel-build`, `make sweep-build` and `make build-build` compile one ahead. Blood links them with the system's Clang, which also compiles HarfBuzz into two of them (on macOS from Xcode's command line tools; on Linux the `clang` package, version 16 or later, with the C++ standard library). On Linux the review cycle finds its server with `lsof`. The build, the gates, the cycle and `make fault-kit` run on Linux too; only `make test-slowly` needs macOS.

`make serve` serves `site/` on `http://localhost:7293/` and reloads the open pages when a font changes.

### The Blood programs

The spec loader, the kernel, the sweep binary and the build binary are Blood packages: `engine/spec-blood`, `engine/kernel-blood`, `engine/sweep-blood` and `engine/build-blood`. The programs are built into `engine/blood-target/`, and the module docstring of `engine/tools/blood_build.py` gives the rules.

- **Run `make blood-check` after a change to a package.** It is the packages' own gate, and no cycle gate runs their tests. It ends by building the four programs into `engine/blood-target`, so a local run relinks the binaries the cycle runs, and running the pytest modules that run those programs over readable cases and read what they write through fontTools and HarfBuzz (`PYTEST_MODULES` in `engine/tools/blood_check.py`). After a change that is meant to change no output, run `make blood-compare ARGS=--runs` first: it compiles the programs of `HEAD` and of the work tree, runs both over the test inputs and names every output of those runs that differs, a font by its tables, in minutes. The runs are the compile runs of the case folders under `engine/build-blood/fixtures/compile-runs/`, the compiles of the generated layouts of `engine/fixtures/large_layouts.py`, the runs of glyph-chain, the emission, kern-inventory, explain, probe, check-pins and the spec loader over their Blood tests' fixtures, the read-backs of the whole-font read-back cases and of the fonts compiled otherwise than their sources say (`engine/fixtures/readback_sources.py`), the run of `after-tables` over the mini build of `engine/build-blood/fixtures/mini-build/` (`engine/fixtures/mini_build.py`), the sweep driver's runs over the session build `sweep-mini` of `engine/fixtures/sweep_cases.py`, and the runs of the sweep program's other commands in the case folders of `engine/sweep-blood/fixtures/runs/` with the driver's plans, over session builds of their own and of `engine/fixtures/sweep_corpora.py` (`engine/fixtures/sweep_commands.py`) (`RUN_SOURCES` in `engine/tools/blood_compare.py`, and the comment above it); an output that none of them makes, such as a read-back report of `engine/build-blood/fixtures/readback/` or a passing check-sets report, has no byte check. `ARGS='--runs <commit>'` compares with another commit. When that is in doubt, `make blood-compare ARGS=<commit>`, with a commit that holds the packages as they were, says whether a whole build agrees. No gate runs either, so a byte change that no test states fails nothing until someone runs one. No gate compares a font compiled on one platform with the same font compiled on another either: CI holds the fonts of the compile runs to the facts their runs state on each runner, and `--runs` compares two commits on one machine.
- **A few of the packages' tests hold outputs to goldens** under `engine/build-blood/fixtures/` and `engine/sweep-blood/fixtures/`, and the head of each test file that writes a group says why the group is kept; the other tests state what they check in their source. After a change that is meant to change an output, run `uv run python -m engine.tools.goldens`, with groups' names after it to write only those (`--list` names them), and read the diff: the goldens are the Blood code's own answers, so they say what it writes and not that it is right. It writes nothing when a test that writes goldens fails or does not compile. Whether a case passes or is refused is written by hand, so a change that turns a verdict fails and names the case and where to change it. A golden whose case is gone is deleted from its folder and printed as `removed`; an ordinary test run fails on one. The module's docstring says which expected values are written by hand or by another command.
- **The spec loader's rules are pinned case by case** in `engine/spec-blood/fixtures/cases/`, and the head of `engine/spec-blood/case_tests.blood` says what a case holds: a refusal whole, and of a store that loads only the parts its `case.json` lists in `holds`. After a change that is meant to change an answer, or for a new case, whose folder you make without an `expected.json` (and with a `holds` list where its store loads), run `uv run python -m engine.tools.spec_cases`, with cases' names after it to write only those, and read the diff. To delete a case, delete its folder.
- **A move to another Blood version** changes `engine/package.lock`, and with it the version and the two hashes in `.github/workflows/blood.yml`, and asks for `make blood-check` and `make blood-compare`. `make blood-compare ARGS=0.0.21`, with the old version's number, builds the same sources in `tmp/blood-compare/` with the old version and the new one, both of which have to be installed, and names every file that differs, without touching the current build. If the move also changes the packages, so that the old version doesn't compile them, name the commit before the one that moved the lock instead (`ARGS=<commit>`): the old side then takes that commit's packages. A remake of an accepted snapshot (`make review-snapshot-remake`) needs the version pinned at the commit that accepted it, installed beside the current one, or `cargo` where that commit's programs are Rust crates.
- **`postscript_glyph_names.yaml` is held twice.** After an edit to it, copy its text into `engine/sweep-blood/glyph_names.blood`; until then the build stops with a line that says so.
- **A compile takes few workers** unless `BLOOD_JOBS` and `BLOOD_THREADS` say how many. Leave `BLOOD_THREADS` unset otherwise, since the programs read it too and run on that many threads.

## Where the letters live

- Each Quikscript letter and ligature is a rune file under `glyph_data/runes/`, whose grammar is `engine/schema/rune.schema.json`: its ductus, its stances with their bitmaps and join surfaces, its policy records and its kerning.
- The Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the font metadata and the Latin kerning rules are the other `glyph_data/*.yaml` files, and `postscript_glyph_names.yaml` maps glyph names to code points.
- The variation sequences and the stylistic sets are in the registry, `glyph_data/script.yaml`, the one file in `glyph_data/` that holds no glyphs.
- [doc/glyph-names.md](doc/glyph-names.md) maps each letter's name to its code point and PostScript name, and [doc/abbreviations.md](doc/abbreviations.md) lists the standard Quikscript abbreviations.

### Adding a stylistic set

Declare the set in `glyph_data/script.yaml`, then gate the joins it adds with an `unlocks:` entry on a stance, or a policy record with `feature:`, in the rune files of the letters it changes. The build makes one table, `every-set`, for every combination of the sets, in which each state of a changed letter is a letter of its own. That has two consequences for the records you write:

- A gated record of a letter that the set does not change needs a `right: family:` that names only letters the set does change, and a gated `prefer:` there has to be about the letter's `exit:` alone. The build refuses any other and says what to write.
- The build also reads windows that no text holds, where one letter stands with a set on beside another with it off. Where records conflict only there, or leave a letter no way to join or to stand there, the build leaves the window out and counts it. It stops on either wherever the letters agree on every set. That includes a window whose settled letter on the left is one only another set makes. No text holds it, and the message says so; a gated `resolve:` or `prefer:` can lead to one. Settle it as any other conflict, with a `resolve:` without `feature:` or a narrower `when:`.

Since the table is settled over those letters of their own, two checks hold it to the rune files. The kernel settles every row a text reaches again, over the rune files as written, and stops the build at a row that comes out different (`engine/kernel-blood/resettle.blood`). Each row is settled twice: under a combination of the sets that reaches it with the fewest sets on, and under the one that reaches it and differs from that one in the most sets. The build then proves, apart from the kernel, that each window a text reaches under each combination of the sets has a row that the table's rules answer as the row says, and that the combinations each row, rule and join records are the ones whose texts reach it (`check_set_table` in `engine/build-blood/set_table.blood`).

## Testing

The artifact cycle plans the gates a change needs (`make artifact-cycle ARGS=--dry-run` prints the plan), and a green pass names those outside the cycle that the change still owes. In short: `make test` checks the published fonts, the `data-expect` pins on the site pages among them (`doc/data-expect.md`); `make test-engine` checks the pipeline under `engine/`; and `uv run python -m engine.pipeline.run_build` rebuilds Senior's tables and font after a rune or pipeline edit.

Open `site/index.html` (through `make serve`) to test the fonts interactively.

`make fontspector` checks the six fonts with [Fontspector](https://github.com/fonttools/fontspector), the Rust port of Font Bakery, and prints one line for each check that warns or fails on a font; `make fontspector ARGS='-c rupee'` prints one check's whole message. It is a report and not a gate, so a complaint does not fail it. `engine/tools/fontspector.toml` picks the checks and says how to leave one out once its complaint is settled.

## Reviewing an edit

`make review-cycle` rebuilds what an edit touches, runs the gates, and serves the review app on `http://localhost:7294/`, whose Queue shows what the edit changed against the accepted build; `make review-accept ARGS=--apply` accepts the changes once each has a verdict. The module docstring of `engine/tools/artifact_cycle.py` is the runbook, and `make artifact-cycle` is the same verification without the server, for commit time.

The Queue shows a change through the texts the corpus build tries around each changed letter, and the accept's sweep adds the witnesses it finds for the changes those texts miss. A letter whose own rule is unchanged but which settles differently after a changed letter gets no unit of its own: under each settled configuration the build follows the changes its texts show into the letters after them, one and two symbols at a time, and the Queue's header, the `diff` row of the review server's `/status` and the cycle's `review diff` line say how many such changes no unit shows, with one as an example: "N knock-on changes under ss04 have no unit of their own, such as ·Ah in ·She·It·May·Ah" (`followed` in the manifest; `review_scan.blood`, **Following**, says what the count misses). Following shapes at most a fixed number of texts, `FOLLOW_BUDGET` in `review_scan.blood`, so that an edit that changes many cells costs about a minute more at most; where the budget ends a count, the line says "at least" so many, and it names the configurations the budget ended before they counted any as not counted. They need no verdict and block nothing. A consequence that appears only past the texts it tries around a changed letter, and past those it follows, is seen only where a changed rule's certificate holds it.

The accepted snapshot is read only in the format `SNAPSHOT_FORMAT` in `engine/review/snapshot.py` names. Where the pointer, `engine/review-snapshot.json`, names a snapshot of an older format, no build remakes it, and `make review-snapshot-remake` refuses: build the tree as it stands and take a new snapshot in its place with `make review-accept ARGS='--apply --retake'`, which prints the span it accepts unreviewed.

## Cutting a release

A release is cut from `master`: the tag names one of its commits, and the workflow runs from the tag.

The fonts are built here and GitHub publishes them: the Senior's table build needs more memory than a GitHub-hosted runner has, so `.github/workflows/deploy.yml` builds nothing and publishes the fonts a draft release holds.

Until the next version is chosen, what changed for the fonts' users can go under `### Unreleased`, above every other entry in `FONTLOG.md`.

1. Bump the version with `make bump-minor` or `make bump-major`, which renames `### Unreleased` to `### <version>`, or opens an empty `### <version>` section when there is none.
2. See that the section says what changed for the fonts' users. It becomes the release notes.
3. Commit, with the commit-time gates (`make artifact-cycle`), and push `master`.
4. Run `make all`, so that `site/` holds the six fonts of that commit, and `make test` and `make test-engine` where the cycle has not, then `make draft-release`, a dry run that prints its checks and what it would upload. It refuses while `make test` or `make test-engine` has not passed over that commit, and while `### Unreleased` has text under it, which the release notes would leave out. `make draft-release ARGS=--apply` uploads the six fonts and their manifest, `fonts.json`, to a draft release for `release/<version>`, replacing any draft for that tag; `engine/tools/release_fonts.py`'s module docstring lists what it refuses.
5. Run the two commands it prints, `git tag release/<version> <commit>` and `git push origin release/<version>`. The push runs the workflow, which deploys the site and publishes the draft with the notes it holds: the `FONTLOG.md` section that `make draft-release ARGS=--apply` uploaded, with any edit made to them on GitHub since.

`site/print.pdf`, which `make all` typesets, is not deployed: git ignores it and no page links it.

Running the workflow by hand from the Actions page redeploys the site: the pages of the branch or tag it runs on, with the fonts of the latest published release, or of the release its `tag` input names (`release/12.000` or later). The repository's `github-pages` environment takes a deployment only from `master` and from `release/*` tags.

### Rehearsing the release path

A rehearsal runs the workflow's GitHub steps on the tip of `master` without deploying the site, publishing a release or pushing a tag, so it needs no new version.

1. `make draft-release ARGS='--rehearse --apply'` uploads the six fonts and `fonts.json` through the release's own calls to a draft for `rehearsal/<version>-<commit>`, a tag the workflow's push trigger never matches. Bare `ARGS=--rehearse` is its dry run.
2. Run the command it prints, `gh workflow run deploy.yml --ref <branch> -f rehearse=true -f tag=rehearsal/<version>-<commit>`, and follow the run with `gh run watch`. Once it has passed, re-running its `release` job (`gh run rerun <run-id> --job <job-id>`, with the job's id from `gh run view <run-id> --json jobs`) replaces the zip the first attempt attached, as a rerun after a failed publish does.
3. `make draft-release ARGS='--rehearse --delete --apply'` deletes the rehearsal drafts, each only once it reads back as a draft whose tag starts with `rehearsal/`. Bare `ARGS='--rehearse --delete'` lists them.

The header of `.github/workflows/deploy.yml` says what a rehearsal run proves and what only a tag push exercises.

## Understanding

Really, you ought to ask an LLM set to maximum thinking mode to give you the 10¢ tour. Anything written down here would probably be out of date by the time you read it.
