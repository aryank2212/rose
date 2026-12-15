# Changes

## 1.1.1 · Rose (15 December 2026)
- **Gemini Live connects again.** `google-genai` 3.x talks to the v1 API, where Live is missing, so Rose said the brain was not connected. `requirements.txt` now pins `google-genai>=2.32,<3`, the version CLOVE runs.
- `./run.sh --list-models` no longer drops its client mid-listing.

## 1.1.0 · Rose (15 December 2026)
- **The feature kit: 86 more features.** The 36 from the first Rose's rounds two to four and its 50 Iron Man features run inside Rose, beside everything CLOVE does (which works as before). Rose reaches them through two tools, `kit_find` and `kit_run`, so her tool list stays small. The full list is in the README.
- **Same approvals.** Anything a kit feature would send, post, install, restart, commit or run becomes a plan on Rose Notch and in the window and waits for your yes. One yes covers one action; no answer in 3 minutes is a no. The owner-only switches (auto-texter, webcam, gestures, phone HUD, intruder photo, emergency contact) change only in the kit's settings file.
- **Its own folders:** `~/.config/rose/kit` and `~/.local/share/rose/kit`. The kit never reads Rose's `.env` or the Gemini key; it thinks with Rose's Gemini client. `ROSE_KIT=0` in `.env` turns it off.
- **Packages:** httpx, aiohttp, psutil and python-chess join `requirements.txt`. Heavier optional ones are in `requirements-kit.txt`; `./install.sh` offers them (default no) and installs them one by one. A feature whose package is missing says so instead of crashing.
- **Doctor:** `./run.sh --doctor` shows the kit's folders, loaded and failed skills, and which optional extras and programs are missing. It prints no secrets.
- **Google sign-in for the kit's calendar and mail:** `assistant/.venv/bin/python assistant/kit_cli.py google-login`.
- **Tests:** `tests/run_all.sh` also runs the kit's pytest suite.
- **Windows:** the kit's paths and platform checks work on Windows, but Rose herself still runs on Linux only. The README's Windows section says what works where.

## 1.0.0 · Rose (15 December 2026)
- **ROSE is CLOVE, renamed.** Everything CLOVE does comes along, and it works the same way: the Gemini Live brain that hears, thinks and speaks in one stream, the local Qwen, Hybrid and Backup brains, the wake word, plans you approve, the Notch, Chrome control, WhatsApp and Instagram, calls, routines, memory, screen vision, dictation, machines, friends and coding agents.
- **Rose is the default voice** (Aoede on Gemini, af_bella on the local brain). Say "switch to Clove" for the male voice. ROSE answers to "Rose" or "Clove".
- **Its own name everywhere**, so it can sit next to CLOVE on one PC without sharing files: `rose.service`, `~/.local/share/rose`, `~/.local/state/rose`, `ROSE_*` settings, Rose Notch and the Rose Hands extension. Run one of them at a time: both use the same ports, and CLOVE also answers to "Rose".
- **The installer can copy CLOVE's settings** (your Gemini key included) into ROSE's `assistant/.env`, file to file on your PC, without printing them. That file stays out of git.

## Unreleased · Ask before replying
- **No more burst of replies after a restart.** Chrome shows every unread WhatsApp notification again when it starts, and ROSE used to open a tab and answer each one, even people you had already answered. Messages that arrive together are now looked at together, and every chat is read first: if your own message is the last one there, nothing is sent (WhatsApp now does what Instagram already did).
- **Reply mode: Smart, Always ask or Automatic** (Preferences › Replies, or say "ask me first before replying", "smart replies", "reply automatically"). Smart, the default, answers a fresh message by itself but asks who to reply to after ROSE or Chrome starts, when several people write at once, or after you've been away a while (`reply_ask_after`, 30 minutes). Automatic keeps the old behaviour, one chat at a time.
- **Answer by voice, on the Today page or on Telegram.** "Reply to 1 and 3", "reply to all", "reply to Sam: on my way", "skip all". The Today page shows **Who should I reply to?** with Reply and Skip for each person; away from the PC, the question goes to your Telegram bot and you answer through Hermes.
- The control socket takes `reply mode ask|smart|auto`, `reply choose <who>` and `reply skip <who>`.
- The window: a Replies card in Preferences, app badges and softer cards on Today, a little press and lift on buttons and cards.

## 0.2.1 · Orange, Instagram fixes (1 December 2026)
Found by trying Instagram Web against the real site, which the test pages could not show:
- **Opening a chat on Instagram** reported "couldn't open that chat" although it had opened (Instagram changes the address without loading a page, which the extension read as a navigation). It now looks at where the click landed.
- **Chats with an older last message** ("Sun 19:28") were not listed; the open chat's name is now read from its header (the call buttons), so asking for a chat that is already open just works.
- **Sending is safer.** `ig_send` refuses unless a chat is open (the inbox has boxes of its own, such as notes) and, when told who it is for, refuses if another chat is open. Auto-replies pass the sender's name.
- **An updated extension replaces the copy a page already holds.** A tab opened before an update kept the old page script (same version number) and ignored new commands; the script now carries the build too.
- Rose Hands 3.10.1.

## 0.2.0 · Orange (1 December 2026)

### Voice: wake word, mute word, observation mode
- Say **"wake up"** in any sentence and ROSE wakes (it unmutes her and she does anything else the sentence asked). Say **"mute"** on its own ("Rose, mute", "mute yourself") and she mutes. Both are read on this PC, in your voice.
- **Muted is observation mode.** It looks and sounds muted (no sound, no captions, the notch says muted), but ROSE still hears you, learns from it and thinks of replies nobody hears. She does no tasks and a "yes" is not taken as approval. What came in while muted is told once on wake. Preferences > "Observe while muted" turns this off, and mute is deaf again.
- **Waits through pauses** is a setting now (Preferences: quick, normal, patient).
- **"What did you pick up while I was muted?"**: a recap by topic. The Today page also shows **Heard while muted** (with Clear), **Learned lately** and **Tomorrow**.
- **Your own words**: "learn the word Jellyfin", "when you hear Clowe I mean Rose". Fixes apply to what she heard at once.
- **Instagram replies like WhatsApp**: a DM that only came as a notification is answered through Instagram Web in Chrome. Nothing is sent if the opened chat is not the sender's, or if his own message is the last one.
- **"Open Instagram" just opens it.** She no longer hunts the screen or says there is no such app: websites like Instagram, YouTube and Gmail open in Chrome, "Instagram inbox" opens the inbox, and "reply on Instagram" opens the chat and sends.
- **Speaker-aware microphone.** ROSE listens to what goes to the speakers (the output's monitor, in memory only) and an echo canceller takes it out of what the microphone hears, so a video's talking, lyrics or a call's other side are not taken for you. Your own voice stays, even over the sound. About 14 dB of the sound is gone within seconds on this PC. Preferences > "Speaker-aware microphone" (or SPEAKER_AWARE=off) turns it off.
- **A stronger Chrome extension (Rose Hands 3.10).**
  - Finding things: clicks and typing find the closest match when the exact words aren't there (a typo, accents, symbols, the words in another order), and say "closest match". A message box with no name is the composer; a search box with no name is the search input. When nothing matches, the error lists what is nearest.
  - Staying connected: a heartbeat notices a dead link and reconnects at once; pages wake the extension's sleeping worker as you look at them (wake.js); a reconnect attempt that hangs is dropped. ROSE waits up to 35 s for a sleeping extension (it used to give up after 15 s and then refuse for a minute), and a read or open that was cut off by a restart is asked again, while a click is never repeated.
  - Staying current: ROSE compares a fingerprint of the extension's files with the folder, so a change that kept the version number is loaded too, once per build (no reload loops). Chrome had been running an old copy from another folder; it now loads this one.
  - WhatsApp and Instagram Web: found by what things are called and where they sit when their markup changes (chat list on the left, the composer lowest on the right, Instagram's chats are buttons with a time); a name with emoji or brackets finds its chat, and a chat that is not the one asked for is never written to; with two tabs of one site the one in front is used; "No tab with id" is retried once. `ig_inbox` lists the inbox without opening a chat, so nobody is told it was seen.
  - One permanent folder: Rose Hands is copied to `~/.local/share/rose/chrome_extension` and kept equal to the checkout, so Chrome keeps working when a checkout moves, is merged, or sits on a drive that mounts late. `assistant/install_extension.sh` sets it up once (Chrome insists on a click); ROSE says so until Chrome uses it.
- **Quieter reconnects**: ROSE starts the next voice session herself in a quiet moment, before Gemini ends this one mid-sentence.
- ROSE waits longer through pauses (TURN_PATIENCE) and ignores "don't mute yourself".

**Orange is a new Rose Notch.** The old island (pills, cards, a character, a hub bar) is replaced by something
that only speaks when it has something to say, and gets out of the way the rest of the time.

- **A glow and a sentence.** At rest there is only a thin orange edge at the top of the screen, fading into dark.
  Everything ROSE says appears as one plain sentence under it: replies, messages, a coding agent that finished, a
  job that ended, a server that is down. Move the cursor to the top edge for the time, the date, what is live and
  Mute / Open ROSE.
- **The Frame.** When it is urgent, the whole screen edge glows: amber for an urgent approval (restarting,
  deleting, `sudo`, a force push, anything ROSE's own plans ask for), green for a call, orange while ROSE is
  using your Chrome. It is its own click-through window, so it never gets in the way of what is under it. Routine
  approvals stay quiet: the sentence, the command, Deny and Allow.
- **Timers are a paper tag** that swings down with the time, then goes.
- **Listening is one small line** at the top: what ROSE hears.
- **ROSE says when it is driving your browser** (`assistant/browser_bridge.py` now tells the notch while it
  clicks, types or opens pages, and when it lets go six quiet seconds later), with Take over and Stop.
- **Removed from the notch window**: the pill row and the live cards, the chat and drop zone, Spotify and
  the agenda, GitHub and the usage pages, the phone link, the circle of unread apps and the wardrobe. They were
  upstream's and no longer fit one notch that stays quiet. The ROSE window still has Assistant, Activity,
  Systems and Preferences, and the old code stays in `notch/src` for the ROSE window and for upstream merges.
- **ROSE's colours and type are unchanged** (`docs/DESIGN.md`).

- **The ROSE island is now Rose Notch**, everywhere you see or type it: the app and its settings, the commands
  `rose-notch` and `rose-notch-hook`, the `notch/` folder, and the folders in `~/.config` and `~/.local/share`.
  On first start it moves the old folders and saved keys across, and hooks set up before the rename keep working.
- The phone link uses upstream's pairing link (`coucou://pair`) and relay key label again, which the phone app
  expects; 0.1.0 had renamed them by mistake. Not yet tried with a phone.

## 0.1.0 (early access)

The first packaged release of ROSE: the assistant and Rose Notch in one repository.

- **Assistant**: three brains (Gemini Live, Hybrid, local Qwen), wake word, approvals enforced in code, dictation,
  screen reading, web control in Chrome, machines over SSH, coding agents with fallback, routines and day memory.
- **The ROSE window**: Conversation, Activity, Systems and Preferences, in Rose Notch's look; shown inside
  Rose Notch's window when it is installed.
- **Rose Notch**: rebranded fork of Coucou with ROSE's own mark, icon and sounds; ROSE's own pill with Allow /
  Deny; chat with ROSE; stays on screen; Assistant pages.
- **Starts with your session**: a systemd user service, and Rose Notch's login item.
- **Installer** (`install.sh`) for a fresh PC.
- **Desktop support**: window control and package installs for Hyprland and pacman, apt, dnf and zypper; the
  prompt describes the real OS and desktop instead of assuming one.
