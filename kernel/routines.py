"""Daily routines from ~/.config/kernel/routines.toml, checked by the daemon.

See routines.example.toml. A routine missed while the machine was off or asleep
runs once when it is next up; a late `say` is dropped instead.
"""
import datetime as dt
import os
import tomllib
from dataclasses import dataclass

from kernel.storage import locked_json

CONFIG_PATH = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "kernel", "routines.toml")
STATE_FILE = "routines.json"  # routine name -> when it was last dealt with
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ACTIONS = ("say", "remind", "run")
SAY_GRACE = dt.timedelta(minutes=30)


@dataclass
class Routine:
    name: str
    at: dt.time
    days: tuple[str, ...]
    action: str
    value: str

    def latest(self, now: dt.datetime) -> dt.datetime:
        """The most recent scheduled time that is not in the future."""
        for back in range(8):
            when = dt.datetime.combine(now.date() - dt.timedelta(days=back), self.at)
            if when <= now and DAYS[when.weekday()] in self.days:
                return when
        raise AssertionError("days is never empty")


def parse(entry: dict) -> Routine:
    unknown = set(entry) - {"name", "at", "days", *ACTIONS}
    if unknown:
        raise ValueError(f"unknown key {', '.join(sorted(unknown))}")
    name = entry.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("needs a name")
    try:
        at = dt.datetime.strptime(entry.get("at", ""), "%H:%M").time()
    except (TypeError, ValueError):
        raise ValueError('`at` must be a quoted 24-hour time such as "08:00"')
    days = entry.get("days", list(DAYS))
    if not isinstance(days, list) or not days or any(d not in DAYS for d in days):
        raise ValueError(f"`days` must be a list drawn from {', '.join(DAYS)}")
    actions = [a for a in ACTIONS if a in entry]
    if len(actions) != 1 or not isinstance(entry[actions[0]], str) or not entry[actions[0]].strip():
        raise ValueError(f"needs exactly one of {', '.join(ACTIONS)}, as text")
    return Routine(name, at, tuple(days), actions[0], entry[actions[0]])


def load() -> tuple[list[Routine], list[str]]:
    """(valid routines, problems). One bad routine doesn't stop the others."""
    try:
        with open(CONFIG_PATH, "rb") as f:
            entries = tomllib.load(f).get("routine", [])
    except FileNotFoundError:
        return [], []
    except (OSError, ValueError) as e:
        return [], [f"can't read {CONFIG_PATH}: {e}"]
    if not isinstance(entries, list):
        return [], ["write each routine under [[routine]]"]
    routines, problems, names = [], [], set()
    for number, entry in enumerate(entries, 1):
        try:
            routine = parse(entry)
            if routine.name in names:
                raise ValueError("name is used twice")
        except ValueError as e:
            problems.append(f"routine {number}: {e}")
            continue
        names.add(routine.name)
        routines.append(routine)
    return routines, problems


def take_due(routines: list[Routine], now: dt.datetime | None = None) -> list[Routine]:
    """Routines to run now, recorded as run before they are returned.

    A routine seen for the first time waits for its next scheduled time.
    """
    if not routines:
        return []
    now = now or dt.datetime.now()
    due = []
    with locked_json(STATE_FILE, {}) as state:
        for r in routines:
            last = state.get(r.name)
            when = r.latest(now)
            if last and dt.datetime.fromisoformat(last) >= when:
                continue
            state[r.name] = now.isoformat()
            if last and not (r.action == "say" and now - when > SAY_GRACE):
                due.append(r)
    return due
