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
webhook to `http://127.0.0.1:8766/gowa` so Rose sees incoming messages, and give
GOWA a webhook secret (`WHATSAPP_WEBHOOK_SECRET`). Put the same value in
`GOWA_WEBHOOK_SECRET` in `secrets.env`: Rose refuses `/gowa` calls without a
valid signature, and refuses all of them while that secret is empty. The
messaging server answers only to `127.0.0.1:8766` or `localhost:8766`, so point
GOWA at one of those (not a LAN or Docker host name).

The **auto-texter** answers only people on its list by number (or Instagram
username), or by a name you gave them yourself. The name someone sets on their
own WhatsApp profile never counts.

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

## New in 0.2

**Rose herself**
- **Her face:** an animated orb on the notch that shows when she's asleep, listening, thinking or talking.
- **Interrupt and correct:** say "stop" to cut her off, or "no, I meant Firefox" within 30 seconds to fix the last ask.
- **Undo:** "undo that" puts back her last change (volume, brightness, apps, moods, moved files, code fixes, calendar changes). Undoing something on your accounts asks first.
- **Far-field hearing:** quiet speech from across the room is brought up before it's turned into text.
- **Music ducking:** music goes quiet when you say the wake word and comes back after.
- **Guest mode:** record a family member's voice with `rose enroll --name Maa`, turn guest mode on, and they can ask safe things (time, weather, space, music). Only you can do anything else.
- **Moods:** "coding mode" or "wind down" sets the volume, brightness, music and apps for that mood in one go.

**Your day**
- **Ask about this:** point at anything on screen and ask "what's this?".
- **Clipboard history:** "paste what I copied before that". Passwords and codes are never kept.
- **Read aloud:** reads a page or file in English, and stops when you speak.
- **Daily log and search:** Rose writes a short journal each night; "what did I do on Tuesday?" and "find that note about tunnels" search your notes and messages.
- **Habits:** "add a habit: run 3 km", "I ran today", a weekly chart on screen, and what's left in the morning brief.
- **Focus streaks:** days with 25 focused minutes keep your streak, shown on the notch.
- **Expenses:** payment notifications and bank statements become a spending summary by category.
- **Tidy downloads:** sorts your downloads folder into folders, and offers to clear old installers to the trash.
- **Project snapshots:** "save this setup as rose work", then "restore rose work" reopens apps, the terminal folder, changed files and Firefox tabs.
- **Weekly review:** every Sunday at 7 PM, your screen time, focus, habits, commits and loose ends.
- **Laptop health:** heat and battery warnings before they become a problem, and what is using the most power.

**Calendar and mail** (sign in once with `rose google-login`)
- **Calendar by voice:** "what's on tomorrow?", "add gym on Friday at 6 pm", "move my 3 pm to 5". Every change waits for your Allow.
- **Email triage:** sorts unread Gmail into people, codes, bills and newsletters and reads out who wants what. Replies are saved as drafts after your Allow. Rose has no code that sends mail.

**Coding and study**
- **Pair programming:** "why is this failing?" runs the tests, explains, and offers a fix that's applied only on your Allow.
- **Terminal helper:** "how do I find big files?" gives the command for your system, and runs it only if you say so.
- **GitHub by voice:** drafts an issue for you to check before it's posted.
- **Study planner and GSoC helper:** a roadmap with quizzes, plus GSoC dates, good first issues and proposal review.
- **Paper explainer:** arXiv or PDF papers explained at your level, then questions about them.
- **Meeting notes:** offers to record a call (asks every time) and writes the summary.

**Space, chess and the rest**
- **Sky tonight:** visible planets, ISS passes over you and meteor showers.
- **Daily space fact** in the morning brief, or any time.
- **Chess coach:** play Stockfish by voice, Lichess puzzles, and a review of your last game.
- **Philosophy mode** and thought experiments to argue about.
- **Ambient display:** the time, weather, your next reminder, focus streak and the space picture when the laptop sits idle.
- **Your message twin:** drafts replies in your style as messages come in; nothing goes out until you say send it and Allow.
- **Gestures:** thumbs up to say yes, a fist to stop. Off until you turn on both the webcam and gestures yourself.
- **Shared skills:** browse and install community skills; each is checked first and refused if it runs programs, opens network connections or reads your keys.

Some features need an optional package. `rose check` lists which are missing,
and `pip install "rose[all]"` installs them all.

## Fixed in 0.3.2

Two more full review rounds found 35 more problems, and all of them are fixed:

- Only a short list of read-only shell commands runs without your Allow. Paths, globs, `~`, PowerShell sub-commands and commands that show secrets all ask first.
- Running a project's tests now asks first, because tests run that project's own code.
- Plugins and forged skills can't hide code behind an unusual file encoding.
- The auto-texter answers only numbers or Instagram handles you list, never a name someone gave themselves, and the Allow prompt shows the last digits of a number when the name came from the sender.
- Saying "allow" aloud, or tapping Allow on your phone, now reaches the right request instead of timing out or approving a different one.
- The WhatsApp extension checks the open chat correctly for names in Hindi and other scripts.
- "In 1.5 hours", "tonight at 8" and "move my 3pm to 5pm" now land at the right time.
- The local messaging server needs its webhook secret and refuses requests from other sites.
- Tidying Downloads shows you the exact plan before you allow it and never overwrites a file.
- Undo tells you when it couldn't undo something.
- Screen translation reads non-English text again.
- Smaller fixes to the phone HUD, webcam, contacts, homelab tunnels, charts and version checks.

## Fixed in 0.3.1

A full code review of 0.3.0 found 30 problems, and all of them are fixed:

- Rose's pages moved to ports 8770 and 8771, so they no longer clash with the messaging bridge on 8766.
- Settings that take a number now accept whole numbers like `volume = 1`, instead of refusing to start.
- Run-numbers code can no longer read files outside its sandbox, and a dangerous command is refused even when Rose wrote it.
- Skill Forge and the plugin store check new code more strictly, and Self-upgrade only pulls Rose's own repository.
- Deleting an idea no longer removes the whole branch by mistake, and you can undo it.
- Screen reading stays on the laptop when Tesseract is installed, instead of sending screenshots out.
- Charts count days correctly, and the CPU temperature chart has real data.
- Rose's pages refuse requests addressed to other host names and escape page titles.
- Mail that was already unread when Rose starts isn't announced as new.
- Rose reads only the first line of a long request aloud and shows the rest on screen.
- Smaller fixes to the HUD, personality, intruder alert, price watch, prototype maker, scaffolder and window layouts.

## New in 0.3: the Iron Man set

Fifty features inspired by the suit's assistant. Anything that sends, posts, installs, restarts,
commits or runs code Rose wrote still waits for your Allow.

**Suit and HUD**
- Holographic HUD: see-through overlay with rings for CPU, GPU, battery, weather, time and running jobs ("Rose, show the HUD").
- Boot sequence: "All systems online" plus a short roll call when Rose starts.
- Welcome back: one line on what happened while you were away.
- Mission clock: big deadline countdowns on the notch and the HUD.
- Phone HUD: your phone shows the HUD on home Wi-Fi (owner-only switch `phone_hud`, keyed link, read-only).
- Suit sounds: chimes for listening, done, warning and error.
- Personality dial: wit, formality and chattiness, by voice, with presets like "Jarvis".
- Easter eggs: hidden lines and real science quotes when you finish something big.

**Protocols and agents**
- Protocols: named step lists with a spoken countdown and "abort"; risky steps still ask.
- Full diagnostic: laptop, anton and the network, read out worst first.
- Agent squad: several jobs at once, each with a progress bar.
- Skill forge: Rose writes a new skill; it installs only on Allow.
- Self-upgrade: checks this repo for a new version and updates only on Allow.

**Security** (watch and report only; nothing is blocked or changed)
- Threat board: failed SSH logins, new open ports and odd traffic on anton.
- Network radar: devices on your Wi-Fi, with a heads-up when an unknown one joins.
- Link and file scanner: abuse.ch lists plus local checks; only a file's hash leaves the laptop.
- Scam shield: flags likely scam messages and emails Rose already receives.
- Intruder alert: a wrong password while you're away pings your Telegram; a photo only with both owner switches on.
- Walk-away lock: locks the laptop when your phone's Bluetooth drops out.
- Emergency phrase: sends your location to your chosen contact after a single yes.

**Make and think**
- Holo workbench: spin, zoom and explode a 3D model (STL, OBJ, GLB) by voice.
- Blueprint mode: draws a diagram as you talk.
- Idea board: a live mind map.
- Knowledge graph: your projects, notes and ideas as a map you can ask about.
- Run the numbers: Rose writes a quick calculation, you Allow it, it runs in a sandbox and can graph.
- Voice charts: "plot my GPU temperature this week", "graph my spending".
- Deck forge: a spoken outline becomes a slide deck (.pptx or HTML).
- Prototype maker: a landing page built and opened locally; never published.
- File finder: find files by meaning, not only by name.

**Space**
- Orbit simulator: a live 3D solar system on real orbits.
- Launch control: ISRO and SpaceX countdowns and alerts.
- Satellites overhead: what's above you now, on a sky map.
- News radar: spoken headlines on space, AI and chess (also in the morning brief).

**Desktop and home**
- Window choreography: arrange windows by voice and save layouts.
- Smart home link: lights, fans and plugs through Home Assistant on anton.
- Sound sense: notices the doorbell, cooker whistle or an alarm, offline.
- Clap wake: a double clap wakes Rose (off until you turn it on).
- Live captions: English captions over any video or call.
- Screen OCR: copy text from anything on screen.
- Translator lens: foreign text on screen shown in English; the voice stays English.
- Battery forecast: time left, the heaviest apps, and a power saver.
- Power bill: this month's electricity estimate for anton and the laptop.
- Body breaks: water, posture and eye breaks around focus blocks.
- Price watch: price-drop alerts; Rose never buys.

**Developer and homelab**
- Project scaffolder: folders, venv and git in one line.
- CI announcer: GitHub build pass or fail, and why.
- Commit writer: commit messages and release notes; commits only on Allow, never pushes.
- Docker deck: container status and restarts on anton; restarts only on Allow.
- Log detective: reads anton's logs and explains the likely cause.
- Backup guardian: a daily check that your backups ran.

Optional extras for some of these: `pip install "rose-assistant[iron]"` (psutil, ephem, matplotlib,
python-pptx, pytesseract, opencv-python). Each feature tells you what it's missing.

## Your own skills

Drop a Python file into `~/.config/rose/skills` (Windows:
`%APPDATA%\Rose\skills`). Rose loads it within a few seconds. Shared skills
you install by voice go in its `plugins` folder; `rose plugins` lists them.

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
