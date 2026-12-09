"""Mic capture with an adaptive energy-based voice activity detector.

Uses `parecord` (PipeWire's pulse shim) so there are no Python audio deps.
"""
import array
import math
import statistics
import subprocess
import threading

RATE = 16000
CHUNK = RATE * 30 // 1000  # 30 ms
CHUNK_BYTES = CHUNK * 2  # s16le mono

SKIP_CHUNKS = 4  # ignore start-up junk and the tail of Kernel's own voice
CALIBRATE_CHUNKS = 10  # then ~300 ms to estimate the noise floor
START_CHUNKS = 3  # loud chunks in a row that count as speech starting
END_SILENCE_CHUNKS = 22  # ~660 ms of quiet ends the utterance
MAX_SECONDS = 20
MIN_FLOOR = 120.0

last_stats = ""  # one-line summary of the last recording, for debugging


def _rms(buf: bytes) -> float:
    samples = array.array("h", buf)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def record_utterance(wait_seconds: float, cancel: threading.Event) -> bytes | None:
    """Record one utterance. Returns raw s16le 16 kHz mono, or None if nobody
    spoke within `wait_seconds` (or `cancel` was set)."""
    global last_stats
    proc = subprocess.Popen(
        ["parecord", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le",
         "--latency-msec=30"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        calib: list[float] = []
        floor = MIN_FLOOR
        loud = 0
        quiet = 0
        speaking = False
        speech_level = 0.0  # smoothed loudness of the speech itself
        frames: list[bytes] = []
        pre: list[bytes] = []  # a little audio from before speech was detected
        n = 0
        max_wait_chunks = int(wait_seconds * 1000 / 30)
        while not cancel.is_set():
            buf = proc.stdout.read(CHUNK_BYTES)
            if len(buf) < CHUNK_BYTES:
                last_stats = "mic stream ended"
                return None
            n += 1
            level = _rms(buf)
            if n <= SKIP_CHUNKS:
                continue
            if len(calib) < CALIBRATE_CHUNKS:
                calib.append(level)
                if len(calib) == CALIBRATE_CHUNKS:
                    floor = max(MIN_FLOOR, statistics.median(calib))
                continue

            start_thr = max(350.0, 3.0 * floor)
            if not speaking:
                # keep tracking the background while nobody is talking
                if level < start_thr:
                    floor = max(MIN_FLOOR, 0.95 * floor + 0.05 * level)
                pre.append(buf)
                pre = pre[-8:]
                loud = loud + 1 if level > start_thr else 0
                if loud >= START_CHUNKS:
                    speaking = True
                    speech_level = level
                    frames = list(pre)
                elif n > max_wait_chunks:
                    last_stats = f"no speech; floor={floor:.0f}"
                    return None
            else:
                frames.append(buf)
                if level > start_thr:
                    speech_level = 0.9 * speech_level + 0.1 * level
                # quiet = well below our own speech, and near the noise floor
                end_thr = max(1.6 * floor, 0.2 * speech_level)
                quiet = quiet + 1 if level < end_thr else 0
                secs = len(frames) * 0.03
                if quiet >= END_SILENCE_CHUNKS or secs > MAX_SECONDS:
                    reason = "silence" if quiet >= END_SILENCE_CHUNKS else "MAX LENGTH"
                    last_stats = (f"{secs:.1f}s ended by {reason}; floor={floor:.0f} "
                                  f"start_thr={start_thr:.0f} end_thr={end_thr:.0f} "
                                  f"speech~{speech_level:.0f}")
                    return b"".join(frames)
        last_stats = "cancelled"
        return None
    finally:
        proc.kill()
        proc.wait()
