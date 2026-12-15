"""First-run setup for a friend build of ROSE (and any time after, to change something):

    assistant/.venv/bin/python assistant/friend_setup.py

Asks for your name, how ROSE should speak of you, your own Gemini key, an optional backup key of your own, the voice
and wake names, and whether ROSE may use sudo on this PC. Everything is written to assistant/.env on this PC only
(readable by you alone). Press Enter to keep what is already set. Nothing here is sent anywhere.
"""
import getpass
import os
import re
import sys
from pathlib import Path

ENV = Path(__file__).resolve().parent / ".env"
PROVIDERS = {"1": ("groq", "Groq", "https://console.groq.com/keys"),
             "2": ("openrouter", "OpenRouter", "https://openrouter.ai/settings/keys"),
             "3": ("custom", "another OpenAI-compatible provider", "")}


def read_env(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def get(lines: list[str], key: str) -> str:
    for line in lines:
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip()
    return ""


def put(lines: list[str], key: str, value: str) -> list[str]:
    """Set KEY=value, replacing the line (or a commented example of it), else adding it at the end."""
    value = value.replace("\n", " ").strip()
    for i, line in enumerate(lines):
        if line.startswith(key + "=") or re.match(rf"#\s*{re.escape(key)}=", line):
            lines[i] = f"{key}={value}"
            return lines
    return lines + [f"{key}={value}"]


def clean(text: str, allowed: str = r"A-Za-z0-9 ._,'()-") -> str:
    return re.sub(rf"[^{allowed}]", "", text).strip()


def ask(prompt: str, current: str = "", secret: bool = False) -> str:
    shown = ("(set, Enter keeps it)" if current else "") if secret else (f"[{current}]" if current else "")
    full = "  " + " ".join(x for x in (prompt.strip(), shown) if x) + ": "
    answer = getpass.getpass(full) if secret else input(full)
    return answer.strip() or current


def write(lines: list[str]):
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(ENV, 0o600)


def main() -> int:
    if not sys.stdin.isatty():
        print("Run this in a terminal: it asks a few questions.")
        return 1
    lines = read_env(ENV)
    if not lines:
        sample = ENV.with_name("friend.env")
        lines = read_env(sample) or read_env(ENV.with_name(".env.example"))
    maker = get(lines, "OWNER_NAME") or "a friend"
    print(f"\nROSE setup. This build was made for you by {maker}; it sends nothing back to them.\n")

    lines = put(lines, "USER_NAME", clean(ask("Your first name", get(lines, "USER_NAME")), r"A-Za-z -"))
    pr = ask("How should ROSE speak of you: he, she or they", get(lines, "USER_PRONOUNS") or "he").lower()
    lines = put(lines, "USER_PRONOUNS", pr if pr in ("he", "she", "they") else "he")
    about = ask("One line about you for replies ROSE sends for you (e.g. a design student in Pune)",
                get(lines, "ABOUT_USER"))
    lines = put(lines, "ABOUT_USER", clean(about)[:160])

    print("\n  ROSE thinks with Google's Gemini. Use your own free key: https://aistudio.google.com/apikey")
    key = ask("Your Gemini API key", get(lines, "GEMINI_API_KEY"), secret=True)
    lines = put(lines, "GEMINI_API_KEY", clean(key, r"A-Za-z0-9_-"))

    print("\n  Backup brain (optional): your OWN key for a second provider, used when Gemini's free quota runs out.")
    print("    1 Groq   2 OpenRouter   3 another OpenAI-compatible provider   Enter: skip")
    pick = input("  Which one: ").strip()
    if pick in PROVIDERS:
        name, label, url = PROVIDERS[pick]
        if url:
            print(f"  Get a key at {url}")
        lines = put(lines, "BACKUP_PROVIDER", name)
        lines = put(lines, "BACKUP_LABEL", clean(label if pick != "3" else ask("A short name for it", "Backup"))[:20])
        if pick == "3":
            lines = put(lines, "BACKUP_BASE_URL", clean(ask("Its base URL (ends in /v1)", get(lines, "BACKUP_BASE_URL")),
                                                        r"A-Za-z0-9:/._-"))
        lines = put(lines, "BACKUP_API_KEY", clean(ask(f"Your {label} key", get(lines, "BACKUP_API_KEY"), secret=True),
                                                   r"A-Za-z0-9_.:-"))
        lines = put(lines, "BACKUP_MODEL", clean(ask("Model to use (one that supports tool calls)",
                                                     get(lines, "BACKUP_MODEL")), r"A-Za-z0-9:/._-"))

    voice = ask("\n  Voice: rose (female) or clove (male)", get(lines, "ASSISTANT_VOICE") or "rose").lower()
    lines = put(lines, "ASSISTANT_VOICE", voice if voice in ("clove", "rose") else "rose")
    wake = ask("Wake names, comma separated", get(lines, "WAKE_NAMES") or "rose,clove")
    lines = put(lines, "WAKE_NAMES", clean(wake.lower(), r"a-z, ") or "rose,clove")

    print("\n  Full control of this PC: ROSE can run sudo for installs and system changes, and asks you before")
    print("  anything risky. It needs your sudo password, kept in assistant/.env (only you can read it).")
    if input("  Turn on full control? [y/N] ").strip().lower().startswith("y"):
        pw = getpass.getpass("  Your sudo password (hidden): ")
        quoted = f"'{pw}'" if "'" not in pw else '"' + pw.replace("\\", "\\\\").replace('"', '\\"') + '"'
        lines = put(lines, "SUDO_PASSWORD", quoted)
    write(lines)
    print(f"\n  Saved to {ENV} (only you can read it). Change anything later by running this again,"
          " or in ROSE's Preferences.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
