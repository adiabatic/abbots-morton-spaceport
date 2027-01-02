.PHONY: all build test test-engine test-slowly typecheck print-job serve review-build review-serve review-cycle artifact-cycle verdict-ready review-accept review-snapshot-remake cycle-timings ams blood-compare blood-check conform conform-deep replay-deep resettle-deep status fault-kit prettier draft-release woff2 clean

# The program, which `ams` builds.
AMS := engine/blood-target/ams

# Builds the checkout: the tables, the Senior, Regular and Bold, and the checks of them, under engine/out/build/. It does nothing when nothing has moved since the last green build, makes the font alone over the tables on disk when only runes' `kern:` blocks or the font's non-Quikscript data have, in seconds, and everything otherwise, and says which and why (`ams build`, engine/build-blood/build_command.blood). ARGS take its flags: ARGS=--fresh builds everything, and ARGS=--fresh-tables runs the kernel too where the tables on disk would do. What a whole build costs depends on what it reuses: the table on disk, which its table-reuse record lets it keep while the spec and the code that makes the tables stand, and the string replay's narrowed walk, which an edit to the program widens to every text; `make cycle-timings ARGS='--by-step'` reports what a build costs on each machine, step by step.
build: ams
	$(AMS) build $(ARGS)

# Builds the checkout and publishes the six shipped fonts into site/ under their shipped file names (`ams fonts`, engine/build-blood/family.blood, whose opening comment says what each font reads), then copies Departure Mono beside them and typesets site/print.pdf. Mono and Junior, Regular and Bold, are made from the rune files and the glyph files in a few seconds, and Senior is the copy of the build's.
all: build
	$(AMS) fonts --out=site
	cmp -s reference/DepartureMono-Regular.otf site/DepartureMono-Regular.otf || cp reference/DepartureMono-Regular.otf site/
	cd site && typst compile --font-path . print.typ

# The type check, once per platform the fleet builds on (engine/tools/pyright_gate.py's `PLATFORMS`), whatever the green record says.
typecheck:
	uv run python -m engine.tools.pyright_gate

prettier:
	uv run black -q .

# Checks that every path, section citation, code symbol and make target that prose names resolves, and that every entry of its `UNTRACKED_PATHS` and `EXTERNAL_NAMES` exempt lists exempts something, in a second or two (engine/tools/doc_refs.py, whose module docstring gives the rules), and prints how many references of each kind it checked. `make lint` runs the same check, those two exempt lists included, as its `doc-refs` rule.
.PHONY: doc-refs
doc-refs:
	uv run python -m engine.tools.doc_refs

# Checks the repository-wide text rules over every tracked or untracked-unignored file in a few seconds (engine/tools/repo_lint.py, whose `RULES` lists them); each failure names its fix. `make test` runs it first, even when the suite then skips. A cycle runs it only when gate:make-test runs; otherwise the edit hook in .claude/settings.json checks each file it sees edited, and the lint workflow every push.
.PHONY: lint
lint:
	uv run python -m engine.tools.repo_lint

# Runs the font suite through engine/tools/make_test_gate.py, and pyright with it; each skips when nothing it reads has changed since its last green run (the wrapper's module docstring, engine/tools/pyright_gate.py). FORCE=1 runs both regardless, and the `typecheck` target runs pyright alone. The suite's session first builds the program (`make ams`'s build) and has it publish the six fonts into site/ as `all` does, and checks them there: the data-expect pins, the any-of and contextual regression checks and the engine-neutral tests. It never starts the Senior's build, so it fails, naming the build command, while the build's Senior is stale.
test: lint ams
	AMS_RUN_PYRIGHT=$(if $(FORCE),force,1) uv run python -m engine.tools.make_test_gate $(if $(FORCE),--force)

# Runs the engine suite through engine/tools/engine_gate.py, with pyright beside it, which is what type-checks engine/; the wrapper's module docstring and engine/tools/pyright_gate.py say what each skips. FORCE=1 runs both regardless. On macOS the suite runs with TMPDIR on a 4 GiB RAM disk of its own, so its scratch does not reach the SSD, and a red run's pytest directories are kept in tmp/test-engine-pytest/ (engine/tools/blood_scratch.py); a cycle's gate:engine-contracts does the same and keeps them in tmp/cycle-engine-pytest/.
test-engine: ams
	AMS_RUN_PYRIGHT=$(if $(FORCE),force,1) uv run python -m engine.tools.engine_gate $(if $(FORCE),--force)

.PHONY: fontspector
# Publishes the fonts into site/ as `make test` does, without ever starting the Senior's build, then checks each family with Fontspector (engine/tools/fontspector.py) against the profile in engine/tools/fontspector.toml and prints one line for each check that warns or fails on a font. A complaint does not fail it. ARGS go to Fontspector in place of the one-line form: ARGS='-c rupee' prints one check's whole message, and ARGS='-p monotype -c monotype/unnecessary_tables' runs a check the profile leaves out. The first run downloads the pinned Fontspector release to var/fontspector/. No gate and no cycle runs it.
fontspector: ams
	$(AMS) fonts --out=site
	uv run python -m engine.tools.fontspector $(ARGS)

# macOS only. Runs the font suite on one L2 cluster of the slowest performance level, leaving the other cores free. `taskpolicy -b` runs the process tree at background priority, which the scheduler (not the documented `taskpolicy` contract) confines to one L2 cluster of the slowest performance level. `hw.perflevel0` is the fastest level and each later one is slower, so the slowest is the last, `hw.nperflevels - 1`. On a chip with efficiency cores that level is the efficiency cores; when the level spans several clusters, the tree gets one of them, and the scheduler may move the whole tree to another during a run. So the width is that level's `logicalcpu` divided by its cluster count, which is its `cpusperl2` when the level is made of whole clusters and never more than its `logicalcpu`. The recipe reads no level name and no fixed level index, so the same line holds on chips with two or three performance levels. `-n auto` would return every core the process may run on, because on Darwin it cannot see that confinement, and would oversubscribe the cluster. Memory does not limit this width, so don't derive it from a memory budget.
test-slowly:
	@command -v taskpolicy >/dev/null || { echo 'make test-slowly needs macOS: it confines the suite with taskpolicy and sizes it from sysctl hw.perflevel*.' >&2; exit 1; }
	AMS_RUN_PYRIGHT=1 taskpolicy -b uv run pytest test/ site/ -n $$(l=$$(( $$(sysctl -n hw.nperflevels) - 1 )); c=$$(sysctl -n hw.perflevel$$l.logicalcpu); k=$$(sysctl -n hw.perflevel$$l.cpusperl2); echo $$(( c / ((c + k - 1) / k) ))) --dist worksteal

print-job: all
	lp site/print.pdf

serve:
	uv run python tools/serve.py

# Regenerate the table-diff review corpus under engine/out/review/, the accepted snapshot against engine/out/build. It refuses while the review server listens, because it writes the served corpus in place; `make artifact-cycle` builds beside the served corpus and lands it while the server keeps running.
review-build: ams
	uv run python -m engine.review.build

# Serves the review app, engine/out/review/, on http://localhost:7294/, beside `make serve` on port 7293 (engine/review/serve.py). In the app, `?` lists the keys; the module docstrings under engine/review/ say how it works.
review-serve: ams
	uv run python -m engine.review.serve

# Runs the commit-time artifact cycle: the build, the table-diff corpus build (the accepted snapshot that engine/review-snapshot.json names against engine/out/build), its land, which carries the verdict store onto the new corpus by unit id, and the gates; a green pass ends with a `review diff` line counting the unaccepted changes and the readiness checklist, and unaccepted changes leave it green and READY. Pass flags through ARGS, e.g. make artifact-cycle ARGS='--fresh'. Each heavy stage skips itself when its inputs are unchanged since its last green run: the build, the corpus rebuild, gate:conform, the engine suite (gate:engine-contracts, with its own closure and record), and gate:make-test. A cycle over unchanged inputs therefore takes seconds. ARGS='--fresh' runs everything; ARGS='--force-make-test' forces only gate:make-test. `make review-accept ARGS=--apply` accepts the changes once the review app's Queue has a verdict for each. This target only verifies; `make review-cycle` runs the same pass and then serves the corpus, for the edit-and-review loop. The terminal shows the plan, then a numbered banner per step with its description and surfaced child lines, then the summary table. The full output is kept under var/build-logs/<stamp>-<sha>/ (var/build-logs/latest is the newest run): plan.txt, terminal.log as a byte copy of the terminal, and one log per spawned step. ARGS=--detach starts the pass apart from the shell and returns at once, and a pass started in the foreground of an agent harness's shell refuses before a stage that can run for minutes and gives that command.
artifact-cycle:
	uv run python engine/tools/artifact_cycle.py $(ARGS)

.PHONY: cycle-wait cycle-stop
# Waits for the running pass, detached or not, until it and its land have finished, then prints its closing block (the summary table, the `review diff` line and the readiness checklist) and exits with the pass's status; with no pass running it reports the last one. Under an agent harness it gives up after nine minutes with exit 124 while the pass runs on; ARGS='--timeout N' sets the limit. engine/tools/cycle_control.py's module docstring says how it finds the pass.
cycle-wait:
	uv run python -m engine.tools.cycle_control wait $(ARGS)

# Stops the running pass whole: SIGTERM to its process group, or to it and its descendants when it shares a shell's group, then waits until every one of them and its land have exited, and prints the interrupted pass's closing block.
cycle-stop:
	uv run python -m engine.tools.cycle_control stop $(ARGS)

# Runs the artifact cycle, then serves the corpus. The cycle's land carries the verdict store onto the new corpus by unit id, so no browser import is needed. A failed cycle starts no server.
# A review server started from this checkout keeps running through every pass: the pass builds beside the served corpus and lands the corpus and the store together, and the open tabs move onto them by themselves. The cycle restarts a server running older code on the working tree's code. --recipe-serves tells the cycle that this recipe serves the corpus after the pass, so the readiness checklist the cycle prints leaves the server row to the lines below. The serve step below binds the port only when nothing already holds it. When a server for another checkout holds it, the recipe names that checkout (`python -m engine.tools.review_server`) instead of saying the server kept running, and exits non-zero unless SERVE=0, because this checkout's corpus is not served.
# SERVE=0 runs the same cycle and prints the start command instead of serving when no server is up, so the target exits. Without SERVE the recipe serves in the foreground and never exits, so it refuses before its pass when an agent harness, or any caller with no terminal on standard input, runs it (`serve_refusal` in engine/tools/cycle_control.py); any other value, such as SERVE=fg, serves in the foreground for every caller. A server that was already up is still up. Either way, var/build-logs/latest/ holds the plan, a byte copy of the terminal, and one log per step, so a caller that did not watch the terminal can read the run afterward.
# SERVE=bg exits and leaves the server running. The server module has no daemon flag, so the recipe detaches it with nohup (log in tmp/review-serve.log), and it outlives the shell that started it, including an agent harness's shell, which is killed after each command. The recipe waits up to 30 s for the port to answer before it returns, so the server row of the readiness checklist, which the cycle leaves to this recipe, is already true when it returns. Stop it the way the cycle does, with pkill -f 'engine\.review\.serve'.
review-cycle:
	@uv run python -m engine.tools.cycle_control serve-guard '$(SERVE)'
	uv run python engine/tools/artifact_cycle.py --recipe-serves $(ARGS)
	@if lsof -ti tcp:7294 -sTCP:LISTEN >/dev/null 2>&1; then \
		other=$$(uv run python -m engine.tools.review_server) || exit 1; \
		if [ -n "$$other" ]; then \
			printf '\nA review server for another checkout (%s) holds port 7294, so this checkout'\''s corpus is not served. Stop that server, then:\n    make review-serve\n' "$$other"; \
			[ "$(SERVE)" = "0" ] || exit 1; \
		else \
			printf '\nThe review server kept running through this pass, so the open review tab kept working.\n'; \
		fi; \
	elif [ "$(SERVE)" = "0" ]; then \
		printf '\nThe review server was left stopped (SERVE=0). To look at the letters:\n    make review-serve\n'; \
	elif [ "$(SERVE)" = "bg" ]; then \
		mkdir -p tmp; \
		nohup uv run python -m engine.review.serve < /dev/null > tmp/review-serve.log 2>&1 & \
		waited=0; \
		while [ $$waited -lt 30 ] && ! lsof -ti tcp:7294 -sTCP:LISTEN >/dev/null 2>&1; do \
			sleep 1; \
			waited=$$((waited + 1)); \
		done; \
		if lsof -ti tcp:7294 -sTCP:LISTEN >/dev/null 2>&1; then \
			printf '\nThe review server is up in the background on http://localhost:7294/ (log: tmp/review-serve.log).\nTo stop it:\n    pkill -f '\''engine\\.review\\.serve'\''\n'; \
		else \
			printf '\nThe review server did not answer on port 7294 within 30s. See tmp/review-serve.log.\n'; \
			exit 1; \
		fi; \
	else \
		uv run python -m engine.review.serve; \
	fi

# Answers whether the corpus is ready to verdict: corpus freshness, gate status, the snapshot the pointer names, verdict-store alignment, blanks left, the unaccepted changes since the snapshot (a row that never fails), and the server. Exits 0 when ready. A green artifact cycle ends by printing the same checklist (without the server row under `make review-cycle`, and with a server that is not listening as a warning that leaves it READY under any other cycle), so this target is for asking the question on its own.
verdict-ready:
	uv run python -m engine.tools.verdict_ready $(ARGS)

# Accepts a table-diff corpus's changes once every human unit in the review app's Queue is accepted: runs the accept's sweep (engine/review/accept_sweep.py), takes a snapshot of engine/out/build under var/keep/review-snapshot/, points the tracked engine/review-snapshot.json at it, which goes into the commit with the edit it accepts, and empties the verdict store, keeping the store as found under var/keep/review-accept/. It runs beside a listening review server. Bare `make review-accept` is a dry run that prints every refusal and what ARGS=--apply would write, and writes nothing but the sweep's record; ARGS='--apply --retake' skips the sweep and the verdict, readiness and corpus refusals, for a snapshot-format bump or a snapshot no build remakes. engine/review/accept.py's module docstring gives the refusals and the order of the writes.
review-accept:
	uv run python -m engine.review.accept $(ARGS)

# Installs the snapshot engine/review-snapshot.json names on a machine without it, as a cycle pass does by itself when no build of its own gives that snapshot, from a build of the commit that last changed the pointer, with the program that commit's own packages make: `git archive` of that commit into var/cycle/snapshot-remake/, that tree's own whole build and snapshot, holding the pass lock, and never beside a gate, since the whole table build runs. ARGS takes --rev and --home; engine/review/accept.py's module docstring gives the rest.
review-snapshot-remake:
	uv run python -m engine.review.accept remake $(ARGS)

# Reports what the cycle's steps and the checks cost on this machine and how the checks came out, from the journal engine/tools/cycle_timings.py describes; ARGS takes that tool's flags, and ARGS=--help lists them.
cycle-timings:
	uv run python -m engine.tools.cycle_timings $(ARGS)

# Compiles `ams`, the one program the tools here run (engine/ams-blood/main.blood lists its commands), from the Blood packages under engine/, unless the one on disk is what they make, with the compiler's output on the terminal (engine/bootstrap.sh, whose opening comment says what it needs and what it downloads). It can run beside a suite or a pass: the program is put in place whole, by a renaming. What runs the program from Python compiles it on the way, so this target is for compiling it ahead.
ams:
	engine/bootstrap.sh

.PHONY: explain probe scratch-build
# Settles sequences under one combination of the stylistic sets and prints, for each position, the candidate table, every elimination with the file and record that caused it, and the ranking stage that chose the winner: ARGS='E665:E670:E665 --features ss03'. ARGS=--help says what a sequence may be, and the head of engine/build-blood/explain.blood describes the report.
explain: ams
	@$(AMS) explain $(ARGS)

# Prints each window's settled cells and the junctions between them in every settlement configuration, or under any one combination of the stylistic sets, from the rune files as they stand: ARGS='E653:E666:E652 E652:E67A', with `--features ss03,ss07` for one combination. Each window's block is what it prints when probed alone. ARGS=--help gives the arguments, and the head of engine/build-blood/probe.blood describes the output. AMS_RUNES narrows the alphabet it settles over.
probe: ams
	@$(AMS) probe $(ARGS)

# Builds the font from the rune files in another folder, with every stage and gate of a build, so that candidate policy records can be tested without touching glyph_data/runes/ or the build under engine/out/build/: RUNES=tmp/candidates OUT=tmp/candidate-build. The tables, both Senior fonts and the summaries go to OUT, which it makes and which may be neither engine/out/build nor a folder under it, and nothing vouches for them. It ends by the first thing that kept the build from passing, which may be a pin of the Manual's that the candidates change; `defect_errors` in OUT/pipeline_summary.json lists every defect the gate found. AMS_RUNES narrows the alphabet.
scratch-build: ams
	@$(if $(and $(RUNES),$(OUT)),,echo "usage: make scratch-build RUNES=<runes folder> OUT=<out folder>" >&2; exit 2;) $(AMS) build --rune-files='$(RUNES)' --directory='$(OUT)' $(if $(AMS_RUNES),--runes='$(AMS_RUNES)')

# Makes a whole build of the current sources with the Blood version ARGS names and another with the one engine/package.lock pins, one after the other, into tmp/blood-compare/, and names every file that differs between them (engine/tools/blood_compare.py, whose module docstring gives the exit statuses). ARGS=0.0.21 takes a version, which has to be installed too: run it when the lock moves to another version. ARGS=<commit> takes that commit's Blood packages with the version its own lock pins, for packages that only one of the versions compiles, where it names the commit before the one that moved the lock, and for a change to the packages that is meant to change no output. ARGS=--runs, or ARGS='--runs <version|commit>' (HEAD when it names none), makes the program twice in the same way and runs both over the test inputs in place of two whole builds, in minutes, and names every output of those runs that differs, a font by the tables that differ; the comment above `RUN_SOURCES` in blood_compare.py says which runs they are, and an output no run makes has no byte check. It leaves the current build under engine/out/ alone.
blood-compare:
	uv run python -m engine.tools.blood_compare $(ARGS)

# The Blood packages' gate (engine/tools/blood_check.py): `blood check`, `blood lint`, whose warnings it counts by rule and does not fail on (only a lint error fails it), every test of the packages under engine/, a compile of the program into engine/blood-target, where the cycle runs it, and then the pytest modules that run it over readable cases (`PYTEST_MODULES` in engine/tools/blood_check.py). It runs `blood` through engine/bootstrap.sh, which says what it needs and downloads, with two workers unless BLOOD_JOBS and BLOOD_THREADS state numbers. On macOS it runs every step with TMPDIR on a 1 GiB RAM disk of its own, so the tests' scratch does not reach the SSD (a BLOOD_JOBS far above two can fill it), and keeps a failed pytest step's directories in tmp/blood-check-pytest/ (engine/tools/blood_scratch.py). Run it around any change to the packages; no cycle gate runs their own tests.
blood-check:
	uv run python -m engine.tools.blood_check

# Sweeps the font under engine/out/build against settlement, as the artifact cycle's gate:conform does: every text of up to four letters, shaped with HarfBuzz. ARGS=--if-due sweeps only where its record no longer stands, and ARGS='--jobs N' states how many units run at once. engine/build-blood/conform_command.blood says what the sweep records and how it ends, for this target and the next.
conform: ams
	$(AMS) conform $(ARGS)

# The deep form of gate:conform: the font-vs-settle sweep at maximum length 5 or more, run by hand or overnight. ARGS='--max-length 6' goes deeper, ARGS='--status' asks whether it is due, ARGS='--targeted' shapes instead the texts the settle:bk1-la4 rules give (ARGS='--targeted --status' asks whether that is due), and ARGS='--jobs N' states a width, for debugging. engine/build-blood/conform_plan.blood says which texts it shapes, and engine/build-blood/sweep_records.blood which records it keeps and refreshes.
conform-deep: ams
	$(AMS) conform --deep $(ARGS)

# The cheaper form of the deep sweep: the kernel's string replay at one letter past the build's maximum length, over the texts that name the runes whose content changed since the last recorded walk. ARGS='--families qsPea,qsTea' names the runes, whose readers it adds, ARGS='--all' walks every text, ARGS='--max-length 6' goes deeper, ARGS='--status' asks whether it is due, and ARGS='--threads N' states how many units walk at once. engine/build-blood/replay_command.blood says which texts a walk covers, what its record holds, and why it is not a cycle gate.
replay-deep: ams
	$(AMS) replay $(ARGS)

# The slower form of the table build's re-settle, run by hand before a release: it makes the table in memory from the rune files as they stand, as a build does up to its re-settle, and settles every row some text reaches under every combination of the stylistic sets that reaches it, and then each row under one of those combinations with every letter and boundary in each slot it leaves unread before its first boundary, one slot at a time. It reads no table on disk and writes none. ARGS='--threads N' states how many threads settle rows, and ARGS=--status asks whether it is due. Each part tells its progress on standard error. A run takes many times as long as a table build, and `make cycle-timings ARGS=--by-step` reports what one costs on each machine, its time and its peak memory, from the journal line each run files as `resettle-deep`. engine/build-blood/resettle_command.blood says what it records and when it records nothing, and engine/kernel-blood/resettle_deep.blood what each part tries and what it leaves out. `make status` and the artifact cycle's summary say whether it is due, and a release does not refuse without it.
resettle-deep: ams
	$(AMS) resettle $(ARGS)

# Says what `make build` would do, whether the Senior on disk is what the sources make, and where the conformance sweep, the two deep sweeps, the deep replay and the deep re-settle stand, without running any, and ARGS=--json as JSON (engine/build-blood/status_command.blood).
status: ams
	@$(AMS) status $(ARGS)

# Runs the fault kit (engine/tools/fault_kit.py) as a one-shot job of its own (engine/tools/job_launch.py), a launchd job on macOS and a systemd user service on Linux, under its meter gate, following its log in tmp/fault-kit.log and exiting with its status; ARGS takes the kit's flags, and ARGS=--help lists them. The job runs the venv's interpreter, which the `uv run` that starts the launcher has synced, rather than `uv run`, so that the kit is the job's own process: the kit refuses unless the write meter's first reading is in the own basis, and under `uv run` the process that holds the job's sleep assertion (the child `caffeinate` forks, or on Linux the inhibitor the job's shell starts) would be uv's other child, outside the kit's tree. The kit's module docstring describes the gate. A run of every row, `make fault-kit ARGS='--rows all --out tmp/fault-kit.json --log-dir tmp/fault-kit-logs'`, fits under the kit's cap. One that reaches the watermark, as a first run in a checkout may, stops with exit 3 and prints the rows it did not finish as a `--rows` list; run those next with their own --out and --log-dir, and the controls the first run kept are reused.
fault-kit:
	uv run python -m engine.tools.job_launch --kind fault-kit --log tmp/fault-kit.log -- .venv/bin/python -m engine.tools.fault_kit $(ARGS)

# Bumps the font's version, the first step of a release (HACKING.md § Cutting a release): bump-minor takes 17.007 to 17.008 and bump-major takes it to 18.000, in glyph_data/metadata.yaml, pyproject.toml and uv.lock, and either renames FONTLOG.md's `### Unreleased` heading to `### <version>`, or opens an empty entry under that heading when there is none. It refuses, writing nothing, while the version has no release tag, since the bump would skip it; engine/tools/bump_version.py's module docstring gives every refusal and the --check that holds the files to one version.
.PHONY: bump-minor bump-major
bump-minor:
	uv run python -m engine.tools.bump_version minor

bump-major:
	uv run python -m engine.tools.bump_version major

# Uploads the six fonts in site/ and a manifest of them (fonts.json) to a draft GitHub release for the tag release/<version>, the version glyph_data/metadata.yaml gives; pushing that tag then runs .github/workflows/deploy.yml, which checks the fonts against the manifest, deploys the site and publishes the draft (HACKING.md § Cutting a release). It never builds, tags or pushes. Bare `make draft-release` is a dry run that prints every check, every refusal and what ARGS=--apply would do, and writes nothing. ARGS=--rehearse uploads to a rehearsal draft that no push publishes, relaxing the refusals that only protect a release (HACKING.md § Rehearsing the release path), and ARGS='--rehearse --delete' deletes the rehearsal drafts; without --apply, each form is a dry run. engine/tools/release_fonts.py's module docstring gives the checks and the refusals.
draft-release:
	uv run python -m engine.tools.release_fonts $(ARGS)

# Compresses the built OTFs in site/ into WOFF2 files beside them, in parallel, one per usable core. On Linux `nproc` counts the cores in the affinity mask, or gives OMP_NUM_THREADS in their place when it is set, and no more than OMP_THREAD_LIMIT when that is set; macOS has no `nproc` and no affinity mask, and `sysctl` counts its cores.
woff2: all
	find site -maxdepth 1 -name '*.otf' -print0 | xargs -0 -n1 -P "$$(nproc 2>/dev/null || sysctl -n hw.logicalcpu)" woff2_compress

# Deletes what `make all` and `make woff2` publish into site/ (the six fonts, the Departure Mono copy, the WOFF2 files and print.pdf), the Python bytecode outside .uv-cache/ and .venv/, pytest's cache, and the .ruff_cache/ that a ruff run outside this project's tooling leaves. It keeps the pinned HarfBuzz source (engine/harfbuzz/), and the program `ams` (engine/blood-target/), without which the next build compiles it again. Leaves engine/out/ in place.
clean:
	find . -type d -name __pycache__ -not -path './.uv-cache/*' -not -path './.venv/*' -exec rm -rf {} +
	find . -type f \( -name '*.pyc' -o -name '*.pyo' \) -not -path './.uv-cache/*' -not -path './.venv/*' -delete
	rm -rf .pytest_cache .ruff_cache
	rm -f site/AbbotsMortonSpaceport*.otf site/DepartureMono-Regular.otf site/*.woff2 site/print.pdf
