"""Whether a build is asked for the table `every-set`, which is no configuration, in one place: everything its requests carry for it and what its answers must say of it.

`ASKED`, which is `conform.COMBINED_CONFIGS_SWEPT`, turns all of it on together, for a build of the whole settlement set (`asked`): the table build makes, commits, reuses and cleans up the table with the others (`tables`' `every_set`), the gates hold it to its head and walk it (`gates`' `every_set`), the glyph chain reads it after the configurations' tables, and the emission ships it (`chain.emit.ships`). The binary refuses some of these without the others, and with none of them it answers and writes what it does for the configurations alone. `configs` and `settlement_configs` keep naming the configurations.

The answer of a run gives what its second replay kernel held, the one that walks the combinations, as `peaks.combinations` (`COMBINATIONS`), which `run_build_exec` takes from a run that was asked and from no other. The summary of the emission names the table's rules apart from the configurations' (`every_set_rules`), and `summary_taken` holds it to that. `ships_taken` holds an answer to what was asked, in both directions: an answer that says a table was shipped when none was asked for, and one that says nothing when it was, are each refused, so a field left out of a request cannot ship the other kind of font unseen.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from engine.pipeline import conform

TABLE = "every-set"
# The summary's count of the table's rules.
RULES = "every_set_rules"
# The key of a run's `peaks` after `replay`, for the kernel that replays the combinations of the stylistic sets.
COMBINATIONS = "combinations"
# On exactly when the sweeps cover the combinations, by one edit (`conform.COMBINED_CONFIGS_SWEPT`): a font with the table is swept over what the table is for, and a font without it shapes some texts wrongly under a combination.
ASKED = conform.COMBINED_CONFIGS_SWEPT


def asked(configs: Sequence[str]) -> bool:
    """Whether a run over the tables of `configs` is asked for `every-set` too: one over the whole settlement set is, once `ASKED` is on, and a narrower one never, since the table is of the whole set."""
    return ASKED and tuple(configs) == conform.SETTLEMENT_CONFIGS


def tables(configs: Sequence[str]) -> list[str]:
    """The tables such a run makes or reads, in the order its request and its answer name them: the configurations', and `every-set` last."""
    return [*configs, TABLE] if asked(configs) else list(configs)


def field(configs: Sequence[str]) -> dict[str, bool]:
    """What the `tables` and `gates` sections of a request carry for it."""
    return {"every_set": True} if asked(configs) else {}


def emission(configs: Sequence[str]) -> dict[str, str]:
    """What the emission's section of a glyph chain's request carries for it."""
    return {"ships": TABLE} if asked(configs) else {}


def peaks_keys(keys: Sequence[str], peaks: Mapping[str, Any], configs: Sequence[str]) -> tuple[str, ...]:
    """The keys `peaks` of a run over `configs` must have, `keys` being those of a run that was not asked: with `COMBINATIONS` after the replay's when it was asked and `peaks` has it, since a run gives it only once that replay has walked texts and found nothing."""
    if not asked(configs) or COMBINATIONS not in peaks:
        return tuple(keys)
    after = list(keys).index("replay") + 1
    return (*keys[:after], COMBINATIONS, *keys[after:])


def ships_taken(
    answer: dict[str, Any], configs: Sequence[str], refuse: Callable[[str], Exception]
) -> dict[str, Any]:
    """`answer`, of a run over `configs`, without its `ships`, once that says what was asked for. A run that made no font, a red one or one the sources refused, has no `summary` and ships nothing, so its answer names no table whatever was asked. Raises what `refuse` makes of the message for one that does not say so."""
    shipped = answer.get("ships")
    wanted = TABLE if asked(configs) and answer.get("summary") is not None else None
    if shipped != wanted or ("ships" in answer) is not (wanted is not None):
        raise refuse(f"the run was asked to ship {wanted!r} and answered that it shipped {shipped!r}")
    return {key: value for key, value in answer.items() if key != "ships"}


def summary_taken(
    summary: dict[str, Any], configs: Sequence[str], refuse: Callable[[str], Exception]
) -> dict[str, Any]:
    """`counted_apart` of a pipeline summary of a run over `configs`, which gave the table exactly when it is asked for."""
    return counted_apart(summary, asked(configs), refuse)


def counted_apart(summary: dict[str, Any], given: bool, refuse: Callable[[str], Exception]) -> dict[str, Any]:
    """`summary`, a glyph chain's, without its `every_set_rules`, a count that is there exactly when the chain was given the table. Raises what `refuse` makes of the message for one that is not so."""
    rules = summary.get(RULES)
    if (RULES in summary) is not given or (given and (type(rules) is not int or rules < 0)):
        raise refuse(f"the summary's {RULES} is {rules!r}, asked for or not: {given}")
    return {key: value for key, value in summary.items() if key != RULES}
