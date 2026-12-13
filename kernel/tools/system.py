"""Volume, media, brightness, Wi-Fi/Bluetooth, and lock/suspend tools."""
import re

from kernel.tools import ToolError, run, tool
from kernel.tools.desktop import dispatch, lua

MAX_VOLUME = 200  # percent; matches the -l 2 in the Hyprland volume binds


# ---- volume ------------------------------------------------------------
def volume_status(node: str) -> str:
    out = run(["wpctl", "get-volume", node])  # "Volume: 0.45 [MUTED]"
    m = re.search(r"([\d.]+)", out)
    pct = round(float(m.group(1)) * 100) if m else "?"
    return f"{pct}%" + (", muted" if "MUTED" in out else "")


@tool("Get or change volume, or mute/unmute. Give level OR change; no arguments "
      "reports the current volume. target 'microphone' for the mic.",
      {"level": {"type": "integer", "minimum": 0, "maximum": MAX_VOLUME,
                 "description": "Set volume to this percent."},
       "change": {"type": "integer", "description": "Percent to add (negative lowers)."},
       "mute": {"type": "string", "enum": ["on", "off", "toggle"]},
       "target": {"type": "string", "enum": ["speakers", "microphone"],
                  "description": "Default speakers."}})
def volume(level: int | None = None, change: int | None = None,
           mute: str | None = None, target: str = "speakers") -> str:
    node = "@DEFAULT_AUDIO_SOURCE@" if target == "microphone" else "@DEFAULT_AUDIO_SINK@"
    limit = ["-l", str(MAX_VOLUME / 100)]
    if level is not None:
        run(["wpctl", "set-volume", *limit, node, f"{max(0, min(level, MAX_VOLUME))}%"])
    elif change:
        run(["wpctl", "set-volume", *limit, node, f"{abs(change)}%{'+' if change > 0 else '-'}"])
    if mute:
        run(["wpctl", "set-mute", node, {"on": "1", "off": "0"}.get(mute, "toggle")])
    return f"{target.capitalize()} volume {volume_status(node)}."


# ---- media ---------------------------------------------------------------
MEDIA_ACTIONS = {"play_pause": "play-pause", "play": "play", "pause": "pause",
                 "next": "next", "previous": "previous", "stop": "stop"}


def now_playing(sel: list[str], all_players: bool = False) -> str:
    out = run(["playerctl", *(["-a"] if all_players else []), *sel, "metadata", "--format",
               "{{playerName}}\t{{status}}\t{{artist}}\t{{title}}"], check=False)
    lines = []
    for line in out.splitlines():
        player, status, artist, title = (line.split("\t") + [""] * 4)[:4]
        track = " - ".join(x for x in (artist, title) if x)
        lines.append(f"{player.split('.')[0]}: {status}" + (f", {track}" if track else ""))
    return "\n".join(lines)


@tool("Control media playback (Spotify, browser video, etc.), or report what is playing.",
      {"action": {"type": "string", "enum": [*MEDIA_ACTIONS, "status"]},
       "player": {"type": "string", "description": "e.g. 'spotify', 'firefox'. "
                                                   "Omit for the default player."}},
      required=("action",))
def media(action: str, player: str | None = None) -> str:
    sel = ["-p", player] if player else []
    if action == "status":
        return now_playing(sel, all_players=True) or "Nothing is playing."
    if action not in MEDIA_ACTIONS:
        raise ToolError(f"Unknown action {action!r}")
    try:
        run(["playerctl", *sel, MEDIA_ACTIONS[action]])
    except ToolError as e:  # playerctl explains itself on stderr
        if "No players found" in str(e):
            raise ToolError("No media player is running.")
        raise
    return now_playing(sel) or "Done."


# ---- brightness ---------------------------------------------------------
@tool("Get or set screen brightness. Give level OR change; no arguments reports it.",
      {"level": {"type": "integer", "minimum": 1, "maximum": 100,
                 "description": "Set brightness to this percent."},
       "change": {"type": "integer", "description": "Percent to add (negative dims)."}})
def brightness(level: int | None = None, change: int | None = None) -> str:
    base = ["brightnessctl", "-c", "backlight"]
    if level is not None:
        run([*base, "-n2", "set", f"{max(1, min(level, 100))}%"])
    elif change:
        run([*base, "-n2", "set", f"{abs(change)}%{'+' if change > 0 else '-'}"])
    fields = run([*base, "-m"]).split(",")  # device,class,current,percent,max
    return f"Brightness {fields[3] if len(fields) > 3 else '?'}."


# ---- wireless ------------------------------------------------------------
def wifi_status() -> str:
    on = run(["nmcli", "radio", "wifi"]) == "enabled"
    if not on:
        return "Wi-Fi is off."
    active = run(["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"])
    nets = [line.rsplit(":", 1)[0] for line in active.splitlines()
            if line.endswith(":802-11-wireless")]
    return f"Wi-Fi is on, connected to {', '.join(nets)}." if nets else \
        "Wi-Fi is on, not connected."


def bluetooth_status() -> str:
    show = run(["bluetoothctl", "show"], check=False)
    if not show or "No default controller" in show:
        return "No Bluetooth adapter found."
    if "Powered: yes" not in show:
        return "Bluetooth is off."
    devs = run(["bluetoothctl", "devices", "Connected"], check=False)
    names = [line.split(" ", 2)[2] for line in devs.splitlines()
             if line.startswith("Device ") and line.count(" ") >= 2]
    return f"Bluetooth is on, connected to {', '.join(names)}." if names else \
        "Bluetooth is on, nothing connected."


@tool("Turn Wi-Fi or Bluetooth on or off, or report its status.",
      {"radio": {"type": "string", "enum": ["wifi", "bluetooth"]},
       "state": {"type": "string", "enum": ["on", "off", "status"]}},
      required=("radio", "state"))
def wireless(radio: str, state: str) -> str:
    if radio == "wifi":
        if state != "status":
            run(["nmcli", "radio", "wifi", state])
        return wifi_status()
    if radio == "bluetooth":
        if state != "status":
            out = run(["bluetoothctl", "power", state], check=False)
            if "succeeded" not in out:
                raise ToolError(out.splitlines()[-1] if out else "bluetoothctl failed")
        return bluetooth_status()
    raise ToolError(f"Unknown radio {radio!r}")


# ---- session -------------------------------------------------------------
@tool("Lock the screen, or suspend the computer. Only when the user explicitly asks.",
      {"action": {"type": "string", "enum": ["lock", "suspend"]}},
      required=("action",))
def session(action: str) -> str:
    # Run inside Hyprland's login session; Kernel's service has none of its own.
    cmd = {"lock": "loginctl lock-session", "suspend": "systemctl suspend"}.get(action)
    if cmd is None:
        raise ToolError(f"Unknown action {action!r}")
    dispatch(f"hl.dsp.exec_cmd({lua(cmd)})")
    return "Locking the screen." if action == "lock" else "Suspending."
