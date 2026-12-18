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
ACK_PHRASE = "copy"    # spoken when Kernel wakes, once its tools are loaded
READY_TIMEOUT = 20     # give up waiting for the session to load its tools after this long

CLAUDE_MODEL = "haiku"
# Let Kernel drive your browser (Claude in Chrome extension): open, click, type.
# It runs without permission prompts, signed in as you, and also reads email.
BROWSER_CONTROL = True
WARM_TTL_MIN = 30  # recycle the waiting warm session this often, to keep it fresh
NO_SPEECH_TIMEOUT = 8.0  # seconds of silence before the conversation ends
REMIND_EVERY_HOURS = 4  # how often a pending reminder is brought up again

# Spoken app names -> what launch_app should look for (desktop-entry name or id).
APP_ALIASES = {
    "terminal": "kitty",
    "browser": "firefox",
    "editor": "visual studio code",
}

# Wake word (openWakeWord). "hey_jarvis" is a stand-in until "Hey Kernel" is
# trained; then point WAKE_MODEL at the .onnx file.
WAKE_ENABLED = True
WAKE_MODEL = "hey_jarvis"
WAKE_THRESHOLD = 0.5      # 0-1: raise if it wakes by accident, lower if it misses
WAKE_VAD_THRESHOLD = 0.5  # ignore detections that don't sound like speech; 0 = off
# Optional second check: Whisper must also hear one of these words.
WAKE_VERIFY = False
WAKE_VERIFY_WORDS = ("jarvis",)

# Email (read-only IMAP). Put the app password in ~/.config/kernel/mail_password (chmod 600).
MAIL_HOST = "imap.gmail.com"
MAIL_USER = "adityaparmar9815@gmail.com"
