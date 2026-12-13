"""Hyprland window, workspace and app-launch tools.

Hyprland 0.57+ runs in Lua mode: `hyprctl dispatch` takes a Lua expression such
as `hl.dsp.window.close()`. Dispatchers that act on "the active window" are
aimed by focusing the target first and checking that focus actually moved, so
a bad match can never close or move the wrong window.
"""
import difflib
import glob
import json
import os
import re
import shlex

from kernel import config
from kernel.tools import ToolError, run, tool


# ---- hyprctl helpers --------------------------------------------------
def hypr_json(what: str):
    return json.loads(run(["hyprctl", what, "-j"]) or "{}")


def lua(value) -> str:
    """A Python int or str as a Lua literal."""
    if isinstance(value, int):
        return str(value)
    s = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{s}"'


def dispatch(expr: str) -> None:
    out = run(["hyprctl", "dispatch", expr]).strip()
    if out != "ok":
        raise ToolError(out.splitlines()[0] if out else "hyprctl dispatch failed")


def workspace_arg(ws):
    """'3' -> 3; relative ('+1', '-1') and named workspaces stay strings."""
    if isinstance(ws, str) and ws.strip().isdigit():
        return int(ws)
    if isinstance(ws, int) and ws < 0:
        return str(ws)  # "previous", not a workspace with a negative id
    return ws


# ---- windows ------------------------------------------------------------
def app_name(c: dict) -> str:
    cls = c.get("class") or c.get("initialClass") or "?"
    return cls.rsplit(".", 1)[-1]  # org.mozilla.firefox -> firefox


def windows() -> list[dict]:
    return [c for c in hypr_json("clients") if c.get("mapped") and not c.get("hidden")]


def describe(c: dict) -> str:
    return f"{app_name(c)} \"{c.get('title', '')}\" on workspace {c['workspace']['name']}"


def window_names(q: str) -> set[str]:
    """Class names a window for `q` may have. A spoken alias ('editor') also
    covers what its app calls itself ('code', 'com.microsoft.VSCode')."""
    alias = config.APP_ALIASES.get(q)
    if alias is None:
        return {q}
    names = {q, alias.lower()}
    try:
        path, entry = find_app(q)
    except ToolError:
        return names
    app_id = os.path.basename(path).removesuffix(".desktop").lower()
    command = entry.get("Exec", "").split()
    names |= {app_id, app_id.rsplit(".", 1)[-1], entry.get("StartupWMClass", "").lower(),
              os.path.basename(command[0]).lower() if command else ""}
    return names - {""}


def find_window(query: str, by_title: bool = True) -> dict:
    """Best match by app/class name, then title; ties go to the most recent.
    With by_title=False a title match is reported, not returned."""
    q = query.lower().strip()
    names = window_names(q)
    scored = []
    for c in windows():
        classes = f"{c.get('class', '')} {c.get('initialClass', '')}".lower()
        if names & {app_name(c).lower(), c.get("class", "").lower()}:
            score = 3
        elif any(n in classes for n in names):
            score = 2
        elif q in c.get("title", "").lower():
            score = 1
        else:
            continue
        scored.append((score, -c.get("focusHistoryID", 0), c))
    if not scored:
        names = sorted({app_name(c) for c in windows()})
        raise ToolError(f"No window matches {query!r}. Open apps: {', '.join(names) or 'none'}.")
    score, _, best = max(scored, key=lambda t: t[:2])
    if score == 1 and not by_title:
        raise ToolError(f"No app called {query!r} is open. Only a title matches: "
                        f"{describe(best)}. Ask the user whether they mean that window; "
                        "if so, focus it, then close without naming a window.")
    return best


def active_window() -> dict:
    aw = hypr_json("activewindow")
    if not aw.get("address"):
        raise ToolError("No window is focused.")
    return aw


def target(query: str | None, by_title: bool = True) -> dict:
    """The window to act on: the focused one, or `query` focused first."""
    if not query:
        return active_window()
    c = find_window(query, by_title)
    dispatch(f'hl.dsp.focus({{ window = {lua("address:" + c["address"])} }})')
    if active_window()["address"] != c["address"]:
        raise ToolError(f"Could not focus {describe(c)}.")
    return c


WINDOW_QUERY = {"type": "string",
                "description": "App name or part of the window title. Omit for the focused window."}
WORKSPACE = {"type": ["integer", "string"],
             "description": "Workspace number, '+1' or '-1' for next or previous, "
                            "or a name such as 'special:magic'."}


@tool("List open windows: app, title, workspace, and which one is focused.")
def list_windows() -> str:
    active = hypr_json("activewindow").get("address")
    wins = sorted(windows(), key=lambda c: (c["workspace"]["id"], c.get("at", [0])[0]))
    if not wins:
        return "No windows are open."
    return "\n".join(describe(c) + (" (focused)" if c["address"] == active else "")
                     for c in wins)


@tool("Focus a window, switching to its workspace.",
      {"window": {"type": "string", "description": "App name or part of the window title."}},
      required=("window",))
def focus_window(window: str) -> str:
    return f"Focused {describe(target(window))}."


@tool("Close, toggle fullscreen, or toggle floating for a window.",
      {"action": {"type": "string", "enum": ["close", "fullscreen", "float"]},
       "window": WINDOW_QUERY},
      required=("action",))
def window_action(action: str, window: str | None = None) -> str:
    # Closing can lose work, so a title that merely mentions the name won't do.
    c = target(window, by_title=action != "close")
    if action == "close":
        dispatch("hl.dsp.window.close()")
        return f"Closed {describe(c)}."
    if action == "fullscreen":
        dispatch('hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })')
        return f"Toggled fullscreen for {app_name(c)}."
    if action == "float":
        dispatch('hl.dsp.window.float({ action = "toggle" })')
        return f"Toggled floating for {app_name(c)}."
    raise ToolError(f"Unknown action {action!r}")


@tool("Move a window to another workspace.",
      {"workspace": WORKSPACE, "window": WINDOW_QUERY},
      required=("workspace",))
def move_window(workspace, window: str | None = None) -> str:
    c = target(window)
    ws = workspace_arg(workspace)
    dispatch(f"hl.dsp.window.move({{ workspace = {lua(ws)} }})")
    return f"Moved {app_name(c)} to workspace {ws}."


@tool("Switch to a workspace.", {"workspace": WORKSPACE}, required=("workspace",))
def switch_workspace(workspace) -> str:
    ws = workspace_arg(workspace)
    dispatch(f"hl.dsp.focus({{ workspace = {lua(ws)} }})")
    return f"Switched to workspace {ws}."


# ---- apps -----------------------------------------------------------------
def app_dirs() -> list[str]:
    home = os.path.expanduser("~")
    data_home = os.environ.get("XDG_DATA_HOME") or f"{home}/.local/share"
    data_dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    dirs = [data_home, f"{data_home}/flatpak/exports/share",
            *data_dirs, "/var/lib/flatpak/exports/share"]
    return [f"{d.rstrip('/')}/applications" for d in dict.fromkeys(dirs)]


def parse_desktop(path: str) -> dict:
    entry, section = {}, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    section = line
                elif section == "[Desktop Entry]" and "=" in line and not line.startswith("#"):
                    key, _, value = line.partition("=")
                    entry.setdefault(key.strip(), value.strip())
    except OSError:
        pass
    return entry


def desktop_entries() -> dict[str, tuple[str, dict]]:
    """desktop-file id -> (path, entry); earlier dirs win, as in XDG."""
    found = {}
    for d in app_dirs():
        for path in glob.glob(f"{d}/**/*.desktop", recursive=True):
            app_id = os.path.relpath(path, d)[:-8].replace("/", "-")
            if app_id in found:
                continue
            e = parse_desktop(path)
            found[app_id] = (path, e)
    return {k: v for k, v in found.items()
            if v[1].get("Type") == "Application" and v[1].get("Name")
            and v[1].get("NoDisplay") != "true" and v[1].get("Hidden") != "true"}


def find_app(name: str) -> tuple[str, dict]:
    q = name.lower().strip()
    q = config.APP_ALIASES.get(q, q).lower()
    squashed = q.replace(" ", "")
    best, best_score = None, 0
    for app_id, (path, e) in desktop_entries().items():
        n = e["Name"].lower()
        short_id = app_id.lower().rsplit(".", 1)[-1]
        extra = f"{e.get('GenericName', '')};{e.get('Keywords', '')}".lower()
        if q == n:
            score = 100
        elif squashed in (app_id.lower(), short_id, n.replace(" ", "")):
            score = 90
        elif n.startswith(q):
            score = 80
        elif q in n.split():
            score = 70
        elif re.search(rf"\b{re.escape(q)}", n):  # not "word" in "1password"
            score = 60
        elif difflib.SequenceMatcher(None, q, n).ratio() > 0.8:
            score = 50
        elif q in extra.split(";") or q in re.findall(r"\w+", extra):
            score = 40
        else:
            continue
        if score > best_score:
            best, best_score = (path, e), score
    if best is None:
        names = [e["Name"] for _, e in desktop_entries().values()]
        close = difflib.get_close_matches(name, names, n=3, cutoff=0.5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise ToolError(f"No installed app matches {name!r}.{hint}")
    return best


@tool("Launch an installed desktop app by name (e.g. 'firefox', 'spotify', 'files'). "
      "Opens a new instance even if one is running; use focus_window to switch to an open one.",
      {"name": {"type": "string", "description": "App name, as the user said it."}},
      required=("name",))
def launch_app(name: str) -> str:
    path, entry = find_app(name)
    # Through Hyprland, so the app is its child and not this session's.
    dispatch(f"hl.dsp.exec_cmd({lua('gio launch ' + shlex.quote(path))})")
    return f"Launched {entry['Name']}."
