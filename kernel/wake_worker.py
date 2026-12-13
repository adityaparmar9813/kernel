"""Always-on wake word listener. Runs under .venv-tts (Python 3.13).

Setup (tflite-runtime has no 3.13 wheels, hence --no-deps and ONNX):
    .venv-tts/bin/pip install --no-deps openwakeword
    .venv-tts/bin/pip install onnxruntime tqdm scipy scikit-learn requests
    .venv-tts/bin/python -c 'from openwakeword.utils import download_models; download_models(["hey_jarvis"])'

Protocol, one line per message:
    in : "on" (open the mic and listen) or "off" (close the mic)
    out: "ready" once the model is loaded, then "wake <score> <base64 pcm>"
The mic starts closed. Scores are logged to stderr. Exits when stdin closes.

Args: model (pretrained name or .onnx path), threshold, VAD threshold.
"""
import base64
import collections
import os
import select
import subprocess
import sys
import time

import numpy as np
from openwakeword.model import Model

RATE = 16000
FRAME_BYTES = 1280 * 2  # 80 ms of s16le mono, what openWakeWord expects
KEEP_FRAMES = 25  # 2 s of audio sent with a wake, for optional verification
NEAR_MISS = 0.2  # log scores above this, to help choose the threshold


def open_mic() -> subprocess.Popen:
    return subprocess.Popen(
        ["parecord", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le",
         "--latency-msec=80"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )


def close_mic(mic: subprocess.Popen) -> None:
    mic.kill()
    mic.wait()


def log(msg: str) -> None:
    print(f"wake: {msg}", file=sys.stderr, flush=True)


def main() -> None:
    name, threshold, vad = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    model = Model(wakeword_models=[name], inference_framework="onnx", vad_threshold=vad)
    print("ready", flush=True)

    stdin = sys.stdin.fileno()
    commands = b""
    mic = None
    want_mic = False
    buf = b""
    recent: collections.deque[bytes] = collections.deque(maxlen=KEEP_FRAMES)
    peak = 0.0  # best score of the current near miss
    try:
        while True:
            if want_mic and mic is None:
                mic, buf, peak = open_mic(), b"", 0.0
                recent.clear()
                model.reset()
            elif not want_mic and mic is not None:
                close_mic(mic)
                mic = None

            sources = [stdin] if mic is None else [stdin, mic.stdout.fileno()]
            readable, _, _ = select.select(sources, [], [])

            if stdin in readable:
                data = os.read(stdin, 4096)
                if not data:
                    return  # the daemon is gone
                *lines, commands = (commands + data).split(b"\n")
                if lines:
                    want_mic = lines[-1] == b"on"
                continue

            data = os.read(mic.stdout.fileno(), FRAME_BYTES - len(buf))
            if not data:
                log("mic stream ended, reopening")
                close_mic(mic)
                mic = None
                time.sleep(2)
                continue
            buf += data
            if len(buf) < FRAME_BYTES:
                continue
            frame, buf = buf, b""
            recent.append(frame)
            score = max(model.predict(np.frombuffer(frame, dtype=np.int16)).values())

            if score >= threshold:
                audio = base64.b64encode(b"".join(recent)).decode()
                print(f"wake {score:.2f} {audio}", flush=True)
                recent.clear()
                model.reset()  # one detection per utterance
                peak = 0.0
            elif score >= NEAR_MISS:
                peak = max(peak, float(score))
            elif peak:
                log(f"near miss, score {peak:.2f} (threshold {threshold})")
                peak = 0.0
    finally:
        if mic is not None:
            close_mic(mic)


if __name__ == "__main__":
    main()
