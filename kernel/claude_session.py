"""A fresh Claude Code session on Haiku, driven over stream-json.

Started the moment Kernel wakes so tools/MCP servers load while "copy" plays.
"""
import json
import os
import subprocess
import sys
import time
from typing import Iterator

SYSTEM_PROMPT = (
    "You are Kernel, a voice assistant for the user's Fedora/Hyprland system. "
    "Reply in ONE short sentence, only the answer or result: no extra detail, "
    "no preamble, no markdown. Use tools to act; do not narrate. "
    "For apps, windows, workspaces, volume, media, brightness, Wi-Fi, Bluetooth, "
    "locking, timers and reminders, use the kernel tools, not shell commands. "
    "'Remind me to X' with a time or delay is set_timer; with none, add_reminder."
)

# Kernel's own MCP server, and only it: --strict-mcp-config keeps the user's
# other MCP servers out, so startup stays fast and Haiku's tool list short.
MCP_CONFIG = json.dumps({"mcpServers": {"kernel": {
    "type": "stdio",
    "command": sys.executable,
    "args": [os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")],
}}})


class ClaudeSession:
    def __init__(self, model: str = "haiku", cwd: str | None = None):
        self.born = time.monotonic()
        self.proc = subprocess.Popen(
            [
                "claude", "-p",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--verbose",
                "--model", model,
                "--dangerously-skip-permissions",
                "--no-session-persistence",
                "--mcp-config", MCP_CONFIG,
                "--strict-mcp-config",
                "--append-system-prompt", SYSTEM_PROMPT,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            cwd=cwd,
            # Load Kernel's few tools up front: deferred tool search costs
            # an extra model round trip (~1 s) on every voice turn.
            env={**os.environ, "ENABLE_TOOL_SEARCH": "false"},
        )

    def ask(self, text: str) -> Iterator[dict]:
        """Send one user turn; yield stream events until the turn's result."""
        msg = {"type": "user", "message": {"role": "user", "content": text}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            event = json.loads(line)
            yield event
            if event.get("type") == "result":
                return
        if self.proc.poll() is not None:
            yield {"type": "result",
                   "result": "The assistant session ended unexpectedly."}

    def kill(self) -> None:
        """'Kernel, over': terminate immediately."""
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


if __name__ == "__main__":
    t0 = time.monotonic()
    s = ClaudeSession()
    first = None
    for ev in s.ask("How many CPU cores does this machine have?"):
        if first is None and ev.get("type") == "assistant":
            first = time.monotonic() - t0
        if ev.get("type") == "result":
            print("reply:", ev.get("result"))
    print(f"first assistant event: {first:.2f}s, total: {time.monotonic() - t0:.2f}s")
    t1 = time.monotonic()
    for ev in s.ask("And how much RAM?"):
        if ev.get("type") == "result":
            print("reply:", ev.get("result"))
    print(f"follow-up turn: {time.monotonic() - t1:.2f}s")
    s.kill()
