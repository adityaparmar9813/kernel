"""Hotkey entry point: tells the running daemon to start (or end) a conversation.

Bind it in Hyprland, e.g.:
    bind = SUPER, K, exec, python3 -m kernel.trigger
    bind = SUPER SHIFT, K, exec, python3 -m kernel.trigger mute   # wake word on/off
Uses only the stdlib so it starts fast.
"""
import os
import socket
import sys

SOCKET_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "kernel.sock")


def send(command: str = "trigger") -> bool:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCKET_PATH)
        s.sendall(command.encode())
        return True
    except OSError:
        return False
    finally:
        s.close()


if __name__ == "__main__":
    if not send(sys.argv[1] if len(sys.argv) > 1 else "trigger"):
        print("kernel daemon is not running", file=sys.stderr)
        sys.exit(1)
