"""Long-running Piper TTS helper. Runs under .venv-tts (Python 3.13).

Protocol on stdin/stdout, one line per message:
    in : {"text": "...", "out": "/path/to/file.wav"}
    out: "ok" (file written) or "error: <message>"
The voice is loaded once at start; "ready" is printed when it is loaded.
"""
import json
import sys
import wave

from piper_tts import PiperVoice


def main() -> None:
    voice = PiperVoice.load(sys.argv[1])
    print("ready", flush=True)
    for line in sys.stdin:
        try:
            req = json.loads(line)
            with wave.open(req["out"], "wb") as wav:
                voice.synthesize_wav(req["text"], wav)
            print("ok", flush=True)
        except Exception as e:  # keep serving after a bad request
            print(f"error: {e}", flush=True)


if __name__ == "__main__":
    main()
