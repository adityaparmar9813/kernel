"""Timers and reminders as transient systemd --user timers.

They outlive the Claude session (and the daemon), so "remind me in 20 minutes"
works after the conversation ends. Each fires `python -m kernel.tools.timers
fire <message>`, which shows a notification and has the daemon speak it (so it
is never heard by Kernel's own mic), or speaks it itself if there is no daemon. Wall-clock
(OnCalendar) times are used even for durations, so time spent suspended still
counts. Transient units do not survive a reboot.

The message travels base64-encoded: systemd-run expands $VARS in arguments.
"""
import base64
import datetime as dt
import json
import os
import secrets
import subprocess
import sys

from kernel import trigger
from kernel.tools import ToolError, run, tool

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PREFIX = "kernel-timer-"
MAX_AHEAD = dt.timedelta(days=7)


def systemctl(*args: str) -> str:
    return run(["systemctl", "--user", *args])


# ---- speaking times -------------------------------------------------------
def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def until(when: dt.datetime) -> str:
    secs = max(0, round((when - dt.datetime.now()).total_seconds()))
    if secs < 60:
        return plural(secs, "second")
    mins, s = divmod(secs, 60)
    if mins < 60:
        return plural(mins, "minute") + (f" {plural(s, 'second')}" if s and mins < 5 else "")
    hours, mins = divmod(mins, 60)
    return plural(hours, "hour") + (f" {plural(mins, 'minute')}" if mins else "")


def clock(when: dt.datetime) -> str:
    t = when.strftime("%-I:%M %p")
    days = (when.date() - dt.date.today()).days
    if days == 0:
        return t
    return f"tomorrow at {t}" if days == 1 else f"{when:%A} at {t}"


def parse_at(at: str) -> dt.datetime:
    now = dt.datetime.now()
    text = at.strip().upper()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            pass
    for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            t = dt.datetime.strptime(text, fmt).time()
        except ValueError:
            continue
        when = dt.datetime.combine(now.date(), t)
        return when if when > now else when + dt.timedelta(days=1)
    raise ToolError(f"Could not read time {at!r}; use 24-hour HH:MM or YYYY-MM-DD HH:MM.")


# ---- active timers --------------------------------------------------------
def active_timers() -> list[dict]:
    """[{unit, message, when}] soonest first."""
    listed = json.loads(systemctl("list-timers", "--all", "--output=json", f"{PREFIX}*") or "[]")
    pending = [t for t in listed if t.get("next")]
    if not pending:
        return []
    show = systemctl("show", "-p", "Id", "-p", "Description", *[t["unit"] for t in pending])
    descriptions, unit = {}, None
    for line in show.splitlines():
        key, _, value = line.partition("=")
        if key == "Id":
            unit = value
        elif key == "Description" and unit:
            descriptions[unit] = value
    return sorted(
        ({"unit": t["unit"],
          "message": descriptions.get(t["unit"], "").removeprefix("Kernel: "),
          "when": dt.datetime.fromtimestamp(t["next"] / 1e6)} for t in pending),
        key=lambda t: t["when"])


def label(t: dict) -> str:
    when = clock(t["when"])
    when = f"at {when}" if when[0].isdigit() else when
    return f"{t['message'] or 'timer'} {when} (in {until(t['when'])})"


# ---- tools ----------------------------------------------------------------
@tool("Set a timer or reminder that notifies and speaks when due, even after this "
      "conversation ends. Give a duration (hours/minutes/seconds, summed) OR a clock time `at`.",
      {"message": {"type": "string",
                   "description": "What to remind about, e.g. 'take the pizza out'. "
                                  "Empty for a plain timer."},
       "hours": {"type": "integer", "minimum": 0},
       "minutes": {"type": "integer", "minimum": 0},
       "seconds": {"type": "integer", "minimum": 0},
       "at": {"type": "string",
              "description": "Local time, 24-hour 'HH:MM' (next occurrence) or "
                             "'YYYY-MM-DD HH:MM'."}})
def set_timer(message: str = "", hours: int = 0, minutes: int = 0, seconds: int = 0,
              at: str | None = None) -> str:
    now = dt.datetime.now()
    duration = dt.timedelta(hours=hours, minutes=minutes, seconds=seconds)
    if at and duration:
        raise ToolError("Give a duration or a time, not both.")
    if at:
        when = parse_at(at)
    elif duration:
        when = now + duration
    else:
        raise ToolError("Say how long, or at what time.")
    if when <= now:
        raise ToolError(f"{when:%Y-%m-%d %H:%M} is in the past.")
    if when - now > MAX_AHEAD:
        raise ToolError("Timers can be at most 7 days ahead.")

    message = " ".join(message.split())[:200]
    unit = PREFIX + secrets.token_hex(3)
    encoded = base64.urlsafe_b64encode(message.encode()).decode() or "-"
    run(["systemd-run", "--user", "--quiet", "--collect",
         f"--unit={unit}",
         f"--description=Kernel: {message}",
         f"--on-calendar={when:%Y-%m-%d %H:%M:%S}",
         "--timer-property=AccuracySec=1s",
         "--timer-property=RemainAfterElapse=no",
         f"--working-directory={ROOT}",
         sys.executable, "-m", "kernel.tools.timers", "fire", encoded])
    what = f"Reminder '{message}'" if message else "Timer"
    return f"{what} set for {clock(when)}, in {until(when)}."


@tool("List pending timers and reminders.")
def list_timers() -> str:
    timers = active_timers()
    if not timers:
        return "No timers are set."
    return "\n".join(label(t) for t in timers)


@tool("Cancel timers or reminders: the one whose message matches `match`, the only one "
      "if there is just one, or all of them with all=true.",
      {"match": {"type": "string", "description": "Part of the reminder's message."},
       "all": {"type": "boolean"}})
def cancel_timer(match: str | None = None, all: bool = False) -> str:
    timers = active_timers()
    if not timers:
        return "No timers are set."
    if all:
        chosen = timers
    elif match:
        chosen = [t for t in timers if match.lower() in t["message"].lower()]
        if not chosen:
            raise ToolError(f"No timer matches {match!r}. Pending: "
                            + "; ".join(label(t) for t in timers))
    elif len(timers) == 1:
        chosen = timers
    else:
        raise ToolError("Several timers are set; say which: " + "; ".join(label(t) for t in timers))
    systemctl("stop", *[t["unit"] for t in chosen])
    return "Cancelled " + "; ".join(t["message"] or "timer" for t in chosen) + "."


# ---- firing (run by systemd) ------------------------------------------------
def fire(encoded: str) -> None:
    message = "" if encoded == "-" else base64.urlsafe_b64decode(encoded).decode()
    text = f"Reminder: {message}" if message else "Your timer is done."
    subprocess.run(["notify-send", "-a", "Kernel", "-u", "critical", "Kernel", text])
    if trigger.send(f"say {text}"):
        return
    try:
        from kernel import tts
        tts.speak(text)
    except Exception as e:
        print(f"could not speak: {e!r}", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "fire":
        fire(sys.argv[2])
    else:
        print(__doc__)
