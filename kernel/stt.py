"""Local speech-to-text via whisper.cpp (python3-pywhispercpp)."""
import re
import threading

import numpy as np
from pywhispercpp.model import Model

_model: Model | None = None
_lock = threading.Lock()
_NOISE = re.compile(r"^\s*[\[(][^\])]*[\])]\s*$")


def load(model_name: str = "base.en") -> None:
    global _model
    with _lock:
        if _model is None:
            _model = Model(model_name, n_threads=4, print_realtime=False,
                           print_progress=False)


def transcribe(pcm_s16le: bytes) -> str:
    load()
    audio = np.frombuffer(pcm_s16le, dtype=np.int16).astype(np.float32) / 32768.0
    segments = _model.transcribe(audio)
    parts = [s.text.strip() for s in segments]
    return " ".join(p for p in parts if p and not _NOISE.match(p)).strip()


_OVER = re.compile(r"\bkernel\b[\s,.!?-]*\bover\b[\s.!?,]*$", re.IGNORECASE)


def is_over(text: str) -> bool:
    """True for 'Kernel, over' (any punctuation/case)."""
    return bool(_OVER.search(text))
