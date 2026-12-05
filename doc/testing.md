# Testing

The artifact cycle plans the gates a change needs (`make artifact-cycle ARGS=--dry-run` prints the plan), and a green pass names the gates outside the cycle that the change still owes (`engine/tools/owed_gates.py`). This file holds what neither says.

## Which gate to run

| Change                                  | Gate                                                                                                 |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Markdown alone                          | `make lint`, which `make test` runs first                                                            |
| A change meant to shorten edit-to-READY | `make cycle-timings ARGS='--by-step'`, before and after on matched pass shapes (`doc/perf-check.md`) |
| Periodic, by hand or overnight          | `make test-engine-slow`, `make conform-deep`, `make replay-deep`                                     |

## Ligature outgoing paths

A ligature stance's `outgoing` declaration names policy records and exit unlocks by their index in a list (`policy.prefer[0]`, `surface.unlocks[0]`). Each policy or unlock key of `outgoing.exceptions`, and each key of `outgoing.replacements`, indexes the trailing letter's lists, and each `outgoing.replacements` value indexes the ligature's own policy lists: in `glyph_data/runes/qsTea_qsOy.yaml`'s `{'policy.prefer[0]': 'policy.prefer[0]'}`, the key names ·Oy's first preference and the value names the ligature's first. `glyph_data/runes/qsThey_qsUtter.yaml` carries exception keys into ·Utter's `policy.extend`. An edit that changes a named record's position in its list (inserting or deleting a record ahead of it, or reordering the list) moves the path onto a different record. Loading fails when the path then names nothing applicable. Otherwise the build's ligature-outgoing check reads the same paths: a key that lands on another applicable record can change what the ligature inherits without failing either, and a value that lands on another applicable local record of the same kind changes which record the check substitutes for the excepted one. Update the paths in the same edit that inserts, deletes, or reorders the records: the keys for an edit to the trailing letter's lists, and the replacement values for an edit to the ligature's own policy lists.
