# Speed and output readings for a change

A change meant to shorten edit-to-READY or to hold less memory answers three questions: whether it is faster, whether its outputs are the same, and whether the gates still catch what they caught. Each is read here without paired timing, and nothing is written for it but a fingerprint and the fault kit's small-alphabet builds.

## Speed: the live journal

Read `make cycle-timings ARGS='--by-step'` and the phase lines on matched pass shapes before and after the change's commit, on the machine it lands on and within one power mode, and name each side's n. The passes are not paired and their edits differ, so a difference inside the spread of that shape's passes is reported as not separated, never as a speed-up or a slowdown. A change need not be faster; it reports what the journal shows and any trade by name.

## Same output: the fingerprint

`engine/tools/perf_fingerprint.py` takes the reading, and its module docstring is the authority on what each part covers and leaves out. Take one reading of the live tree before the change's first build and one after its landing pass:

```sh
uv run python -P engine/tools/perf_fingerprint.py --root . --out var/keep/perf/<change>-before.json
```

The two readings are equal but for the differences the change names. A verdict made between them shows as a `verdicts` difference.

## The fault kit

`engine/perf/faults.yaml` is the authority on the kit's rows, and the module docstring of `engine/tools/fault_kit.py` on a run.

A row's alphabet is the smallest that keeps its rule shape, so that the fault still takes effect, and passes the unfaulted build, the control. Choose one by running the kit on the row: a row `inert` on its alphabet needs letters the alphabet lacks, and so can one `missed` there, when the fault takes effect but no text its gate checks on that alphabet reaches it. Rows share an alphabet where their letters allow: a row whose smallest alphabet lies inside another row's takes that one, since each alphabet costs a control build whenever the sources move and the extra runes add far less than that to the row's own builds.

For an uncommitted change:

```zsh
{ git diff --name-only HEAD; git ls-files --others --exclude-standard; } > tmp/changed.txt
make fault-kit ARGS='--rows auto --changed tmp/changed.txt --base HEAD --out var/perf/kit-runs/<change>.json --log-dir var/perf/kit-runs/<change>-logs'
```

To re-author a row, apply the old patch's intent by hand in a clone of the tree it should fit, then write `git diff` over the row's patch file.

## What stays under `var/keep/perf/`

The records of the whole-pass checks run before this method, one directory a run, and the fingerprint readings taken for the changes it has read.
