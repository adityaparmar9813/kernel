"""Text-to-speech: Piper (natural, via a resident helper) or espeak-ng, played
with pw-play (cancellable).

Try voices:  python3 -m kernel.tts --list
             python3 -m kernel.tts "Disk is half full" en_US-ryan-medium
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from kernel import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "assets", "cache")
PIPER_PY = os.path.join(ROOT, ".venv-tts", "bin", "python")
PIPER_MODELS = os.path.join(ROOT, "models", "piper")


# ---- Piper: one helper process per voice, kept loaded ------------------
class _PiperWorker:
    def __init__(self, voice: str):
        model = os.path.join(PIPER_MODELS, f"{voice}.onnx")
        if not os.path.exists(model):
            raise FileNotFoundError(model)
        self.proc = subprocess.Popen(
            [PIPER_PY, "-m", "kernel.piper_worker", model],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, cwd=ROOT,
        )
        self.lock = threading.Lock()
        if self.proc.stdout.readline().strip() != "ready":
            raise RuntimeError("piper worker failed to start")

    def synth(self, text: str, path: str) -> None:
        with self.lock:
            self.proc.stdin.write(json.dumps({"text": text, "out": path}) + "\n")
            self.proc.stdin.flush()
            reply = self.proc.stdout.readline().strip()
        if reply != "ok":
            raise RuntimeError(reply or "piper worker died")


_workers: dict[str, _PiperWorker] = {}
_workers_lock = threading.Lock()


def _piper(voice: str) -> _PiperWorker:
    with _workers_lock:
        w = _workers.get(voice)
        if w is None or w.proc.poll() is not None:
            w = _workers[voice] = _PiperWorker(voice)
        return w


def _espeak(text: str, path: str, voice: str) -> None:
    subprocess.run(
        ["espeak-ng", "-v", voice, "-s", str(config.SPEED), "-p", str(config.PITCH),
         "-w", path, text],
        check=True,
    )


def _engine_voice(voice: str | None) -> tuple[str, str]:
    if voice:  # explicit override: a Piper name contains '_' and '-'
        return ("piper", voice) if "_" in voice else ("espeak", voice)
    if config.ENGINE == "piper":
        return "piper", config.PIPER_VOICE
    return "espeak", config.VOICE


def _synth(text: str, path: str, voice: str | None = None) -> None:
    engine, v = _engine_voice(voice)
    if engine == "piper":
        try:
            _piper(v).synth(text, path)
            return
        except Exception as e:  # fall back so Kernel is never silent
            print(f"piper failed ({e}); falling back to espeak-ng", file=sys.stderr)
            v = config.VOICE
    _espeak(text, path, v)


def _clean(text: str) -> str:
    return re.sub(r"[*_`#>]", "", text).strip()


_cache_lock = threading.Lock()


def _cached(text: str, voice: str | None) -> str:
    """Render `text` once to assets/cache and return the wav path."""
    os.makedirs(CACHE, exist_ok=True)
    engine, v = _engine_voice(voice)
    key = hashlib.sha1(f"{engine}|{v}|{config.SPEED}|{config.PITCH}|{text}".encode()).hexdigest()[:12]
    path = os.path.join(CACHE, f"{key}.wav")
    with _cache_lock:
        if os.path.exists(path):
            return path
        tmp = f"{path}.{os.getpid()}.tmp"
        try:
            _synth(text, tmp, voice)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return path


def warm() -> None:
    """Start the voice and pre-render the acknowledgement."""
    prepare(config.ACK_PHRASE)


def prepare(text: str) -> None:
    """Pre-render a phrase so speaking it later starts instantly."""
    _cached(_clean(text), None)


def speak(text: str, cancel: threading.Event | None = None, cache: bool = False,
          voice: str | None = None) -> None:
    """Speak `text`; returns when finished or when `cancel` is set."""
    text = _clean(text)
    if not text:
        return
    if cache:
        _play(_cached(text, voice), cancel)
    else:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            path = f.name
        try:
            _synth(text, path, voice)
            _play(path, cancel)
        finally:
            os.unlink(path)


def _play(path: str, cancel: threading.Event | None) -> None:
    proc = subprocess.Popen(["pw-play", path])
    try:
        while proc.poll() is None:
            if cancel is not None:
                if cancel.wait(0.05):
                    proc.kill()
                    break
            else:
                time.sleep(0.05)
    finally:
        proc.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--list"]:
        print("Piper voices installed:")
        for m in sorted(glob.glob(os.path.join(PIPER_MODELS, "*.onnx"))):
            print("  " + os.path.basename(m)[:-5])
        print("\nespeak-ng voices:")
        subprocess.run(["espeak-ng", "--voices=en"])
    elif len(sys.argv) > 1:
        speak(sys.argv[1], voice=sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        print(__doc__)
