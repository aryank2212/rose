<div align="center">

<img src="notch/branding/rose-icon.svg" width="88" alt="The ROSE mark">

# ROSE

**A voice assistant for your Linux desktop that does the work itself, and asks before anything risky.**

![Status: early access](https://img.shields.io/badge/status-early%20access-fb923c)
![Linux](https://img.shields.io/badge/Linux-tested%20on%20Arch%20%2B%20Hyprland-0e0f11)
![Licence: AGPL-3.0 or commercial](https://img.shields.io/badge/licence-AGPL--3.0%20%7C%20commercial-34d399)

</div>

Say "Rose" and ask. ROSE opens apps, runs commands, checks your machines, reads your screen, uses the web
in your own Chrome, types what you dictate, and hands real coding work to a coding agent. Whatever could break
something (installing, deleting, restarting, using sudo, sending or buying on a website) waits for your yes.

![The ROSE window: a conversation, and a plan waiting for approval](docs/images/conversation.png)

<sub>Screenshots use demo data.</sub>

## What it does

- **Listens for its name.** Nothing goes to an AI until you say "Rose" (or turn the wake word off).
- **Answers out loud**, in a calm male or female voice, and shows the conversation in its window.
- **Does things on your PC**: opens apps and sites, changes volume, moves and closes windows, installs software
  with your package manager, runs commands, and tells you what happened.
- **Uses the web for you** in your own Chrome, with your logins: tabs, clicks, forms, WhatsApp Web.
- **Sees your screen** when you ask ("what's this error?"), and knows which project your terminal is in.
- **Looks after your machines**: health checks, logs and restarts on this PC and on servers you add over SSH.
- **Dictation**: speak, and it types into any app. Start a sentence with "Rose" to talk to it instead.
- **Rose Notch** (Orange): a soft orange glow at the top of the screen that speaks in sentences, and lights the
  whole screen edge when something is urgent (an approval that could break something, a call, ROSE using your
  Chrome), with Allow / Deny for anything waiting.
- **Asks first.** A plan with steps appears for anything risky, and nothing happens until you approve it by
  voice, in the window, or on Rose Notch. This is enforced by the program, not left to the AI.

![Rose Notch at the top of the screen](docs/images/notch.png)

## New in 1.1: the feature kit

Rose 1.1 is everything Rose 1.0 (CLOVE) does, plus the 86 features picked for the first Rose: 36 from rounds
two to four and 50 from the Iron Man set. They run inside Rose as the **feature kit** (`assistant/rosekit/`).
Rose finds the right one when you ask in your own words; you don't need to know the names below.

### How Rose 1.1 beats CLOVE

- **Everything CLOVE does**, working the same way: the same brains, wake word, approved plans, Rose Notch,
  Chrome control, messaging, calls, routines and memory.
- **Plus the 86 features below**, from sky tonight to a holographic HUD.
- **The same approvals for all of them.** Anything a kit feature would send, post, install, restart, commit or
  run (code Rose wrote included) becomes a plan on Rose Notch and in the window, and waits for your yes, exactly
  like CLOVE's own risky tools. One yes covers that one action; no answer in 3 minutes counts as no.
- **Owner-only switches stay yours.** The auto-texter, webcam, gestures, phone HUD, intruder photo and emergency
  contact change only when you edit the kit's settings file. No tool, voice command or message can turn them on.
- **The kit never sees your Gemini key.** It thinks with Rose's own Gemini client.
- **A broken kit feature never stops Rose.** It is switched off and listed by `./run.sh --doctor`.

### Rose herself
- Her face: an orb that shows when she's asleep, listening, thinking or talking.
- Interrupt: "stop" cuts her off.
- Correct: "no, I meant Firefox" within 30 seconds fixes the last ask.
- Undo: "undo that" puts back her last change; undoing something on your accounts asks first.
- Far-field hearing: quiet speech from across the room is brought up before it's turned into text.
- Music ducking: music goes quiet when you wake her and comes back after.
- Guest mode: family members' voices can ask safe things (time, weather, space, music); only you can do the rest.
- Moods: "coding mode" or "wind down" sets volume, brightness, music and apps in one go.

The first five live in the voice and the notch. In Rose 1.1 the kit hears and speaks through Rose's own voice
and Rose Notch, so they work as far as that voice does: talking over her, "stop" or Esc always cuts her off.

### Your day
- Ask about this: point at anything on screen and ask "what's this?".
- Clipboard history: "paste what I copied before that". Passwords and codes are never kept.
- Read aloud: reads a page or file in English, and stops when you speak.
- Daily log and search: a short journal each night; "what did I do on Tuesday?" searches your notes.
- Habits: "add a habit: run 3 km", "I ran today", and a weekly chart.
- Focus streaks: days with 25 focused minutes keep your streak.
- Expenses: payment notifications and bank statements become a spending summary.
- Tidy downloads: sorts your downloads into folders; old installers go to the trash only after your yes.
- Project snapshots: "save this setup as rose work", then "restore rose work".
- Weekly review: screen time, focus, habits, commits and loose ends, every Sunday evening.
- Laptop health: heat and battery warnings, and what uses the most power.

### Calendar and mail
- Calendar by voice: "what's on tomorrow?", "add gym on Friday at 6 pm", "move my 3 pm to 5". Every change asks first.
- Email triage: sorts unread Gmail and reads out who wants what. Replies are saved as drafts after your yes;
  the kit has no code that sends mail.

Sign in once (on your PC; the tokens stay in the kit's `secrets.env`):
`assistant/.venv/bin/python assistant/kit_cli.py google-login`

### Coding and study
- Pair programming: "why is this failing?" runs the tests, explains, and applies a fix only on your yes.
- Terminal helper: "how do I find big files?" gives the command, and runs it only if you say so.
- GitHub by voice: drafts an issue for you to check before it's posted.
- Study planner: a roadmap with quizzes.
- GSoC helper: dates, good first issues and proposal review.
- Paper explainer: arXiv or PDF papers explained at your level.
- Meeting notes: offers to record a call (asks every time) and writes the summary.

### Space, chess and the rest
- Sky tonight: visible planets, ISS passes and meteor showers.
- Daily space fact.
- Chess coach: play by voice, puzzles, and a review of your last game.
- Philosophy mode and thought experiments.
- Ambient display: time, weather, next reminder and the space picture when the laptop sits idle.
- Your message twin: drafts replies in your style; nothing goes out until you say send it and approve.
- Gestures: thumbs up for yes, a fist to stop (owner-only switch, with the webcam).
- Shared skills: browse and install community skills; each is checked first, and installing asks you.

### The Iron Man set: suit and HUD
- Holographic HUD: rings for CPU, GPU, battery, weather, time and running jobs.
- Boot sequence: "All systems online" and a short roll call.
- Welcome back: one line on what happened while you were away.
- Mission clock: deadline countdowns.
- Phone HUD: the HUD on your phone on home Wi-Fi (owner-only switch, read-only).
- Suit sounds: chimes for listening, done, warning and error (off until you turn them on).
- Personality dial: wit, formality and chattiness, with presets like "Jarvis".
- Easter eggs: hidden lines and science quotes when you finish something big.

### Protocols and agents
- Protocols: named step lists with a spoken countdown and "abort"; risky steps still ask.
- Full diagnostic: laptop, anton and the network, worst first.
- Agent squad: several jobs at once, each with a progress bar.
- Skill forge: Rose writes a new skill; it installs only on your yes.
- Self-upgrade: checks for a new version and updates only on your yes.

### Security (watch and report only)
- Threat board: failed SSH logins, new open ports and odd traffic on anton.
- Network radar: devices on your Wi-Fi, and a heads-up when an unknown one joins.
- Link and file scanner: abuse.ch lists plus local checks; only a file's hash leaves the PC.
- Scam shield: flags likely scam messages and emails.
- Intruder alert: a wrong password while you're away pings your Telegram; a photo only with both owner switches on.
- Walk-away lock: locks the laptop when your phone's Bluetooth drops out.
- Emergency phrase: sends your location to your chosen contact after a single yes.

### Make and think
- Holo workbench: spin, zoom and explode a 3D model (STL, OBJ, GLB) by voice.
- Blueprint mode: draws a diagram as you talk.
- Idea board: a live mind map.
- Knowledge graph: your projects, notes and ideas as a map you can ask about.
- Run the numbers: Rose writes a quick calculation; it runs in a sandbox after your yes.
- Voice charts: "plot my GPU temperature this week".
- Deck forge: a spoken outline becomes a slide deck (.pptx or HTML).
- Prototype maker: a landing page built and opened locally, never published.
- File finder: find files by meaning, not only by name.

### Space
- Orbit simulator: a live 3D solar system on real orbits.
- Launch control: ISRO and SpaceX countdowns.
- Satellites overhead: what's above you now, on a sky map.
- News radar: spoken headlines on space, AI and chess.

### Desktop and home
- Window choreography: arrange windows by voice and save layouts.
- Smart home link: lights, fans and plugs through Home Assistant on anton.
- Sound sense: notices the doorbell, cooker whistle or an alarm, offline (off until you turn it on).
- Clap wake: a double clap wakes Rose (off until you turn it on).
- Live captions: English captions over any video or call.
- Screen OCR: copy text from anything on screen.
- Translator lens: foreign text on screen shown in English; the voice stays English.
- Battery forecast: time left, the heaviest apps, and a power saver.
- Power bill: this month's electricity estimate for anton and the laptop.
- Body breaks: water, posture and eye breaks around focus blocks.
- Price watch: price-drop alerts; Rose never buys.

### Developer and homelab
- Project scaffolder: folders, venv and git in one line.
- CI announcer: GitHub build pass or fail, and why.
- Commit writer: commit messages and release notes; commits only on your yes, never pushes.
- Docker deck: container status and restarts on anton; restarts only on your yes.
- Log detective: reads anton's logs and explains the likely cause.
- Backup guardian: a daily check that your backups ran.

### Turning it off, settings and extras

- **Off:** put `ROSE_KIT=0` in `assistant/.env` and restart Rose. CLOVE's own tools keep working.
- **Settings and data:** `~/.config/rose/kit` (settings, owner-only switches in `settings.toml`, keys in
  `secrets.env`, readable only by you) and `~/.local/share/rose/kit`. Rose 1.0's own files are untouched.
- **Approvals:** a kit action that needs you shows as a plan card on Rose Notch and in the window. Say yes or
  no (or press Approve / Reject). While it waits, the tool keeps running in the background and Rose tells you the
  result when it's done.
- **Optional extras:** some features use heavier packages (sky positions, chart pictures, .pptx decks, screen OCR,
  webcam, PDFs). `./install.sh` offers them (default no), or run
  `assistant/.venv/bin/python -m pip install -r assistant/requirements-kit.txt`. Each feature says what it's
  missing, and `./run.sh --doctor` lists them.

## What you need

| | |
|---|---|
| **Computer** | Linux with a graphical desktop. Tested on Arch Linux (Omarchy) with Hyprland on Wayland. The assistant should work on other distributions; Rose Notch is tested on Hyprland only. |
| **Microphone and speakers** | Any; a headset works best. |
| **An AI brain** | A free Google Gemini API key ([get one here](https://aistudio.google.com/apikey)), or an NVIDIA GPU with 8 GB for the fully local brain. |
| **Chrome or Chromium** | For anything on the web. |
| **To build Rose Notch** | Rust and Node.js (the installer tells you if they're missing). |

## Install

1. Download ROSE:
   ```bash
   git clone -b rose-core https://github.com/aryank2212/rose.git ROSE
   cd ROSE
   ```
2. Run the installer and answer its questions (your name, your Gemini key, whether to start ROSE at login, and
   whether to add the feature kit's optional extras). If CLOVE is on this PC, it offers to copy CLOVE's settings
   instead, on this PC only:
   ```bash
   ./install.sh
   ```
3. Start it, or just log in again:
   ```bash
   systemctl --user start rose
   ```
4. Say **"Rose, what can you do?"**

The installer can be run again at any time; it keeps your settings.

## Windows

Rose runs on Linux today: Arch (Omarchy with Hyprland is where it's tested), and other distributions with a
graphical desktop should work. It does not run on Windows yet. What that means, honestly:

- **Rose herself (CLOVE's code) is Linux-only.** The installer stops on other systems, `run.sh` is a bash script,
  audio and calls use PulseAudio or PipeWire tools (`pactl`, `pacat`, `parec`), autostart is a systemd user service,
  typing and screenshots use Wayland or X11 tools, and Rose Notch is tested on Hyprland only.
- **The feature kit is ready for Windows.** It keeps its files in `%APPDATA%\Rose\kit` and
  `%LOCALAPPDATA%\Rose\kit`, has a Windows desktop backend, and its tests load every kit skill with Windows'
  platform checks. Linux-only parts (like reaching anton over ssh) say what's missing instead of crashing. But it
  runs inside Rose, so you can use it on Windows only once Rose herself runs there.
- **WSL** is not tested.
- If you need a Rose on Windows now, the first Rose (0.3.2, branch `main`) has a Windows installer, without
  CLOVE's features.

## Everyday use

| To | Do |
|---|---|
| Talk to ROSE | Say "Rose", then your request. |
| Stop it speaking | Press Esc, or click the mark. |
| Open the ROSE window | The app grid (**ROSE**), or Rose Notch. |
| Approve or reject a plan | Say yes or no, or press Approve / Reject in the window or on Rose Notch. |
| Dictate into any app | Say "start dictation"; "stop dictation" ends it. |
| Fold or unfold Rose Notch | Ctrl+Alt+N |
| Open the command palette | Ctrl+K in the window |

Every setting is in the window under **Preferences**, and in Rose Notch under **General** and **Shortcuts**.

## Privacy

- **What leaves your PC**: with the Gemini or Hybrid brain, what you say after the wake word (as audio or
  text) goes to Google's Gemini API under your own key, with the title of the focused window and, for a terminal,
  its folder and git branch. Screenshots are sent only when you ask ROSE to look at the screen.
  With the Qwen brain, everything stays on this PC.
- **Before the wake word**: listening for "Rose" happens on this PC. Nothing is sent before you say it.
- **Keys and passwords** stay in `assistant/.env` on your PC (the feature kit's own in
  `~/.config/rose/kit/secrets.env`), readable only by you, and are never shown in the window.
- **Logs and memory** are kept in `~/.local/state/rose/` on your PC. There is no telemetry and no account.

## Remove ROSE

```bash
assistant/scripts/install_autostart.sh --remove      # stop it starting at login
rm -f ~/.local/bin/rose-notch ~/.local/bin/rose-notch-hook ~/.config/autostart/ROSE.desktop
rm -rf ~/.local/state/rose ~/.config/rose-notch ~/.local/share/rose-notch   # settings, logs, memory
rm -rf ~/.config/rose/kit ~/.local/share/rose/kit ~/.cache/rose/kit       # the feature kit's settings and data
```
Then delete the ROSE folder. In Chrome, remove the **Rose Hands** extension.

## Licence

ROSE is dual-licensed:

- **[AGPL-3.0](LICENSE)**: free to use, change and share, as long as anything you distribute or run as a
  service is released under the same licence, with its source code.
- **Commercial licence**: for products and services that can't follow the AGPL. See [COMMERCIAL.md](COMMERCIAL.md).

Rose Notch (`notch/`) is a fork of [Coucou](https://github.com/Louis-CFM/coucou) by Louis Raillé and stays under
its [MIT licence](notch/LICENSE). Coucou's name, character, icon and sounds belong to its author and are not part
of ROSE, which uses its own. Third-party notices: [NOTICE.md](NOTICE.md).

## More

- [The full guide](docs/GUIDE.md): every feature, the three brains, calls, routines, and the code map.
- [Design](docs/DESIGN.md): the colours, type and shapes shared by every part of ROSE.
- [Rose Notch](notch/README.md): what it is and how to build it.
- [Security](SECURITY.md) · [Changes](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

**Status**: early access, 1.1.0. Tested on one setup (Arch Linux with Hyprland and an NVIDIA GPU). Please report
what doesn't work in [Issues](https://github.com/aryank2212/rose/issues).
