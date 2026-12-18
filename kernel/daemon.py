"""Kernel daemon: hotkey or wake word -> "copy" -> listen -> Claude (Haiku) -> overlay + voice.

Run:  python3 -m kernel.daemon
Then say the wake word, or press the hotkey (`python3 -m kernel.trigger`).
"""
# overlay must be imported first: it re-execs with gtk4-layer-shell preloaded.
from kernel.overlay import Overlay, apply_css, GLib, Gtk  # isort: skip

import os
import socket
import subprocess
import sys
import threading
import time

from kernel import audio, config, reminders, routines, stt, tts
from kernel.audio import record_utterance
from kernel.claude_session import ClaudeSession
from kernel.trigger import SOCKET_PATH
from kernel.wake import WakeListener

ORB_MIN = 0.6  # seconds the activation orb shows at minimum
HIDE_AFTER = 0.8  # seconds the overlay lingers after a conversation ends


def tool_summary(block: dict) -> str:
    inp = block.get("input", {})
    name = block.get("name", "tool").removeprefix("mcp__kernel__").removeprefix("mcp__claude-in-chrome__")
    detail = (inp.get("command") or inp.get("file_path") or inp.get("pattern")
              or " ".join(f"{k}={v}" for k, v in inp.items()))
    return f"{name}: {detail}".strip(": ")[:80]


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
        self.control_lock = threading.Lock()  # hotkey and wake word both start
        self.audio_lock = threading.Lock()  # never record while Kernel is speaking
        self.wake = WakeListener(self.on_wake, self.log)
        self.routine_problems: list[str] = []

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
        """Recycle the waiting warm session when old; replace it if missing."""
        while True:
            time.sleep(60)
            try:
                with self.ready_lock:
                    if (self.ready is not None
                            and time.monotonic() - self.ready.born > config.WARM_TTL_MIN * 60):
                        self.log("recycling old warm session")
                        self.ready.kill()
                        self.ready = None
                self.refill()  # no-op while a live one is waiting
            except Exception as e:
                self.log(f"warm session upkeep failed, will retry: {e!r}")
            try:
                self.run_routines()
            except Exception as e:
                self.log(f"routines failed, will retry: {e!r}")

    # ---- routines and reminders ---------------------------------------
    def run_routines(self):
        loaded, problems = routines.load()
        if problems != self.routine_problems:  # log once, not every minute
            self.routine_problems = problems
            for problem in problems:
                self.log(problem)
        for r in routines.take_due(loaded):
            self.log(f"routine {r.name!r}: {r.action}")
            try:
                if r.action == "say":
                    self.announce(r.value)
                elif r.action == "remind":
                    reminders.add(r.value)
                else:
                    threading.Thread(target=self.run_command, args=(r,), daemon=True).start()
            except Exception as e:
                self.log(f"routine {r.name!r} failed: {e!r}")

    def run_command(self, r: routines.Routine):
        code = subprocess.run(r.value, shell=True, stdin=subprocess.DEVNULL,
                              cwd=os.path.expanduser("~")).returncode
        self.log(f"routine {r.name!r} exited with {code}")

    def mention_reminders(self, cancel: threading.Event) -> str | None:
        """Speak any reminders that are due; returns what was said."""
        try:
            due, more = reminders.take_due()
        except Exception as e:
            self.log(f"reminders unavailable: {e!r}")
            return None
        if not due:
            return None
        text = reminders.sentence(due, more)
        self.add("kernel", text)
        if config.SPEAK_REPLIES:
            self.say(text, cancel)
        return text

    # ---- overlay (GTK main thread only) -------------------------------
    def _render(self):
        if self.overlay is None:
            self.overlay = Overlay(self.app)
        self.overlay.set_conversation(list(self.lines))
        return False

    def add(self, role: str, text: str):
        self.lines.append((role, text))
        GLib.idle_add(self._render)

    def _show_orb(self):
        if self.overlay is None:
            self.overlay = Overlay(self.app)
        self.overlay.show_activating()
        return False

    def _hide_later(self, gen: int):
        def hide():
            if gen == self.hide_gen and self.overlay is not None:
                self.overlay.hide_overlay()
            return False
        GLib.timeout_add(int(HIDE_AFTER * 1000), hide)

    # ---- control ------------------------------------------------------
    def running(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def trigger(self):
        """Hotkey: start a conversation, or end the running one."""
        with self.control_lock:
            if not self.running():
                self.start_conversation("trigger")
                return
            self.log("trigger: ending conversation")
            self.cancel.set()
            session = self.session
            if session:
                session.kill()

    def on_wake(self, score: float, pcm: bytes):
        """Wake word: only ever starts a conversation, never ends one."""
        if config.WAKE_VERIFY:
            text = stt.transcribe(pcm)
            if not any(w in text.lower() for w in config.WAKE_VERIFY_WORDS):
                self.log(f"wake rejected ({score:.2f}), whisper heard {text!r}")
                return
        with self.control_lock:
            # muted may have changed while Whisper was verifying
            if not self.running() and not self.wake.muted:
                self.start_conversation(f"wake word ({score:.2f})")

    def start_conversation(self, source: str):
        """Call with control_lock held."""
        self.t0 = time.monotonic()
        self.log(source)
        self.wake.set_busy(True)  # close the wake mic before Kernel speaks
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=self.conversation,
                                       args=(self.cancel,), daemon=True)
        self.worker.start()

    def toggle_mute(self):
        self.wake.hold()  # don't open the mic before "mic on" has been said
        try:
            with self.control_lock:
                muted = self.wake.toggle_mute()
            self.log("wake word muted" if muted else "wake word unmuted")
            if not self.running():
                if muted:
                    self.announce("mic off", cache=True)
                elif self.wake.alive():
                    self.announce("mic on", cache=True)
                else:
                    self.announce("wake word unavailable", cache=True)
        finally:
            self.wake.release()

    def announce(self, text: str, cache: bool = False):
        """Speak outside a conversation's turn, with the wake mic closed."""
        self.wake.hold()

        def speak():
            try:
                self.say(text, threading.Event(), cache)
            finally:
                self.wake.release()

        threading.Thread(target=speak, daemon=True).start()

    def conversation(self, cancel: threading.Event):
        self.hide_gen += 1
        self.lines = []
        session = None
        mentioned = False
        note = ""  # tells the session what was said without it
        try:
            session = self.take_session()
            self.session = session
            # Always show the orb on activation; hold it briefly even when the
            # session is already warm so it registers, longer while tools load.
            GLib.idle_add(self._show_orb)
            shown = time.monotonic()
            while not cancel.is_set():
                if session.wait_ready(0.05) and time.monotonic() - shown >= ORB_MIN:
                    break
                if not session.wait_ready(0) and time.monotonic() - shown > config.READY_TIMEOUT:
                    self.log("session never became ready, continuing anyway")
                    break
            if cancel.is_set():
                return
            self.add("kernel", config.ACK_PHRASE)
            self.log("speaking ack")
            self.say(config.ACK_PHRASE, cancel, cache=True)
            while not cancel.is_set():
                self.log("listening")
                with self.audio_lock:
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
                reply = self.ask(session, note + text)
                note = ""
                if reply and config.SPEAK_REPLIES:
                    self.say(reply, cancel)
                if reply and not mentioned and not cancel.is_set():
                    mentioned = True
                    if said := self.mention_reminders(cancel):
                        note = f"[You then told the user: {said}]\n"
        except Exception as e:
            self.log(f"conversation error: {e!r}")
        finally:
            GLib.idle_add(self._hide_later, self.hide_gen)  # before the slow cleanup
            if session:
                session.kill()
            self.session = None
            self.wake.set_busy(False)
            self.log("conversation ended")

    def say(self, text: str, cancel: threading.Event, cache: bool = False):
        try:
            with self.audio_lock:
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
                    conn.settimeout(2)
                    data = b""
                    while len(data) < 4096 and (chunk := conn.recv(4096)):
                        data += chunk
                cmd, _, arg = data.decode().strip().partition(" ")
                if cmd == "say":
                    self.log(f"announcing {arg!r}")
                    self.announce(arg)
                elif cmd == "trigger":
                    self.trigger()
                elif cmd == "mute":
                    self.toggle_mute()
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
            if config.WAKE_ENABLED:
                try:
                    daemon.wake.start()
                except Exception as e:
                    daemon.log(f"wake word failed to start: {e!r}")
            daemon.log("ready")

        threading.Thread(target=daemon.serve, daemon=True).start()
        threading.Thread(target=daemon.maintain, daemon=True).start()
        threading.Thread(target=warm_up, daemon=True).start()

    app.connect("activate", on_activate)
    app.run([])


if __name__ == "__main__":
    main()
