"""Edit these to taste. Restart the daemon after changing."""

# Voice engine: "piper" (natural, recommended) or "espeak" (robotic fallback).
ENGINE = "piper"
# Installed Piper voices:  python3 -m kernel.tts --list
PIPER_VOICE = "en_GB-northern_english_male-medium"

# espeak-ng settings (used when ENGINE = "espeak" or Piper is unavailable)
VOICE = "en-gb-x-rp"
SPEED = 165   # words per minute
PITCH = 50    # 0-99

SPEAK_REPLIES = True   # read Kernel's replies aloud
ACK_PHRASE = "copy"    # spoken when Kernel wakes

CLAUDE_MODEL = "haiku"
WARM_TTL_MIN = 30  # recycle the waiting warm session this often, to keep it fresh
NO_SPEECH_TIMEOUT = 8.0  # seconds of silence before the conversation ends
