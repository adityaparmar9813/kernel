"""The reminder list: things with no set time that Kernel brings up in conversation.

An item stays until it is marked done. It can be snoozed, and is mentioned at
most once every REMIND_EVERY_HOURS.
"""
import copy
import datetime as dt
import contextlib
import json
import os
import re

from kernel import config
from kernel.storage import STATE_DIR, lock, write_atomic

# The list is a plain text file meant to be edited by hand:
#   - email the landlord
#   - call Mr. Dupur  @snooze 2026-12-18 09:00
# Blank lines and '#' comments are kept. When each item was last mentioned is
# bookkeeping, kept apart in STATE_DIR so the file stays clean.
PATH = os.path.expanduser("~/.config/kernel/reminders.md")
MENTIONED = os.path.join(STATE_DIR, "reminders.mentioned.json")
OLD_JSON = os.path.join(STATE_DIR, "reminders.json")  # earlier format; migrated
HEADER = ["# Kernel reminders: one per line as '- text'.",
          "# Optional snooze: '- text  @snooze YYYY-MM-DD HH:MM'. Edit freely.", ""]
MAX_SPOKEN = 3

_LINE = re.compile(r"^\s*[-*]\s+(?:\[ \]\s+)?(.*?)\s*$")
_SNOOZE = re.compile(r"\s+@snooze\s+(.+)$")


def _parse_line(line: str) -> dict | None:
    m = _LINE.match(line)
    if not m or not m.group(1):
        return None
    text, until = m.group(1), None
    if s := _SNOOZE.search(text):
        text = text[:s.start()].strip()
        with contextlib.suppress(ValueError):
            until = dt.datetime.fromisoformat(s.group(1).strip()).isoformat()
    return {"message": text, "mentioned": None, "snoozed_until": until} if text else None


def _render(item: dict) -> str:
    line = f"- {item['message']}"
    if item["snoozed_until"]:
        line += f"  @snooze {_time(item['snoozed_until']):%Y-%m-%d %H:%M}"
    return line


def _read(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


@contextlib.contextmanager
def _store():
    """Yield the list of items under a lock; changes made to it are saved."""
    with lock("reminders"):
        entries: list = []  # item dicts, and raw strings for other lines
        exists = os.path.exists(PATH)
        if exists:
            with open(PATH) as f:
                for line in f.read().splitlines():
                    entries.append(_parse_line(line) or line)
        else:  # first run: carry over the old JSON list, if any
            entries = [{"snoozed_until": None, **i} for i in _read(OLD_JSON, [])]
        seen = _read(MENTIONED, {})
        items = [e for e in entries if isinstance(e, dict)]
        for i in items:
            i["mentioned"] = i.get("mentioned") or seen.get(i["message"].casefold())
        before = copy.deepcopy(items)
        yield items
        migrating = not exists and os.path.exists(OLD_JSON)
        if items != before or migrating:
            kept = [e for e in entries if not isinstance(e, dict) or any(e is i for i in items)]
            kept += [i for i in items if not any(i is e for e in entries)]
            lines = [e if isinstance(e, str) else _render(e) for e in kept]
            os.makedirs(os.path.dirname(PATH), exist_ok=True)
            write_atomic(PATH, "\n".join((HEADER if not exists else []) + lines) + "\n")
            if migrating:
                os.replace(OLD_JSON, OLD_JSON + ".bak")
        marks = {i["message"].casefold(): i["mentioned"] for i in items if i["mentioned"]}
        if marks != seen:
            write_atomic(MENTIONED, json.dumps(marks, indent=2))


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
