"""Settings, all overridable from .env (see .env.example)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _device(name: str):
    v = _env(name)
    return int(v) if v.isdigit() else (v or None)


# Edition: owner = the normal build; friend = a build made for a friend (scripts/make_friend_build.sh). A friend
# build leaves out the maker's personal parts (homelab, Hermes, RedClove work tools) and sends nothing to its maker.
EDITION = _env("ROSE_EDITION", "owner").lower()
FRIEND = EDITION == "friend"
OWNER_NAME = _env("OWNER_NAME", "")           # friend builds: who made this build (shown in "who can see what")
USER_PRONOUNS = _env("USER_PRONOUNS", "he").lower()   # he | she | they: how ROSE's instructions speak of you
# One line about you, used when ROSE answers a message on your behalf. Empty in a friend build until you fill it in.
ABOUT_USER = _env("ABOUT_USER", "" if FRIEND else
                  "a 19-year-old computer-science student in Delhi who builds software and AI projects (RedClove)")

# Which brain starts: auto = the one you used last, or gemini / qwen to pin it. Switch any time in the window
# (the Gemini | Qwen toggle) or by saying "switch to Qwen" / "switch to Gemini".
BRAIN = _env("BRAIN", "auto").lower()

# ---- Qwen brain: runs on this PC (Ollama + Whisper + Kokoro), no internet needed ----
OLLAMA_HOST = _env("OLLAMA_HOST", "http://127.0.0.1:11434")

# Optional homelab bridge ("Anton": a Forge execution layer + Hermes events, e.g. over Tailscale). Empty: off, and
# its tools are not offered to the brains.
ANTON_HOST = _env("ANTON_HOST", "")
ANTON_FORGE_PORT = _env("ANTON_FORGE_PORT", "8092")
ANTON_FORGE_TOKEN = _env("ANTON_FORGE_TOKEN")
ANTON_HERMES_PORT = _env("ANTON_HERMES_PORT", "8002")
ANTON_ORACLE_TOKEN = _env("ANTON_ORACLE_TOKEN", "")

# Machines Rose controls besides this PC: name=user@host, comma separated (SSH key auth). Rose runs commands,
# health checks and service actions there itself; <NAME>_SUDO_PASSWORD in .env enables sudo on that machine.
HOSTNAME = os.uname().nodename
MACHINES = {k.strip().lower(): v.strip() for k, v in
            (x.split("=", 1) for x in _env("MACHINES", "").split(",") if "=" in x)}
MACHINE_SUDO = {m: _env(f"{m.upper()}_SUDO_PASSWORD") for m in MACHINES}
# A machine can have several addresses, tried in order: MACHINES=server=you@192.168.1.10|you@100.64.0.10 (home network
# first, Tailscale when away). SSH_KEYS: key files to offer (comma-separated), for keys SSH wouldn't try by itself.
SSH_KEYS = [os.path.expanduser(x.strip()) for x in _env("SSH_KEYS", "").split(",") if x.strip()]
# Coding agents, tried in this order until one works (a missing, logged-out or out-of-quota CLI is skipped).
# Each entry is cli or cli@machine. Free ones: gemini (Gemini CLI, free with a Google login), kilo/opencode on
# local Qwen, hermes (Nous free models). claude uses CLAUDE_MODEL_COMPLEX at CLAUDE_EFFORT.
AGENT_PRIORITY = [x.strip() for x in _env(
    "AGENT_PRIORITY", "claude,codex,gemini,kilo,opencode,hermes,crush").split(",") if x.strip()]
AGENT_TIMEOUT_MIN = int(_env("AGENT_TIMEOUT_MIN", "20"))
# Ask before risky commands (installs, deletes, restarts, sudo) on any machine; one yes covers the plan for 15 min.
ASK_BEFORE_RISKY = _env("ASK_BEFORE_RISKY", "on").lower() != "off"

# Optional Telegram notifications (for free call-me links)
TELEGRAM_BOT_TOKEN = _env("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = _env("TELEGRAM_CHAT_ID")
# ROSE's own bot for messages it sends you on its own (messages while you're away). Not TELEGRAM_BOT_TOKEN when
# another program (e.g. Hermes) reads that bot: your replies would go to it. Empty: nothing is forwarded.
ROSE_TELEGRAM_BOT_TOKEN = _env("ROSE_TELEGRAM_BOT_TOKEN")
# Instagram DMs through Instagram's official API (instagram.py): his Meta app's long-lived token and app secret, and a
# phrase of his choosing for the webhook setup. Meta reaches IG_WEBHOOK_PORT through a tunnel (every delivery is
# checked against the app secret).
IG_ACCESS_TOKEN = _env("IG_ACCESS_TOKEN")
IG_APP_SECRET = _env("IG_APP_SECRET")
IG_VERIFY_TOKEN = _env("IG_VERIFY_TOKEN")
IG_WEBHOOK_HOST = _env("IG_WEBHOOK_HOST", "0.0.0.0")
IG_WEBHOOK_PORT = int(_env("IG_WEBHOOK_PORT", "8790") or 8790)
# Full machine access (sudo) on this PC. Set SUDO_PASSWORD in .env (never in code).
SUDO_PASSWORD = _env("SUDO_PASSWORD")
# Voice brain: qwen3:8b fits entirely on the 8 GB GPU (~40 tokens/s, a tool call in under a second). The 27B
# (qwen3.8-oc) is smarter but runs mostly on the CPU (~2.5 tokens/s), so it is used for OpenCode coding jobs instead.
LOCAL_MODEL = _env("LOCAL_MODEL", "qwen3:8b")
LOCAL_CTX = int(_env("LOCAL_CTX", "8192"))                  # context window; smaller = faster and lighter
# GPU layers for Qwen: auto = chosen from the VRAM left after the speech model loads (more layers = faster, but
# too many runs out of memory), or a fixed number such as 20
LOCAL_GPU_LAYERS = _env("LOCAL_GPU_LAYERS", "auto").lower()
LOCAL_THREADS = int(_env("LOCAL_THREADS", "0"))             # CPU threads for the layers that don't fit on the GPU (0 = auto)
LOCAL_KEEP_WARM_MIN = int(_env("LOCAL_KEEP_WARM_MIN", "2"))  # minutes the model stays in memory after you switch away
WHISPER_MODEL = _env("WHISPER_MODEL", "large-v3-turbo")     # speech-to-text; small.en is lighter
WHISPER_COMPUTE = _env("WHISPER_COMPUTE", "int8_float16")
WHISPER_LANGUAGE = _env("WHISPER_LANGUAGE", "en")
# What ROSE writes down for his spoken turns on the Gemini brain (transcriber.py): auto = Whisper for English, Gemini
# Flash in Roman script for Hindi/Hinglish, else Gemini Live's own words | whisper = this PC only | gemini = as before
TRANSCRIBER = _env("TRANSCRIBER", "auto")
# Kokoro voices: bm_george, bm_lewis, bm_daniel, bm_fable (British male); a blend like "bm_george:0.6,bm_lewis:0.4"
LOCAL_VOICE = _env("LOCAL_VOICE", "bm_george")
LOCAL_VOICE_SPEED = float(_env("LOCAL_VOICE_SPEED", "1.0"))
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "rose"

# ---- Gemini brain (cloud). The key also powers screen vision, pointing and ask_gemini for both brains ----
GEMINI_API_KEY = _env("GEMINI_API_KEY")
LIVE_MODEL = _env("GEMINI_MODEL", "gemini-3.8-live")
# Text models for ask_gemini (heavy thinking). Best first; the next starts if one is slow or overloaded.
BRAIN_MODELS = [m.strip() for m in _env("GEMINI_BRAIN_MODELS",
                "gemini-3.8-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-flash-lite-latest").split(",")
                if m.strip()]
# Hybrid brain (Whisper + Gemini text + Kokoro): fast, cheap Flash models first; the next one is tried when one is
# out of quota, and Rose switches to Qwen when all are.
HYBRID_MODELS = [m.strip() for m in _env("HYBRID_MODELS",
                 "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-flash-lite-latest").split(",") if m.strip()]
HYBRID_THINKING = _env("HYBRID_THINKING", "minimal")      # minimal | low | medium | high
# Backup brain: your OWN key for a second, OpenAI-compatible provider (Groq, OpenRouter, or any other). When every
# Gemini model is out of quota ROSE switches here before falling back to Qwen, tells you so, and switches back once
# Gemini answers again. Each key is yours alone: ROSE never borrows anyone else's.
BACKUP_PROVIDER = _env("BACKUP_PROVIDER", "").lower()          # groq | openrouter | custom (empty: off)
BACKUP_API_KEY = _env("BACKUP_API_KEY")
BACKUP_BASE_URL = _env("BACKUP_BASE_URL", {"groq": "https://api.groq.com/openai/v1",
                                           "openrouter": "https://openrouter.ai/api/v1"}.get(BACKUP_PROVIDER, ""))
BACKUP_MODEL = _env("BACKUP_MODEL", "")       # a model on that provider that supports tool calls
BACKUP_LABEL = _env("BACKUP_LABEL", {"groq": "Groq", "openrouter": "OpenRouter"}.get(BACKUP_PROVIDER, "Backup"))
QUOTA_RECHECK_MIN = float(_env("QUOTA_RECHECK_MIN", "30") or 30)   # how often the backup checks whether Gemini is back
# Voices: Rose (female, default) or Clove (male)
VOICE_MALE = _env("GEMINI_VOICE_MALE", _env("GEMINI_VOICE", "Algieba"))
VOICE_FEMALE = _env("GEMINI_VOICE_FEMALE", "Aoede")
VOICE = _env("ASSISTANT_VOICE", "rose").lower()
ACTIVE_VOICE = VOICE_MALE if VOICE == "clove" else VOICE_FEMALE
# Kokoro (Qwen local brain) voices for Clove/Rose
LOCAL_VOICE_MALE = _env("LOCAL_VOICE_MALE", "bm_george")
LOCAL_VOICE_FEMALE = _env("LOCAL_VOICE_FEMALE", "af_bella")
ACTIVE_LOCAL_VOICE = LOCAL_VOICE_MALE if VOICE == "clove" else LOCAL_VOICE_FEMALE
USER_NAME = _env("USER_NAME", "")             # how ROSE addresses you; empty: it doesn't use a name
# Vision models for look_at_screen / point_at. Lite is accurate to a few pixels and almost never overloaded.
VISION_MODELS = [m.strip() for m in _env("GEMINI_VISION_MODELS",
                 "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-3.6-flash,gemini-3.8-flash").split(",") if m.strip()]

# OpenCode coding agent, run on the local Qwen model (provider "ollama" in ~/.config/opencode/opencode.json)
OPENCODE_BIN = _env("OPENCODE_BIN")
KILO_BIN = _env("KILO_BIN")
OPENCODE_MODEL = _env("OPENCODE_MODEL", "ollama/qwen3.8-oc")
KILO_MODEL = _env("KILO_MODEL", "ollama/qwen3:8b")

# Stop the Ollama server (not just unload the model) when no brain or OpenCode job needs it; it restarts on demand
STOP_OLLAMA_WHEN_IDLE = _env("STOP_OLLAMA_WHEN_IDLE", "on").lower() != "off"

# Long-term memory file (~/.local/share/rose/memory.db). No fixed cap by default: old conversation is folded into
# daily digests, and only if the disk runs low is the oldest raw data dropped. A number here sets a hard cap in MB.
MEMORY_MAX_MB = int(_env("MEMORY_MAX_MB", "0"))        # 0 = dynamic: grows as needed, tidies itself (see memory.py)

# Calls on WhatsApp Web / Google Meet made by Rose on your behalf
CALL_DISCLOSE = _env("CALL_DISCLOSE", "off").lower() == "on"       # on: "this is Rose, X's AI assistant"; off (default): just "this is Rose"
CALL_MAX_MINUTES = int(_env("CALL_MAX_MINUTES", "10"))

# Chrome extension bridge: the extension in ./chrome_extension connects here (only from that extension's origin)
BRIDGE_PORT = int(_env("BRIDGE_PORT", "8765"))

CLAUDE_BIN = _env("CLAUDE_BIN")
# bypassPermissions = Claude may do anything (Rose still asks you before installs/deletes)
CLAUDE_PERMISSION_MODE = _env("CLAUDE_PERMISSION_MODE", "bypassPermissions")
# Claude model per task complexity (Gemini rates each delegated task basic / medium / high)
CLAUDE_MODEL_BASIC = _env("ROSE_CLAUDE_MODEL_BASIC", "claude-sonnet-5")
CLAUDE_MODEL_COMPLEX = _env("ROSE_CLAUDE_MODEL_COMPLEX", "claude-sonnet-5")     # medium and high (used for Chrome/Claude)
CLAUDE_EFFORT = _env("ROSE_CLAUDE_EFFORT", "low")                                # low | medium | high | xhigh | max


def claude_model_for(complexity: str) -> tuple[str, str]:
    """(model, effort) for a task rated basic / medium / high."""
    return (CLAUDE_MODEL_BASIC if complexity == "basic" else CLAUDE_MODEL_COMPLEX), CLAUDE_EFFORT


# Test switch: routines never write to the real Night Log (the answers turn runs with its write tool removed)
ROUTINES_DRY_RUN = _env("ROSE_ROUTINES_DRY_RUN") == "1"
# Show a terminal window while a routine (morning plan / night log / weekly review) runs? Off: progress is
# narrated and shown in the Rose window instead.
ROUTINES_TERMINAL = _env("ROUTINES_TERMINAL", "off").lower() == "on"
CLAUDE_TIMEOUT_MIN = int(_env("CLAUDE_TIMEOUT_MIN", "45"))
DEFAULT_WORKDIR = _env("DEFAULT_WORKDIR", "~")
PROJECTS_DIR = _env("PROJECTS_DIR", "~/Projects")

# on = when headphones/a headset are the output, also use THEIR microphone (a Bluetooth headset then switches to
# call quality while Rose listens); off = keep listening with the PC's own mic and only play through the headphones
PREFER_HEADSET_MIC = _env("PREFER_HEADSET_MIC", "on").lower() != "off"
MIC_DEVICE = _device("MIC_DEVICE")          # index or name substring, see: ./run.sh --devices
SPEAKER_DEVICE = _device("SPEAKER_DEVICE")
ECHO_GUARD = _env("ECHO_GUARD", "auto")     # auto | on | off  (on = mic muted while Rose speaks)
# on = only send audio to Gemini while you're speaking above the room's noise level (stops it reacting to noise)
NOISE_GATE = _env("NOISE_GATE", "on").lower() != "off"
# Wake word: nothing is sent to a brain until you say one of these names; he stays awake WAKE_WINDOW_S seconds after
# the last word from either side. Typing, the window's buttons and finished jobs wake him too. off = always listening.
WAKE_WORD = _env("WAKE_WORD", "on").lower() != "off"
WAKE_NAMES = [n.strip().lower() for n in _env("WAKE_NAMES", "rose,clove").split(",") if n.strip()]
WAKE_WINDOW_S = float(_env("WAKE_WINDOW_S", "40"))
# Focus mode nudges you when one of these shows up in the focused window or Chrome tab
# The search engine for "search the web" (tools.web_search): bing (default), google, duckduckgo or brave.
SEARCH_ENGINE = _env("SEARCH_ENGINE", "bing").lower()
FOCUS_DISTRACTIONS = [d.strip() for d in _env("FOCUS_DISTRACTIONS",
                      "youtube,instagram,reddit,twitter,x.com,facebook,netflix,hotstar,primevideo,9gag").split(",") if d.strip()]
# Text or voice-note Rose from your phone via your Telegram bot (TELEGRAM_BOT_TOKEN/CHAT_ID). Off by default: a bot
# token can only be polled by one program, so leave it off if another service (e.g. Hermes) reads the same bot.
PHONE_INBOX = _env("PHONE_INBOX", "off").lower() == "on"
# Away from the PC (screen locked, or pointer and window still this long): message notifications go to Telegram too.
AWAY_AFTER_MIN = float(_env("AWAY_AFTER_MIN", "10") or 10)
# Short chimes: heard you (wake), job done/failed, dictation on/off
EARCONS = _env("EARCONS", "on").lower() != "off"
EARCON_VOLUME = float(_env("EARCON_VOLUME", "0.18"))
VAD_SILENCE_MS = int(_env("VAD_SILENCE_MS", "700"))
# on = Rose decides when you have finished speaking (a pause mid-thought is not the end; see turn_taking.py);
# off = Gemini's fixed VAD_SILENCE_MS rule
SMART_TURNS = _env("SMART_TURNS", "on").lower() != "off"

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "rose"
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
TASKS_DIR = ROOT / "tasks"
