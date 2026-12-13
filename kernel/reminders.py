"""The reminder list: things with no set time that Kernel brings up in conversation.

An item stays until it is marked done. It can be snoozed, and is mentioned at
most once every REMIND_EVERY_HOURS.
"""
import datetime as dt

from kernel import config
from kernel.storage import locked_json

FILE = "reminders.json"
MAX_SPOKEN = 3


def _store():
    return locked_json(FILE, [])


def _time(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


def _matches(items: list[dict], match: str | None, all: bool) -> list[dict]:
    """The items meant by `match`; with no match, the only item there is."""
    if all:
        return list(items)
    if match:
        return [i for i in items if match.casefold() in i["message"].casefold()]
    return list(items) if len(items) == 1 else []


def add(message: str, heard: bool = False) -> bool:
    """Add an item; False if it was already listed.

    `heard`: the user has just said it, so don't mention it again right away.
    """
    message = " ".join(message.split()).rstrip(".")[:200]
    mentioned = dt.datetime.now().isoformat() if heard else None
    with _store() as items:
        for item in items:
            if item["message"].casefold() == message.casefold():
                item["mentioned"] = mentioned
                item["snoozed_until"] = None
                return False
        items.append({"message": message, "mentioned": mentioned, "snoozed_until": None})
    return True


def items() -> list[dict]:
    with _store() as stored:
        return [{**i, "snoozed_until": _time(i["snoozed_until"])} for i in stored]


def remove(match: str | None = None, all: bool = False) -> list[str]:
    with _store() as stored:
        chosen = _matches(stored, match, all)
        stored[:] = [i for i in stored if i not in chosen]
    return [i["message"] for i in chosen]


def snooze(until: dt.datetime, match: str | None = None, all: bool = False) -> list[str]:
    with _store() as stored:
        chosen = _matches(stored, match, all)
        for item in chosen:
            item["snoozed_until"] = until.isoformat()
            item["mentioned"] = None  # bring it up as soon as the snooze ends
    return [i["message"] for i in chosen]


def mark_mentioned(messages: list[str]) -> None:
    now = dt.datetime.now().isoformat()
    with _store() as stored:
        for item in stored:
            if item["message"] in messages:
                item["mentioned"] = now


def take_due(now: dt.datetime | None = None) -> tuple[list[str], int]:
    """(messages to mention now, how many more are due); marks the former."""
    now = now or dt.datetime.now()
    gap = dt.timedelta(hours=config.REMIND_EVERY_HOURS)
    with _store() as stored:
        due = [i for i in stored
               if (not i["snoozed_until"] or _time(i["snoozed_until"]) <= now)
               and (not i["mentioned"] or now - _time(i["mentioned"]) >= gap)]
        for item in due[:MAX_SPOKEN]:
            item["mentioned"] = now.isoformat()
    return [i["message"] for i in due[:MAX_SPOKEN]], max(0, len(due) - MAX_SPOKEN)


def sentence(messages: list[str], more: int = 0) -> str:
    text = "Also on your list: " + "; ".join(messages)
    if more:
        text += f"; and {more} more"
    return text + "."
