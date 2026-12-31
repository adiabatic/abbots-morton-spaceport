"""The shape of the review server's `GET /kern` answer, which the module docstring of `engine/review/kern_routes.py` states, checked over the answers the tests get and over the one the app's own tests read."""

from __future__ import annotations

import hashlib

from engine.review import kern_changes, kern_routes, kern_writer


def _block_errors(where: str, block: object) -> list[str]:
    """Return every way `block`, the kern block an answer holds at `where`, breaks its shape (`check_values_payload`)."""
    if not (
        isinstance(block, dict)
        and isinstance(block.get("file"), str)
        and isinstance(block.get("text"), str)
        and block.get("sha256") == hashlib.sha256(block["text"].encode()).hexdigest()
        and (block.get("refusal") is None or isinstance(block.get("refusal"), str))
        and isinstance(block.get("records"), list)
    ):
        return [
            f"{where} must hold its file, its block's text and that text's sha256, its refusal or null, and its records"
        ]
    errors: list[str] = []
    for number, record in enumerate(block["records"]):
        sides = record.get("sides") if isinstance(record, dict) else None
        if not (
            isinstance(record, dict)
            and isinstance(record.get("path"), str)
            and isinstance(record.get("by"), int)
            and isinstance(record.get("text"), str)
            and (record.get("why") is None or isinstance(record.get("why"), str))
            and (record.get("line") is None or isinstance(record.get("line"), str))
            and (sides is None or (isinstance(sides, list) and len(sides) == 2))
            and isinstance(record.get("narrow"), bool)
        ):
            errors.append(
                f"{where}.records[{number}] must hold its path, value, text, why, line, sides and narrow"
            )
    return errors


def check_values_payload(payload: object) -> list[str]:
    """Return every way `payload` breaks `GET /kern`'s shape, the module docstring's of engine/review/kern_routes.py; an empty list means it holds. The app's node tests read a fixture this checks (`engine/review/fixtures/kern-values.json`)."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["the payload is not a JSON object"]
    if payload.get("format") != kern_routes.VALUES_FORMAT:
        errors.append(f"format is {payload.get('format')!r}, not {kern_routes.VALUES_FORMAT!r}")
    inventory = payload.get("inventory")
    if not isinstance(inventory, dict) or not isinstance(inventory.get("present"), bool):
        errors.append("inventory must say whether the file is there")
    elif inventory["present"] and not isinstance(inventory.get("stamp"), dict):
        errors.append("a present inventory must carry its stamp")
    tables = payload.get("tables")
    if not isinstance(tables, dict) or tables.get("current") not in (True, False, None):
        errors.append("tables must say whether they are current, or null when unknown")
    pass_holder = payload.get("pass")
    if pass_holder is not None and not isinstance(pass_holder, dict):
        errors.append("pass must be null or name the pass's pid")
    live = payload.get("live")
    if not isinstance(live, dict) or not isinstance(live.get("values"), list):
        errors.append("live must hold its values")
    else:
        for number, value in enumerate(live["values"]):
            if not (
                isinstance(value, dict)
                and isinstance(value.get("lead"), str)
                and isinstance(value.get("follow"), str)
                and isinstance(value.get("by"), int)
                and isinstance(value.get("deciders"), list)
            ):
                errors.append(f"live.values[{number}] must name two sides, a value and its deciders")
        error = live.get("error")
        if error is not None and (not isinstance(error, dict) or not isinstance(error.get("message"), str)):
            errors.append("live.error must be null or carry a message")
    built = payload.get("built")
    if (
        not isinstance(built, dict)
        or not isinstance(built.get("present"), bool)
        or not isinstance(built.get("values"), list)
    ):
        errors.append("built must say whether kern-classes.json is there and hold its values")
    runes = payload.get("runes")
    if not isinstance(runes, dict):
        errors.append("runes must map each rune to its kern block")
    else:
        for name, block in runes.items():
            errors += _block_errors(f"runes.{name}", block)
    groups = payload.get("groups")
    if not isinstance(groups, dict):
        errors.append("groups must map each kern group to its kern block")
    else:
        for name, block in groups.items():
            errors += _block_errors(f"groups.{name}", block)
            members = block.get("members") if isinstance(block, dict) else None
            if not isinstance(members, list) or not all(isinstance(member, str) for member in members):
                errors.append(f"groups.{name} must list its members")
    journal = payload.get("journal")
    if (
        not isinstance(journal, dict)
        or not (journal.get("id") is None or isinstance(journal.get("id"), str))
        or not isinstance(journal.get("seq"), int)
        or not isinstance(journal.get("pending"), int)
        or not isinstance(journal.get("dropped"), list)
    ):
        errors.append("journal must give its id, its last seq, its pending count and its dropped requests")
    apart = payload.get("apart")
    if (
        not isinstance(apart, dict)
        or not isinstance(apart.get("pairs"), list)
        or not all(isinstance(key, str) for key in apart["pairs"])
        or not isinstance(apart.get("stale"), list)
        or not (apart.get("error") is None or isinstance(apart.get("error"), str))
    ):
        errors.append(
            "apart must list the facing pairs marked apart, the stale ones, and why the marks cannot be read or null"
        )
    decided = payload.get("decided")
    if not isinstance(decided, dict) or not all(
        isinstance(decided.get(kind), dict)
        and all(isinstance(key, str) and kern_routes.is_pixels(by) for key, by in decided[kind].items())
        for kind in (kern_writer.FACING, kern_writer.LETTERS)
    ):
        errors.append("decided must map the facing pairs and the letters set by hand to their values")
    tried = payload.get("tried")
    if not isinstance(tried, dict) or not all(
        isinstance(tried.get(kind), dict)
        and all(
            isinstance(key, str)
            and isinstance(tries, list)
            and all(kern_routes.is_pixels(by) for by in tries)
            for key, tries in tried[kind].items()
        )
        for kind in (kern_writer.FACING, kern_writer.LETTERS)
    ):
        errors.append(
            "tried must map the facing pairs and the letters to the other values set on them by hand"
        )
    holds = payload.get("holds")
    if not isinstance(holds, list) or not all(isinstance(key, str) for key in holds):
        errors.append("holds must list the facing pairs a record only keeps where they are")
    feed = payload.get("feed")
    if (
        not isinstance(feed, dict)
        or not isinstance(feed.get("kept"), list)
        or not all(kern_routes.is_kept_answer(entry) for entry in feed["kept"])
        or not isinstance(feed.get("stale"), list)
        or not all(isinstance(key, str) for key in feed["stale"])
        or not (feed.get("error") is None or isinstance(feed.get("error"), str))
    ):
        errors.append(
            "feed must list the kept answers, each with its two sides, its value, the suggested one and its time, the stale ones, and why the answers cannot be read or null"
        )
    accepted = payload.get("accepted")
    if (
        not isinstance(accepted, dict)
        or not isinstance(accepted.get("present"), bool)
        or not (accepted.get("taken_at") is None or isinstance(accepted.get("taken_at"), str))
        or not isinstance(accepted.get("values"), list)
        or not all(
            isinstance(row, list)
            and len(row) == 3
            and isinstance(row[0], str)
            and isinstance(row[1], str)
            and kern_routes.is_pixels(row[2])
            for row in accepted["values"]
        )
        or not (accepted.get("error") is None or isinstance(accepted.get("error"), str))
    ):
        errors.append(
            "accepted must say whether the accepted build is there, when it was taken, its values as two sides and a value each, and why they cannot be read or null"
        )
    approved = payload.get("approved")
    if (
        not isinstance(approved, dict)
        or not isinstance(approved.get("pairs"), list)
        or not all(kern_changes.is_approval(entry) for entry in approved["pairs"])
        or not isinstance(approved.get("stale"), list)
        or not all(isinstance(key, str) for key in approved["stale"])
        or not (approved.get("error") is None or isinstance(approved.get("error"), str))
    ):
        errors.append(
            "approved must list the approved changes, each with its two sides, its value, the accepted one and its time, the stale ones, and why they cannot be read or null"
        )
    return errors
