"""Kernel daemon: hotkey -> "copy" -> listen -> Claude (Haiku) -> overlay + voice.

Run:  python3 -m kernel.daemon
Then press the hotkey (which runs `python3 -m kernel.trigger`).
"""
# overlay must be imported first: it re-execs with gtk4-layer-shell preloaded.
from kernel.overlay import Overlay, apply_css, GLib, Gtk  # isort: skip

import os
import socket
import sys
import threading
import time

from kernel import audio, config, stt, tts
from kernel.audio import record_utterance
from kernel.claude_session import ClaudeSession
from kernel.trigger import SOCKET_PATH

HIDE_AFTER = 3  # seconds the overlay lingers after a conversation ends


def tool_summary(block: dict) -> str:
    inp = block.get("input", {})
    detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or ""
    return f"{block.get('name', 'tool')}: {detail}".strip(": ")[:80]


class Daemon:
    def __init__(self, app: Gtk.Application):
        self.app = app
        self.overlay: Overlay | None = None
        self.lines: list[tuple[str, str]] = []
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self.session: ClaudeSession | None = None
        self.hide_gen = 0
        self.t0 = time.monotonic()
        self.ready: ClaudeSession | None = None
        self.ready_lock = threading.Lock()

    def log(self, msg: str):
        print(f"[{time.monotonic() - self.t0:7.2f}s] {msg}", file=sys.stderr, flush=True)

    # ---- warm session pool -------------------------------------------
    def refill(self):
        """Keep one fresh Haiku session spawned and waiting."""
        with self.ready_lock:
            if self.ready is None or self.ready.proc.poll() is not None:
                self.ready = ClaudeSession(model=config.CLAUDE_MODEL)
                self.log("warm session spawned")

    def take_session(self) -> ClaudeSession:
        with self.ready_lock:
            s, self.ready = self.ready, None
        if s is None or s.proc.poll() is not None:
            self.log("no warm session available, spawning cold")
            s = ClaudeSession(model=config.CLAUDE_MODEL)
        threading.Thread(target=self.refill, daemon=True).start()
        return s

    def maintain(self):
        """Recycle the waiting warm session when it gets old."""
        while True:
            time.sleep(60)
            with self.ready_lock:
                old = (self.ready is not None
                       and time.monotonic() - self.ready.born > config.WARM_TTL_MIN * 60)
                if old:
                    self.ready.kill()
                    self.ready = None
            if old:
                self.log("recycling old warm session")
                self.refill()

    # ---- overlay (GTK main thread only) -------------------------------
    def _render(self):
        if self.overlay is None:
            self.overlay = Overlay(self.app)
        self.overlay.set_conversation(list(self.lines))
        return False

    def add(self, role: str, text: str):
        self.lines.append((role, text))
        GLib.idle_add(self._render)

    def _hide_later(self, gen: int):
        def hide():
            if gen == self.hide_gen and self.overlay is not None:
                self.overlay.hide_overlay()
            return False
        GLib.timeout_add_seconds(HIDE_AFTER, hide)

    # ---- control ------------------------------------------------------
    def trigger(self):
        """Hotkey: start a conversation, or end the running one."""
        if self.worker and self.worker.is_alive():
            self.log("trigger: ending conversation")
            self.cancel.set()
            session = self.session
            if session:
                session.kill()
            return
        self.t0 = time.monotonic()
        self.log("trigger")
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=self.conversation,
                                       args=(self.cancel,), daemon=True)
        self.worker.start()

    def conversation(self, cancel: threading.Event):
        self.hide_gen += 1
        self.lines = []
        session = None
        try:
            session = self.take_session()
            self.session = session
            self.add("kernel", config.ACK_PHRASE)
            self.log("speaking ack")
            self.say(config.ACK_PHRASE, cancel, cache=True)
            while not cancel.is_set():
                self.log("listening")
                pcm = record_utterance(config.NO_SPEECH_TIMEOUT, cancel)
                self.log(f"audio: {audio.last_stats}")
                if pcm is None:
                    self.log("no speech, ending")
                    break
                self.log("transcribing")
                text = stt.transcribe(pcm)
                self.log(f"heard: {text!r}")
                if not text:
                    continue
                self.add("user", text)
                if stt.is_over(text):
                    break
                reply = self.ask(session, text)
                if reply and config.SPEAK_REPLIES:
                    self.say(reply, cancel)
        except Exception as e:
            self.log(f"conversation error: {e!r}")
        finally:
            if session:
                session.kill()
            self.session = None
            GLib.idle_add(self._hide_later, self.hide_gen)
            self.log("conversation ended")

    def say(self, text: str, cancel: threading.Event, cache: bool = False):
        try:
            tts.speak(text, cancel, cache=cache)
        except Exception as e:
            self.log(f"tts failed: {e!r}")

    def ask(self, session: ClaudeSession, text: str) -> str | None:
        reply = None
        first = True
        try:
            for ev in session.ask(text):
                if first:
                    self.log("claude: first event")
                    first = False
                kind = ev.get("type")
                if kind == "assistant":
                    for block in ev.get("message", {}).get("content", []):
                        if block.get("type") == "tool_use":
                            self.add("tool", tool_summary(block))
                elif kind == "result":
                    reply = ev.get("result") or None
                    self.log("claude: result")
                    if reply:
                        self.add("kernel", reply)
        except (BrokenPipeError, ValueError):
            pass  # session was killed (hotkey or "over")
        return reply

    # ---- socket -------------------------------------------------------
    def serve(self):
        if os.path.exists(SOCKET_PATH):
            os.unlink(SOCKET_PATH)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(SOCKET_PATH)
        srv.listen()
        while True:
            conn, _ = srv.accept()
            try:
                with conn:
                    cmd = conn.recv(64).decode().strip()
                if cmd == "trigger":
                    self.trigger()
                elif cmd == "quit":
                    GLib.idle_add(self.app.quit)
                    return
            except Exception as e:
                self.log(f"socket command failed: {e!r}")


def main():
    app = Gtk.Application(application_id="dev.kernel.daemon")

    def on_activate(app):
        apply_css()
        daemon = Daemon(app)
        app.hold()

        def warm_up():
            for name, step in (("claude session", daemon.refill),
                               ("whisper model", stt.load),
                               ("tts", tts.warm)):
                try:
                    step()
                    daemon.log(f"{name} ready")
                except Exception as e:
                    daemon.log(f"warm-up of {name} failed: {e!r}")
            daemon.log("ready")

        threading.Thread(target=daemon.serve, daemon=True).start()
        threading.Thread(target=daemon.maintain, daemon=True).start()
        threading.Thread(target=warm_up, daemon=True).start()

    app.connect("activate", on_activate)
    app.run([])


if __name__ == "__main__":
    main()
