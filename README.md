# Rose

Rose is a voice assistant for your laptop, written from scratch as the next
step after CLOVE. She runs on Arch, Debian, Ubuntu, Fedora and other Linux
systems (Hyprland, GNOME, KDE or X11) and on Windows 10 and 11.

On your laptop she only hears and speaks English. To other people, on
WhatsApp and Instagram, she can write like you: English or Hinglish,
depending on how you usually write to that person.

## What's better than CLOVE

| CLOVE | Rose |
|---|---|
| Stayed silent after "mute yourself" then "wake up", but kept listening and replying in text | One voice state for everything. While muted she only checks for "wake up", and nothing reaches the AI. "Wake up" brings her voice back, every time (tested). |
| Read WhatsApp and Instagram notifications aloud and said "done" instead of talking | Messages wait. At a pause she says one line ("3 new messages, want them?") and reads them only if you say yes. |
| Hindi and Hinglish could reach the laptop voice | English-only speech models, plus a check on every sentence before it's spoken. Hinglish drafts stay on screen. |
| WhatsApp sends weren't checked | GOWA first, WhatsApp Web extension as backup. A send counts only with a message id, and Rose checks it appears in the chat. A timeout is never retried another way, so no double messages. |
| Instagram contacts were forgotten and matched exactly | Contacts live in a database, are matched loosely ("riya" finds riya.sharma_), and expired tokens are explained. |
| The AI could switch on the auto-reply | Auto-texter, webcam and reply style change only in the settings window or the settings file. No voice command, message or tool can touch them. |
| Answers waited for the whole reply | She starts speaking the first sentence while the rest is still being written, and stops when you talk over her. |

## Install

Linux, one line:

```
curl -fsSL https://raw.githubusercontent.com/aryank2212/Rose/main/install/install.sh | bash
```

Windows, in PowerShell:

```
irm https://raw.githubusercontent.com/aryank2212/Rose/main/install/install.ps1 | iex
```

From a clone, run `install/install.sh` or `install\install.ps1`. Both ask before
installing system packages and before setting Rose to start when you log in.

Then:

1. `rose settings` to add your Gemini key (Keys tab) and check your settings.
2. `rose check` to see what's working.
3. `rose enroll` so Rose only obeys your voice (optional).
4. `rose` to start her. Say "Rose" and talk.

## Talking to Rose

- "Rose" wakes her. "Rose, open Firefox" works in one go.
- After she answers she keeps listening for 8 seconds, so you can carry on without the wake word.
- "Stop" cuts her off. Talking over her does too.
- "Mute yourself" mutes her completely. "Wake up" brings her back.
- When she asks before something risky, say "allow" or "deny", or press the buttons on the notch or on your phone.

## Messaging

**WhatsApp** uses [GOWA](https://github.com/aldinokemal/go-whatsapp-web-multidevice),
running on your laptop or homelab at `http://127.0.0.1:3000` by default. Set its
webhook to `http://127.0.0.1:8766/gowa` so Rose sees incoming messages.

The **WhatsApp Web backup**: open `chrome://extensions`, turn on Developer mode,
press Load unpacked and pick `extension/whatsapp-web`. Run `rose pair` and put
the port and code into the extension's options.

**Instagram** uses the Instagram API with Instagram Login. Put your token in
the Keys tab. For incoming messages, point your app's webhook at
`/instagram` on port 8766 through a tunnel, with `INSTAGRAM_APP_SECRET` and
`INSTAGRAM_VERIFY_TOKEN` set.

**Writing like you**: export a chat (WhatsApp: Export chat, without media;
Instagram: Download your information, JSON) and run
`rose import-chats path/to/chat.txt --me "Your Name"`. Rose learns whether you
write English or Hinglish to that person, how long your messages are and how
you sign off.

The **auto-texter** is off. Only you can switch it on, in `rose settings`,
and it only answers the people you list there.

## Everything else

Native desktop control, screen help ("what's this error?"), dictation into any
window, handing coding tasks to Claude Code, knowing your project and running
its tests, anton's status and the Traze watcher for containers and tunnels,
teach-by-doing routines, rewind your day, focus guard, your phone as a remote
through your own Telegram bot, NASA's picture of the day and the ISS, a morning
brief and a night wrap, reminders, and a self-check.

Every action that installs, deletes, sends, restarts or runs a risky command
waits for your Allow. Everything Rose does is written to an activity log.

## Your own skills

Drop a Python file into `~/.config/rose/skills` (Windows:
`%APPDATA%\Rose\skills`). Rose loads it within a few seconds:

```python
from rose.core.skills import Skill
from rose.core.tools import tool

class Coffee(Skill):
    name = "coffee"

    @tool("coffee_timer", "Start a 4 minute coffee timer.")
    async def coffee_timer(self):
        self.ctx.later(240, "Your coffee is ready.")
        return "Timer set for 4 minutes."
```

## Where things live

| | Linux | Windows |
|---|---|---|
| Settings, keys, skills | `~/.config/rose` | `%APPDATA%\Rose` |
| Messages, routines, rewind, log | `~/.local/share/rose` | `%LOCALAPPDATA%\Rose` |

Keys stay in `secrets.env`, readable only by you, and are never in the code.

## Development

```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```
