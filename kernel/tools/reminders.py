"""Voice tools for the reminder list (see kernel/reminders.py)."""
import datetime as dt

from kernel import reminders as store
from kernel.tools import ToolError, tool
from kernel.tools.timers import clock, parse_at

MATCH = {"match": {"type": "string", "description": "Part of the item's text."},
         "all": {"type": "boolean"}}


def _none_chosen(match: str | None) -> str:
    listed = "; ".join(i["message"] for i in store.items())
    if not listed:
        return "The reminder list is empty."
    problem = f"Nothing matches {match!r}." if match else "Say which one."
    raise ToolError(f"{problem} On the list: {listed}")


@tool("Add to the reminder list: something with NO set time, which Kernel brings up "
      "in later conversations until done. For a time or delay use set_timer.",
      {"message": {"type": "string", "description": "e.g. 'email the landlord'"}},
      ("message",))
def add_reminder(message: str) -> str:
    if not message.strip():
        raise ToolError("Say what to remind about.")
    if store.add(message, heard=True):
        return f"Added '{message}' to the reminder list."
    return f"'{message}' is already on the reminder list."


@tool("List the reminder list: pending things with no set time (timers are separate).")
def list_reminders() -> str:
    items = store.items()
    if not items:
        return "The reminder list is empty."
    store.mark_mentioned([i["message"] for i in items])
    now = dt.datetime.now()
    return "\n".join(
        i["message"] + (f" (snoozed until {clock(i['snoozed_until'])})"
                        if i["snoozed_until"] and i["snoozed_until"] > now else "")
        for i in items)


@tool("Mark reminder list items done, or drop them.", MATCH)
def finish_reminder(match: str | None = None, all: bool = False) -> str:
    done = store.remove(match, all)
    return f"Removed {'; '.join(done)}." if done else _none_chosen(match)


@tool("Snooze reminder list items. Give `days` (1 = until tomorrow), or hours/minutes "
      "from now, or a clock time `at`.",
      {**MATCH,
       "days": {"type": "integer", "minimum": 0},
       "hours": {"type": "integer", "minimum": 0},
       "minutes": {"type": "integer", "minimum": 0},
       "at": {"type": "string",
              "description": "Local time, 24-hour 'HH:MM' or 'YYYY-MM-DD HH:MM'."}})
def snooze_reminder(match: str | None = None, all: bool = False, days: int = 0,
                    hours: int = 0, minutes: int = 0, at: str | None = None) -> str:
    now = dt.datetime.now()
    if at:
        until = parse_at(at)
    elif days:  # from the start of that day
        until = dt.datetime.combine(now.date() + dt.timedelta(days=days), dt.time())
    elif hours or minutes:
        until = now + dt.timedelta(hours=hours, minutes=minutes)
    else:
        raise ToolError("Say how long to snooze for.")
    snoozed = store.snooze(until, match, all)
    if not snoozed:
        return _none_chosen(match)
    when = f"for {days} day{'s' if days > 1 else ''}" if days and not at else f"until {clock(until)}"
    return f"Snoozed {'; '.join(snoozed)} {when}."
