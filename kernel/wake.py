"""Daemon side of the wake word: runs wake_worker.py and turns the mic on/off.

The mic is open only while not muted, no conversation is running and nothing
holds it closed to speak, so Kernel never wakes on its own voice.
"""
import base64
import os
import subprocess
import threading
from typing import Callable

from kernel import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON = os.path.join(ROOT, ".venv-tts", "bin", "python")
WORKER = os.path.join(ROOT, "kernel", "wake_worker.py")


class WakeListener:
    def __init__(self, on_wake: Callable[[float, bytes], None], log: Callable[[str], None]):
        self.on_wake = on_wake  # (score, last ~2 s of s16le 16 kHz audio)
        self.log = log
        self.muted = False
        self.busy = False  # a conversation is running
        self.holds = 0  # announcements in progress
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()

    def start(self) -> None:
        with self.lock:
            self.proc = subprocess.Popen(
                [PYTHON, WORKER, config.WAKE_MODEL, str(config.WAKE_THRESHOLD),
                 str(config.WAKE_VAD_THRESHOLD)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1,
            )
        threading.Thread(target=self._read, daemon=True).start()

    def set_busy(self, busy: bool) -> None:
        with self.lock:
            self.busy = busy
            self._send()

    def hold(self) -> None:
        """Keep the mic closed until a matching release()."""
        with self.lock:
            self.holds += 1
            self._send()

    def release(self) -> None:
        with self.lock:
            self.holds -= 1
            self._send()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _closed(self) -> bool:
        return self.muted or self.busy or self.holds > 0

    def toggle_mute(self) -> bool:
        with self.lock:
            self.muted = not self.muted
            self._send()
            return self.muted

    def _send(self) -> None:
        """Tell the worker the wanted mic state. Call with the lock held."""
        if self.proc is None:
            return
        try:
            self.proc.stdin.write("off\n" if self._closed() else "on\n")
        except (OSError, ValueError):
            pass  # worker died; _read logs it

    def _read(self) -> None:
        for line in self.proc.stdout:
            kind, _, rest = line.strip().partition(" ")
            try:
                if kind == "ready":
                    with self.lock:
                        self._send()
                    self.log(f"wake word ready ({config.WAKE_MODEL})")
                elif kind == "wake":
                    score, _, audio = rest.partition(" ")
                    if not self._closed():
                        self.on_wake(float(score), base64.b64decode(audio))
            except Exception as e:
                self.log(f"wake handling failed: {e!r}")
        self.log("wake word listener stopped; the hotkey still works")
