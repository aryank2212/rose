# ROSE: the full guide


_Paths below are relative to `assistant/`. The short version is the [README](../README.md)._
A voice butler duo for this PC. **Clove** is the male voice, **Rose** is the female voice - switchable any time by saying "switch to Rose" or "switch to Clove". One of two **brains** does the everyday work itself (apps, bookmarks, files, notes and small scripts, volume,
music, reminders, questions) and only hands genuinely complex work to **Claude Code** in a terminal or
**Claude in Chrome**, then tells you how it went. The brains: **Gemini Live** (cloud: fast, best quality) and
**Qwen 3.8 27B** (runs on this PC: private, works offline, slower). Switch between them any time.

## Run

```bash
./run.sh            # in a terminal; normally it already runs as a service (below)
./run.sh --text     # no mic/speaker, type in the window
./run.sh --devices  # list audio devices (for MIC_DEVICE / SPEAKER_DEVICE in .env)
./run.sh --doctor   # checks key, audio, Chrome extension, Qwen, OpenCode, memory - and says how to fix each
tests/run_all.sh    # all tests; safe while Rose runs (temp memory file, isolated Chrome on port 8799)
```

Put your key in `.env` (`GEMINI_API_KEY=...`, see `.env.example` for every setting). Launching again while it runs
just brings the window back; it never runs twice. Started from a terminal, closing its window quits it.

### Starting with your session

`scripts/install_autostart.sh` installs the systemd user service `rose` (in `~/.config/systemd/user`): ROSE starts
when you log in, with no window and no terminal, waits up to two minutes for this folder's drive to be mounted, and
is restarted if it crashes. Closing the window never stops it.

```bash
systemctl --user start rose      # now (a copy already running from a terminal wins: close that first)
systemctl --user stop rose       # until the next login
journalctl --user -u rose        # why it did or didn't start
scripts/install_autostart.sh --remove
```

Rose Notch starts at login on its own (its General page, "Open at login"). The Chrome extension loads
whenever Chrome runs; ROSE opens Chrome itself when it needs the browser.

## What it does

| You say | Who does it |
|---|---|
| "open my LeetCode bookmark", "open a terminal", "what time is it" | Rose, instantly |
| "write a script that…", "make a note…", "volume down", "pause the music", "remind me in 20 minutes" | Rose, instantly |
| "remind me tomorrow at 9 to call the bank", "move that reminder to 10", "add renew passport by friday to my list", "what's on my calendar today?" | Rose: kept until due (also across restarts), and shown on Rose Notch's Controls and Time pages |
| "open a terminal and run htop", "quit Steam", "force quit Chrome" | Rose: your own terminal (`$TERMINAL` / `xdg-terminal-exec`); quitting closes the app's windows (force quit asks first) |
| "download that PDF", "save this page as a PDF", "translate this page to Hindi", "put all my tabs in one window", "which tab is playing sound?" | Rose Hands, in your Chrome |
| "install htop", "maximize Chrome" (needs the Window Calls extension) | Rose, after you approve the plan |
| "add a settings page to my rose project", "build me a Flask app…" | Claude Code in a terminal (complex work only) |
| "star the anthropic SDK repo on GitHub", "fill in this form" | Claude in Chrome |
| "explain how attention works in transformers" | a stronger Gemini text model |
| "what's on my screen?", "read that error", "where is the submit button?" | Rose looks at a screenshot; for "where…" his glowing cursor glides to it and highlights it |
| "what's my morning plan?", "run my night log", "how was my week?" | Your three scheduled Claude tasks, run on demand (see **Routines**) |
| "research X in depth" | Claude reads many sources for a few minutes while Rose talks you through it |

- **Plans**: multi-step requests get a checklist in the window, done one step at a time and ticked off live
  (Claude reports each step as it finishes it).
- **Approval**: anything that installs, deletes or changes the system shows the plan first and waits for
  "yes" (or the Approve button). Packages install with your system's package manager (pacman, apt, dnf or zypper) through `pkexec`, so the desktop asks for your password.
- **Claude terminals** show readable progress, close themselves 5 s after finishing (failures stay open),
  and Rose notices if you close one early. Each run is kept in `tasks/<id>/` for a week.

## Natural turn-taking (talking to Rose, and on calls)

Rose decides when you have finished speaking instead of answering after a fixed half-second of silence (`SMART_TURNS=on`,
`turn_taking.py`). When you pause, a small local Whisper model reads how your words end:
- a question, a short reply ("yes", "okay") or a complete command ("open YouTube") -> answered after ~0.5-0.9 s;
- an ordinary sentence -> ~1 s;
- mid-thought ("send Mom a message saying...", "so I was thinking", "um", "tell him") -> it waits up to 3 s.
Talking over Rose pauses his voice at once; "mm-hm"/"okay"/"haan" lets him carry on, while "stop", "wait", "no", "sorry"
or a real sentence stops him and he listens. `SMART_TURNS=off` goes back to Gemini's own fixed rule (`VAD_SILENCE_MS`).

## Two brains: Gemini and Qwen

| | Gemini (cloud) | Qwen (this PC) |
|---|---|---|
| Hears you with | Gemini Live | Whisper large-v3-turbo on the GPU |
| Thinks with | Gemini | `qwen3.8:27b` via Ollama |
| Speaks with | Gemini's voice (Algieba) | Kokoro, a deep British voice |
| Needs | `GEMINI_API_KEY`, internet | `scripts/install_local.sh` (about 20 GB), no internet |
| Speed | replies in ~1-2 s | instant commands ("open my YouTube", volume, time, "what's left") are answered by code; other replies are slower (see **Good to know**) |

**How fast is Qwen here?** Measured on this PC (RTX 4060 with 8 GB, 31 GB RAM): `qwen3.8:27b` is a 17 GB model, so
about two thirds of it runs on the CPU, which limits it to roughly **3-4 words per second** (the model's built-in
multi-token prediction is already on). So Rose works around it:
- **Instant commands never touch the model**: open a bookmark/site/app, search, volume, media, time/date, reminders,
  "what's left", "I finished X", the three routines, "what's on my screen", "where is the … icon": **~0.5 s**.
- Simple tool results are confirmed by code ("Opening YouTube, sir."), skipping a second model pass.
- Anything else goes to the model: a short answer starts speaking after **~7 s**; a request that needs a tool
  (and a spoken result) takes **~10-13 s**. Each reply is capped short; sentences are spoken as they're written.
- Gemini answers in 1-2 s, so use Qwen when you want **private/offline**, Gemini when you want **fast**.
- Taking over from Gemini takes ~30 s the first time (loading Whisper and the model, while Gemini keeps talking),
  then ~0.2 s while Qwen is still warm.
- `LOCAL_GPU_LAYERS` (default auto) decides how much of the model sits on the GPU; Whisper shares that GPU.

**Switching**: click the **Gemini | Qwen** toggle in the window (or press **Alt+B**), or just say *"switch to Qwen"* /
*"switch to Gemini"* (also "go back to Gemini", "use the local one"). The other brain **warms up first while the
current one keeps talking**, then takes over by itself with the conversation carried across (so there's no dead air
and it doesn't forget what you were doing), and says a short "Qwen here, sir." Everything running keeps running:
Claude jobs, plans, today's memory, the cursor. The choice is remembered for the next start (`BRAIN=` pins one).
After a switch away, Qwen stays in memory for `LOCAL_KEEP_WARM_MIN` minutes so switching back is quick, then the GPU
is freed. Screen vision, pointing, `ask_gemini` and research still use your Gemini key from either brain.

## Calls on your behalf (WhatsApp Web, Google Meet)

Ask: *"call Rahul on WhatsApp and tell him I'll be 15 minutes late, and ask whether to bring the report"* or *"join this Meet
(abc-defg-hij) and say I'm running 5 minutes behind"*. Rose reads back who, where and what it will say, waits for your
**yes**, then opens the chat, places the call, waits until it is answered, and talks to them in **its own voice** (a second
Gemini Live session just for the call), keeping to the mission you gave it.

- **You hear everything live**: the caller *and* Rose, about 80 ms delayed, through your normal speakers/headphones. The
  window shows the running transcript. With headphones you can keep talking to Rose normally during the call
  (*"tell her 5 pm"* is passed into the call). On speakers Rose ignores its microphone while call audio is playing, so it
  can't mistake the caller for you; headphones are better.
- **Take over any time**: *"I'll talk"* (Rose goes silent and your real microphone goes into the call), *"carry on"* (Rose
  resumes), *"hang up"*.
- **Every call command is scoped to its own tab**: a Meet you have open can't be mistaken for the WhatsApp call you just
  placed (that bug made Rose think a ringing call had connected), and "end call" only ever hangs up the call it started.
  While it works, the log shows what it sees: `call state: ...`, which Chrome streams were routed to it, and the loudest sound
  it has heard from the call (`call audio: ...`). If nothing is audible after 14 s it tells you instead of staying silent.
- **It starts only when the call truly connects** (the call timer is running; ringing and the ring tone never count), waits a
  moment for the person to say hello, then (if nobody speaks for 15 s it says just *"Hello?"*, and gives up after 25 s) opens with *"Hello <name>, this is Rose."* and gets to the point, and hangs up as
  soon as it is done. It doesn't say "AI assistant" or whose assistant it is unless asked (`CALL_DISCLOSE=on` adds
  *"<you>'s AI assistant"* to the greeting), but it always answers honestly if asked who or what it is, never imitates your voice, never agrees to money or
  commitments, never gives out passwords/codes/card or ID details, hands anything unexpected back to you, and stops after
  `CALL_MAX_MINUTES` (10). Note that the other person's audio is processed by Gemini and kept as a text transcript in memory.
- **How the audio works**: two virtual devices (PipeWire). The call tab's microphone is Rose's voice, the call tab's sound
  goes to Rose, and both are looped to your speakers. Only audio Chrome opens *after* the call starts is touched (your music
  or another meeting is left alone); everything is put back and removed when the call ends. First call: Chrome asks to allow
  the microphone for web.whatsapp.com / meet.google.com: click Allow once.
- **Already in a call? Say "take over"**: Rose finds the call running in Chrome (Meet or WhatsApp), mutes your other sounding tabs
  for the duration, moves the call's audio onto its virtual devices and carries on from there ("Hello everyone, this is Rose,
  <you>'s AI assistant. <you> asked me to take over..."). **"Join the meeting link in the group"** finds the Meet link in the open
  chat; if that meeting is already open in a tab it reuses it instead of opening a second copy. **A group call running in a WhatsApp
  chat** ("Ongoing call"): Rose presses Join and takes part. Ask "is there a call going on?" any time.
- **Meet you had already joined**: if you joined the meeting yourself before asking Rose to start/take over, Chrome's audio for
  that meeting already exists, so once the call is confirmed live Rose takes over *all* of Chrome's audio streams (your other
  sounding tabs are muted first and restored afterwards). In a meeting it also no longer hangs up when nobody speaks for a while.
- **Out-of-date extension**: Chrome only picks up extension changes when you press Reload on `chrome://extensions`. Rose now compares
  versions when the extension connects, tells you in the window, and every call error says so plainly (the old behaviour was a silent
  failure). `./run.sh --doctor` shows it too.
- Answer an incoming WhatsApp call for you: *"answer the call and tell them I'll call back in an hour"*.
- Caveat: WhatsApp Web's call screen changes often; the controls are matched by their labels and tested on mock pages, so the first
  real call may need a small selector fix (`./run.sh --doctor`, and the buttons it can see are shown in the log).

## Qwen: fast voice model + big coding model

The voice brain runs **`qwen3:8b`**, which fits entirely on the 8 GB GPU: about 40 tokens/s, a tool call in under a
second (the 27B managed 2-3 tokens/s because two thirds of it ran on the CPU). Memory, to-do and quick Chrome commands
are answered by code with no model at all. The 27B (`qwen3.8-oc`) stays for **OpenCode coding jobs**, where quality
matters more than speed. Qwen only sees a compact 24-tool list (~2,000 tokens), because its context window is small.
Set `LOCAL_MODEL=` to change the voice model. Compare models: `.venv/bin/python tests/bench_local.py MODEL [gpu_layers]`.

## Qwen runs only when needed

Ollama is no longer a background service (disabled at login). It starts when you switch to Qwen or give OpenCode a
job, and **unloads the model and stops again** 2 minutes after you switch back to Gemini (`LOCAL_KEEP_WARM_MIN`),
90 seconds after an OpenCode job ends, and when Rose quits. `STOP_OLLAMA_WHEN_IDLE=off` keeps the server up (the
model still unloads). To start it at login again: `systemctl --user enable ollama`.

## OpenCode on Qwen, and Chrome control

**OpenCode (coding by voice)**: say *"use opencode to add a login page to my flask app"* (or just ask for coding work).
Rose opens OpenCode in a terminal on the local Qwen model (`OPENCODE_MODEL`, default `qwen3.8-oc` = the same
`qwen3.8:27b` with a 16k context, made by `ollama create qwen3.8-oc`; OpenCode needs far more than Ollama's 4k default,
without it the model never sees the task. Expect minutes per job on this GPU, not seconds; registered in
`~/.config/opencode/opencode.json`), narrates what it is doing every few seconds, and reports the result.
Say "open opencode live" for the interactive OpenCode screen if you want to steer it yourself.

**Chrome control (Rose Hands extension)**: a Manifest V3 extension in `chrome_extension/`, built the way Claude in
Chrome works: a connection to this app, page reading with numbered elements, and real (debugger) clicks and typing.
1. Open `chrome://extensions`, switch on **Developer mode**, **Load unpacked**, pick the `chrome_extension` folder.
2. Start Rose. The extension icon shows **ON** when connected (only that extension can connect: the socket checks its fixed ID).
3. Say *"new tab"*, *"close this tab"*, *"close the github tab"*, *"switch to youtube tab"*, *"go back"*, *"scroll down"*,
   *"click sign in"*, *"type hello in the search box and press enter"*: answered instantly by code. Longer web tasks
   are done by the brain step by step: read, click, type, read again.
While the debugger is attached Chrome shows a "started debugging this browser" bar; it goes away seconds after the last action.

### Memory, to-dos and what is on your screen

- **Self-managing memory**: conversation older than 45 days is folded into one short searchable digest per day (kept
  forever); only if the file outgrows a tenth of your free disk (at least 2 GB) are the oldest raw turns dropped
  (`MEMORY_MAX_MB=<n>` sets a hard cap instead). Every 30 minutes Gemini reads the new conversation and saves the
  lasting facts and to-dos by itself (never passwords or card numbers). To-dos take due dates ("by friday",
  "tomorrow") and can be listed as today / overdue / this week. `python memory.py stats|search WORDS|todos|tidy|export FILE`.
- **Long-term memory**: `~/.local/share/rose/memory.db` (SQLite, **no fixed cap**: it grows as needed and tidies itself). It keeps facts you tell it ("remember that…"), your **to-do list** ("add X to my
  to-do", "what's on my list", "I did X", also whatever Rose finds in Notion), the **full result of every research /
  Claude / OpenCode job** (searchable; ask "what did you find?" and he reads all of it), the conversation, and what you
  were last doing. Both brains load it at start, so it survives restarts. Tools: `remember`, `recall`, `todo`, `recall_research`.
- **Finds things by meaning**: "when is my sister's birthday" finds "Priya's birthday is 14 November" (Gemini
  embeddings stored in the same file; plain word search when offline). Unknown things come back as unknown, not guesses.
- **Knows what you're looking at**: the extension pushes every tab change (and which WhatsApp chat is open, checked
  every 3 s) to Gemini as a silent note, so it acts at once instead of asking Chrome first.
- **Knows what you're looking at (details)**: the extension reports your active tab, so with WhatsApp on screen "open Sam's
  chat" opens that chat in WhatsApp (never a file search). "Open WhatsApp" switches to the WhatsApp tab that is already
  open; only "another/new one" opens a second. Typing goes to the named box (message vs search), and WhatsApp
  messages are sent with `wa_chat` + `wa_send`.
- **Rose Hands v3 can**: reuse tabs by app name ("open WhatsApp", "gmail", "youtube"); read pages and see your
  highlighted text; click (by text, "the second Reply", inside a named section), hover (CSS menus too), drag and drop,
  tick boxes, pick dropdown options, **fill a whole form** in one go; control video/audio (play, pause, skip 10 s,
  speed, fullscreen); pin/mute/duplicate/reopen tabs, zoom, group tabs, search history and bookmarks, bookmark a page;
  wait for slow pages and late-appearing buttons. It sees inside iframes and shadow DOM, notices when a click opens a
  new tab, and if a page ignores a normal click it clicks with a real mouse (the debugger bar then shows for a moment).
  A brief green ring shows what it is acting on.
- **No more "started debugging" bar**: clicks and typing use ordinary page events; the debugger is only a last resort.
- After updating the extension: `chrome://extensions` -> reload **Rose Hands**, then restart Rose.

## Routines and today's memory

Your three scheduled Claude tasks (they live on your Claude account; their instructions are copied word for word
into `routines/*.md`) run on demand, headless, with Claude reading your Notion plan and your Night Log:

| Say | Runs | Then |
|---|---|---|
| "what's my morning plan?" | **Morning Plan** | Rose tells you yesterday, today's tasks and the focus, and saves the tasks in **today's memory** |
| "run my night log" | **Night Log check-in** | Claude's questions come back; Rose asks you them conversationally, then sends all your answers into the *same* Claude conversation; Claude reviews, drafts the X post and saves the entry; Rose then **closes today's memory** |
| "weekly review" | **Weekly Roadmap Review** | numbers, verdict and next week; the X thread is on screen (say "copy it") |

- **Today's memory** (`~/.local/state/rose/day.json`) lives from the morning plan until the night log: not per
  session, not per 24 h. Restart Rose as often as you like and he still knows. Tell him what you did ("I
  finished the DSA set") and he ticks it off; ask "what's left?" any time. Things done that weren't on the plan are
  remembered too. The night log is Claude's to remember, so closing the day just deletes this file. A new morning
  plan replaces whatever was left.
- **Conversations continue**: answers and follow-ups go back into the same Claude session (`claude --resume`),
  also after a restart ("continue my night log").
- **After midnight** the night log is for the day that just ended; in the evening it's for today (or say
  "for yesterday").
- **Editing a task in Claude?** Update the matching file in `routines/` (the body is the task's prompt). Rose adds
  a short voice adapter on top, so don't put the adapter in the file.
- **Your own versions** go in `routines/local/` (git ignores it): a file there with the same `key` replaces the
  default, so your prompts, links and trigger ids stay on your PC.
- `ROUTINES_TERMINAL=on` shows a terminal while a routine runs; `ROSE_ROUTINES_DRY_RUN=1` is a test switch that
  stops the night log from saving anything.

## Seeing, pointing, narrating

- **Screen**: only when you ask. Rose takes one screenshot (GNOME's own screenshot portal, so you may see the
  usual flash), sends it to Gemini vision, and deletes the file straight away. Nothing is stored. Don't ask him to
  look while a password or private message is open.
- **Cursor**: a transparent, click-through overlay (an XWayland window), so your own mouse and clicks pass
  straight through it. It only points; it never moves or clicks your real mouse. Say "hide the cursor", or press
  Esc, to dismiss it early.
- **Narration**: during long Claude jobs and research Rose says what is happening ("I'm reading python.org…")
  about every 15 s while nobody is talking, and says "still on it" if a step takes long. The same steps show in
  the window. Claude is asked to announce each major step in a sentence, which is what you hear.

## Window: ROSE

One page (`ui/index.html`, `ui/rose.css`, `ui/rose.js`, fed by `dashboard.py`), shown inside Rose Notch's
window on its **Assistant** pages when Rose Notch is installed, else in a Chrome app window. It has Rose Notch's
look (`docs/DESIGN.md`): a black sidebar, a graphite panel, and a band on top of each page where its colour glows.
- **Sidebar**: Today, Conversation, Activity, Systems, Preferences (Ctrl+1–5), the command palette (Ctrl+K), each
  connection from a real check (brain, Gemini API, Chrome extension, your machines, microphone), and ROSE's state.
- **Conversation**: the band shows the state in words and the ROSE mark. The mark walks about while ROSE waits,
  stops and faces you when it listens, thinks or speaks; its ring follows your voice and ROSE's, spins while it
  works and turns amber when a plan needs your yes. Click it to make ROSE listen now, or to stop it speaking. Below:
  the conversation, every tool call as its own row, and the message box (Enter sends, Shift+Enter new line). On the
  right: the current task (plan steps with Approve / Reject), this PC's CPU, memory, GPU, network and disks
  (measured every 2 s; marked stale if updates stop), service health, and the workspace.
- **Activity**: the plan, background jobs, and a timeline of every tool run and notice. Its badge counts a plan
  waiting for approval and unread notices.
- **Systems**: telemetry, storage, service health, workspace, and an on-demand health check of this PC or any machine you added.
- **Preferences** change real things and are saved: brain, voice, wake word, chimes, compact window, reduce motion,
  workspace; it also lists what ROSE may do and what it always asks about.
- **Ctrl+J** (separate window only): compact companion, a small floating window in the bottom-right corner (on
  Hyprland it is floated, resized and optionally pinned to every workspace). A very small window uses that layout too.

Nothing on screen is simulated: unavailable things say so (no GPU tool, no workspace, service down, data stale).
Motion stops when the window is hidden, and with "Reduce motion" or the system's reduced-motion setting.

## Good to know

- **Headphones**: Rose follows your system's output. With headphones/a headset connected (Bluetooth, USB or
  3.5 mm) he speaks through them *and* listens through their own mic; with nothing connected he uses your default
  speaker and the PC's mic. Connect or disconnect headphones any time: he switches within ~3 s and the window
  shows what is in use (🎧 / 🔈). A Bluetooth headset switches to phone-call sound quality while its mic is open,
  so music playing at the same time sounds muffled; set `PREFER_HEADSET_MIC=off` to listen with the PC mic and
  only *play* through the headphones.
- **Latency**: Bluetooth headsets switch to a low-quality, high-latency "call" mode when their mic is in
  use. For the snappiest replies use a wired/USB mic or the laptop mic (`MIC_DEVICE`) with any output.
- **Echo**: on speakers, the mic is muted while Rose talks (so he doesn't hear himself); interrupt with
  Esc or a click. With headphones you can simply talk over him. Force with `ECHO_GUARD=on|off`.
- **Access**: delegated Claude runs use `CLAUDE_PERMISSION_MODE` (default `bypassPermissions`, i.e. full
  access). Truly destructive shell commands (`rm -rf /`, `mkfs`, …) are always refused.
- **Mishearing**: Rose asks "Pardon me, sir?" instead of guessing. Speaking a little closer to the mic helps
  most; if he cuts you off mid-sentence, raise `VAD_SILENCE_MS` (e.g. 900).
- **Voice**: `GEMINI_VOICE` in `.env`. Deep options: Algieba (default, smooth), Charon, Alnilam, Gacrux, Puck.
- **Rose doesn't hear me**: run `.venv/bin/python agent.py --mic-test`, speak, and check the level meter. Rose picks a real microphone by itself (the system default can be a Bluetooth speaker's
  loopback, which hears music, not you); the choice is logged as `microphone: …`. To force one, set `MIC_DEVICE`
  in `.env` (list them with `--devices`). A Bluetooth headset mic only works after switching the headset to call
  mode (Rose does this itself unless `PREFER_HEADSET_MIC=off`).
- **Logs**: `~/.local/state/rose/rose.log`.

## Free-tier friendly: wake word, Hybrid brain, learned commands

- **Wake word** (`WAKE_WORD=on`): Rose ignores the room until you say "Rose" or "Clove" (at the start, "Rose, open
  YouTube", or the end, "...thanks Clove"). The small CPU Whisper already used for turn-taking reads the name, so
  there's no extra model. The words that woke her are replayed, so one sentence is enough. She stays awake 40 s after
  the last word from either side; "that's all" / "go to sleep" ends it early. While asleep **nothing is sent to
  Gemini**, which is where most of the Live audio quota went. A rising chime means "listening".
- **Hybrid brain** (third button, or "switch to hybrid"): Whisper hears you and Kokoro speaks on this PC, and only
  *text* goes to Gemini Flash-Lite. That's far cheaper on the free tier than Live audio. When Gemini Live runs out of
  quota Rose moves to Hybrid by himself, and from Hybrid to Qwen.
- **Only the tools that fit** (`toolpick.py`): Hybrid and Qwen requests carry ~20 of the ~115 tool definitions,
  picked from your words and the last few turns (Qwen's tool prompt went from ~5,400 to ~1,300 tokens).
- **Learned commands** (`learned.py`): when a model answers the same kind of request with the same harmless tool three
  times ("play X on YouTube", "set the volume to N", "open my X bookmark"), Rose turns it into an instant command
  that runs in code. "Forget that shortcut" removes the last one; learned_shortcuts lists them.
- **Knows what you're looking at**: the focused window (Hyprland or GNOME), and for a terminal its folder and git
  branch, go along with every request, so "commit this" or "what's this error" needs no screenshot.

## Your machines

ROSE works on this PC and on any machine you add (`MACHINES=server=you@192.168.1.10`, SSH key auth) **itself**:
"how is my server doing" (machine_overview), "show me gitea's logs" / "restart jellyfin" (service), or any command
(run_command with machine=server). Restarts, deletes, installs and sudo wait for your yes; `SERVER_SUDO_PASSWORD`
(the machine's name in capitals) enables sudo there. An optional homelab bridge (`ANTON_HOST`) adds a Forge
execution layer's tools; empty, they are not offered.

## Friends' ROSEs (friend_link.py)

Two people's ROSEs can talk to each other, and nothing passes between them without the yes of the person whose ROSE
answers. Use an address both PCs can reach privately (Tailscale, or your home network): the link is plain HTTP.

| Say | What happens |
|---|---|
| "invite Aniket" (and your address, or `FRIEND_LINK_ADDRESS` in .env) | an invite code, good for 24 hours; give it to them yourself |
| "accept this invite: rose-invite:..." | pairs your ROSE with theirs; their ROSE is told |
| "ask Aryan's ROSE if he's free Saturday" | their ROSE tells them the question and looks nothing up; they say what to send back, or decline |
| "let Aniket use anton for a day" | their ROSE may ask to run commands on anton until then; each command is read to you and runs only after your yes, never with sudo |
| "run uptime on Aryan's anton" | asks them; the output comes back if they say yes |
| "who am I paired with" / "take anton back" / "unpair Aniket" | each side sees the same grants; either side can end it at any time |

Pairings, grants and a short log are kept in `~/.local/share/rose/friends.json` (mode 600). The Privacy card lists who
is paired and what each may do. `FRIEND_LINK=0` turns it off; the link only listens once a friend is paired or an
invite is open.

## More things he can do

| Say | What happens |
|---|---|
| "start dictation" / hotkey `scripts/rose-ctl dictate` | what you say is typed where your cursor is (local Whisper); "stop dictation" ends it |
| "focus for 50 minutes" | holds back non-urgent updates, nudges you off YouTube/Reddit/…, tells you at the end what came in |
| "show me how to export a PDF in GIMP" | a guided tour: each step spoken, the glowing cursor points at it, waits until you've done it |
| "pair mode on" | watches your project's uncommitted diff and speaks up only when something looks clearly wrong |
| "Rose, what do you think?" | a frank second opinion from a different model |
| text or voice-note your Telegram bot (`PHONE_INBOX=on`) | Rose does it on the PC and texts back; jobs text their results |

**Coding agents can ask you questions** through Rose: register `rose_mcp.py` with an agent
(`claude mcp add rose -- python3 /path/to/rose/rose_mcp.py`, similarly for Codex, Gemini CLI, Kilo, OpenCode).
The agent gets `ask_user` (Rose asks you aloud and returns your answer), `tell_user` and `user_context`.

**Hotkeys** (Hyprland, in `~/.config/hypr/bindings.conf`):
`bind = SUPER, D, exec, /path/to/rose/scripts/rose-ctl dictate` and `bind = SUPER, C, exec, /path/to/rose/scripts/rose-ctl wake`.

## Learning you, and doing more on its own

Everything below is measured from how you actually use ROSE (a small local file, `analytics.db`); nothing leaves the PC.
See it all on the **Analytics** page of ROSE's window (Ctrl 6), also in Rose Notch's settings window.

| Say | What happens |
|---|---|
| "make that a shortcut called work mode" | the actions you just did become one phrase; saying "work mode" runs them all, instantly |
| "when I say movie night, set the volume to 40 and open Jellyfin" | a shortcut made from a description. Phoning, texting and installing can't be steps, and anything that needs approval still stops and asks |
| "what's the RTX 5090 price right now?" | a live lookup with Google Search, answered in seconds with its sources, kept in memory |
| "keep an eye on the MI vs CSK score" | asked again every so often (15 minutes at least, five topics at most); you're told only when it changes |
| "why are my tests failing?" / "run the tests in rose" | runs the command in the project, finds each failure (file, line, the code around it, who last changed it); "diagnose it" has your best coding agent find the cause without changing anything |
| "what errors did the rose service log today?" | the warnings and errors from its journal |
| "what did I research last week?" | finished jobs, research and lookups, by words and by date |
| "be brief" / "call me boss" / "just show confirmations" | how ROSE talks: brief, normal or detailed; what it calls you; quick confirmations spoken, shown or silent |
| "talk like me" / "be a butler again" | the persona: **friend** talks the way you do (Hinglish, short, dry humour, no "sir"), with a few of your own recent messages as its example; **butler** is the polite default |
| "write replies as me" / "replies as ROSE" | auto-replies (Preferences › Replies) written in your own voice, or saying they're from ROSE |
| "quiet hours 22:30 to 7am", "make Priya a VIP", "never read out Instagram" | notification rules: VIPs and urgent words are read out at once; muted apps only show on Rose Notch; quiet hours hold everything except an urgent VIP, with one summary after |
| "I prefer Firefox for banking" | a preference it follows from then on; it also notices ones you show in conversation |
| "how are you doing?" / "what have you learned about me?" | its own numbers (actions that worked, reply speed, how often you cut it short) and what it changed because of them |

**Habits.** Start the same routine, focus session or shortcut at about the same time on three weekdays (or three weekend
days) and ROSE offers it at that time next day, once. Ignore the offer three times and it stops offering until you start
it yourself again. With "start predicted routines for me" on (Preferences), it starts your morning plan, night log or
weekly review itself. "Stop offering the morning plan" mutes one.

**Adapting.** If you cut its answers short often, it keeps them shorter (unless you chose a style). A tool that keeps
failing for you is flagged to the model, which then checks its result and offers another way. The tools you use most are
always on offer, and your usual music service and apps are remembered. Unanswered messages from a VIP get one reminder
after 20 minutes.

## Only your voice, and more on its own

**Voice lock.** Say "learn my voice" and talk normally for about twenty seconds (alone, no music). From then on every
sound the microphone picks up is checked before anything is sent anywhere: a voice that isn't yours (the TV, someone
else in the room, a singer) is dropped, and while music or a video plays a sound that is more music than voice is
dropped even before your voice is learned. It also keeps ROSE from being cut off when someone else talks over it.
If it ever ignores you, say "that was me" and it learns that sample. "Stop checking my voice" turns it off; Preferences ›
Your voice has the same switches. The voiceprint stays on this PC (`~/.local/share/rose/voiceprint.npz`). It describes
your voice with a speaker-recognition network (WeSpeaker ResNet34, CC-BY-4.0, at
`~/.local/share/rose/models/speaker.onnx`, run on this PC). Without that file it falls back to your voice's spectrum,
normalised against 22 other voices shipped with ROSE, which is less sure. A voiceprint keeps the way it was learned:
after the model is installed, say "learn my voice" once more to move to it ("is my voice check on?" says if you should).

**"Mute yourself"** (or "stop listening", "turn off your mic"): ROSE says "Muted, sir." and turns its microphone off once
it has finished saying it. Unmute with the mic button on Rose Notch or in the window, or say "wake up".

**Speaker-aware microphone.** ROSE records nothing, but she listens to what goes to your speakers and subtracts it from what her microphone hears, so videos, music and calls aren't taken for you. It learns the room within a few seconds of sound starting. The log says how much it took out ("while that played, 14 dB of it was taken out"). Preferences can turn it off.

**Muted is observation mode.** It looks and sounds muted: no sound, no captions, the notch says muted. But ROSE still hears you, learns from it and thinks of replies nobody hears; she does no tasks, and a spoken "yes" does not approve anything. What came in while muted is told once when she wakes. Preferences > "Observe while muted" turns this off, and mute is deaf again (only "wake up" is listened for, on this PC). While muted, your speech still goes to Gemini like any conversation.

| Say | What happens |
|---|---|
| "undo that" | reverses the last thing it did in ten minutes, when that has a clean opposite (reopens a tab, restores the volume, removes the reminder, to-do or shortcut just made, stops focus, closes the app just opened, puts a setting back) |
| "what did I miss?" | messages per person, finished jobs, changed watches, reminders and meetings coming up, to-dos due, birthdays; given by itself when you come back after ten minutes away |
| "how's my disk?" | disk and memory, the biggest folders and a cleanup plan with sizes (nothing removed without your yes); a disk past 90% or memory past 95% is mentioned by itself, once a day |
| "watch the build" | tells you when a running process ends |
| "fix it" (after a failing run) | a coding agent fixes it on a new git branch; the command runs again and the fix is kept only if it passes; your branch and files are untouched (asks first) |
| "review my changes" | what changed since the last commit, with secrets, conflict markers and breakpoints pointed out |
| "reply to Sam" | two or three drafts for the latest message, read out by number; the one you pick is sent after it is read back |
| "Priya's birthday is 3 March" | people notes; a birthday this week and what you know show up when that person messages |
| "make lights out a shortcut that works without your name" | a phrase that runs even while ROSE is asleep (exact phrase only, and only your voice) |

**On its own:** a promise you say out loud ("I'll send the report tomorrow") gets one offer of a reminder. Two actions you
do together on three different days are offered as a shortcut. A calendar block named like deep work is offered as a
focus session for its length; during a meeting messages are held for one summary after; five minutes before a meeting
you get a short prep (what, where, what memory has on it, related to-dos). Messages from muted apps are summarised once
a day (19:00 by default: "digest at 8pm" changes it). When you step away mid-job, Telegram gets what is still running
and each result. Reply speed is now measured for the Qwen and Hybrid brains too, and background jobs show on Rose
Notch while they run (after the notch is rebuilt).

## The roadmap round: hands-free and private

| Say | What happens |
|---|---|
| "wake up" (in any sentence) | wakes a muted ROSE; she also does anything else the sentence asked. Also "Rose, unmute", "start listening". Read on this PC, in your voice |
| "mute" (on its own) | mutes ROSE: "mute", "Rose, mute", "mute yourself". "Don't mute", "mute the tab" and "mute the volume" are not it |
| "what did you pick up while I was muted?" | a recap by topic of what you said while she was muted. Today shows the same, with Clear |
| "learn the word Jellyfin", "when you hear Clowe I mean Rose" | your own words: names she should spell right, and fixes for what she keeps mishearing (applied at once) |
| (every morning) | the first time you're at the PC after your morning time: calendar, reminders, what's due, weather, what came in overnight. "Morning briefing at 7:30", "weather for Pune" |
| "what's this error?" / "what does this page say?" | the focused Chrome tab is read as text (exact and instant); other windows are looked at |
| "git status", "what did I change today?", "commit this" | git runs locally; the commit message is written from the diff; push and pull requests are read back and need your yes |
| "what did we talk about on Monday morning?" | what was said at a time, optionally about something |
| "summarise this page in two minutes" | in numbered parts; "go deeper on part 2"; also a PDF or file |
| "this is home" / "remind me to water the plants when I get home" | places are known by their Wi-Fi; the reminder comes when the PC joins it |
| "how much did I spend this month?" | from payment and bank notifications on this PC: totals, top merchants, subscriptions renewing this week |
| "make me ten cards on binary trees", "quiz me" | a practice coach with spaced repetition; progress on the Analytics page |
| "are my backups ok?" | ROSE's own memory is backed up daily (7 kept); projects with unpushed work and system snapshots are checked |
| "what went to the cloud today?" / "go offline" | counts per service; offline mode: Qwen answers and nothing leaves the PC until "go online" |
| "screen unknown callers" | a call from a number that isn't a contact is answered: who and why, then you decide ("I'll take over") |
| "silence Instagram during focus" | focus then silences only the apps you chose (their sound and their messages) |
| speak Hindi | the wake word works in Hindi ("क्लोव"), answers follow your language (or "language hindi"), Qwen speaks with a Hindi voice |

Anton on Rose Notch: when Anton is unreachable or a service fails, a live activity says so until it is fixed (after the
notch is rebuilt).

## Rose Notch (top of the screen)

`notch/` is a fork of Coucou rebranded as ROSE (its own name, mark, icon and sounds; see
`notch/ROSE-FORK.md`). It runs as `rose-notch` (app grid: **ROSE**, starts at login) and is connected both ways:
its chat asks ROSE itself (over `~/.local/state/rose/ctl.sock`), and ROSE shows its own work on Rose Notch as a
**ROSE** pill: what you asked, each tool as it runs, the reply, finished jobs, and plans waiting for approval with
**Allow / Deny** (`notch.py`). If Rose Notch isn't running, ROSE simply doesn't report there. Rose Notch's window
is also ROSE's: its **Assistant** pages show this folder's `ui/` (it reads the address from
`$XDG_RUNTIME_DIR/rose.url`), and offer to start the `rose` service when ROSE isn't running.


## How you text (mystyle.py)

ROSE keeps your own recent messages, by person, in `~/.local/share/rose/mystyle.json` (this PC only). The friend
persona and replies written as you copy that voice, never the facts in it. Fill it once from your exported chats:

```bash
.venv/bin/python mystyle.py --instagram ~/Downloads/instagram-export --ig-name "Your Name" \
  --snapchat ~/Downloads/snapchat/json --snap-user your_username
```

It keeps learning: before replying in a WhatsApp chat it reads the chat (your lines there are added), and Instagram
echoes of what you send are added too. Newest lines win. Lines with links, numbers, e-mail addresses, anything
romantic or sexual, and slurs are never kept; swearing is used only with the person you swear with. Written as you,
a reply still never flirts, promises, plans or answers anything that needs you: those are skipped and you're asked.

### Asking before replying

Chrome shows every unread WhatsApp notification again when it starts, so after a restart ROSE used to open one tab
per notification and answer each one. Now messages that arrive together are looked at together, each chat is read
before anything is sent, and anyone whose last message in the chat is yours is never answered. **Reply mode** says
when ROSE asks you first (Preferences › Replies, or just say it):

| Mode | What it does |
|---|---|
| **Smart** (default) | a fresh message is answered by itself; after ROSE or Chrome starts, when three or more people write at once, or once you've been away from the PC 30 minutes (`reply_ask_after`), it lists who wrote and asks who to reply to |
| **Always ask** | never replies until you pick who |
| **Automatic** | replies by itself as before, one chat at a time, still skipping chats you've already answered |

| Say (or tell Hermes on Telegram) | What happens |
|---|---|
| "ask me first before replying" / "smart replies" / "reply automatically" | switches the reply mode |
| "ask me after an hour away" | how long away in Smart before ROSE asks |
| "reply to 1 and 3" / "reply to Sam" / "reply to all" | replies only to those people, one chat at a time; anyone you've answered in the meantime is skipped |
| "reply to Sam: 6 baje call karta hu" | sends your exact words to Sam |
| "skip Mum" / "skip all" | leaves them; nothing is sent |

At the PC the question is read out once (not during quiet hours, a meeting, Do Not Disturb or sleep) and shows on the
**Today** page as **Who should I reply to?**, with Reply and Skip for each person. While you're away it goes to your
Telegram bot once, and what was sent is texted back after you answer on Hermes. Unanswered questions are dropped after
12 hours. The control socket (`ctl.py`) takes `reply mode ask` (or `smart`, `auto`), `reply choose <who>` and `reply skip <who>`.

## Looking after him, his days and his work

All on this PC, each in its own file under `~/.local/share/rose` or `~/.local/state/rose`; things that run by
themselves do so at most once a day and only when you're at the PC and free.

| Say | What happens |
|---|---|
| "check in on me at 9:30 pm" / "I'm feeling 3 out of 5" | the daily mood check-in (`care.py`); a few low days in a row and ROSE says so |
| "wind down at 12:30" / "skip tonight" | the night wind-down: the day in three lines, a nudge to sleep, then Do Not Disturb until morning |
| "remind me to call Mom every 3 days" / "Dev is a close friend" | family check-ins; close friends gone quiet for two weeks, on Sundays |
| (Sunday evening) | the weekly review: what you shipped, who you talked to, your nights, your mood, RedClove, and what ROSE learned (say "forget #N") |
| (the evening before) | whose birthday is tomorrow, with a wish drafted in your voice |
| "tell Arjun I'll push it tonight" | `draft_message`: written the way you text him, sent only on your yes |
| "cancel that" / "send it now" | a reply written as you waits `reply_hold` seconds (60) first; a client or teacher gets a polished draft instead |
| "what did I promise?" | `promises`: what you told people you'd do ("kal bhejta hu"), reminded the next morning |
| "did chest today", "had paneer and two roti" | workouts, food and a rough protein count |
| "my charger is in the blue bag" / "where's my charger?" | lost items |
| "Claude Pro is due on the 27th every month" | bills: a heads-up three days before (ROSE never pays) |
| "Dharamshala trip 20 to 24 Dec", "bus seat 14" | trips: bookings, notes and a packing list |
| "paste the link I copied an hour ago" | clipboard history (a day; codes, keys and passwords are never kept) |
| "how much screen time today?" / "limit Instagram to an hour" | screen time by app and site, one line at 22:30 |
| "commute mode on" | only what matters is spoken |
| "DBMS exam on 2 Dec: ER, normalisation, SQL" / "make a revision plan" | exams and a revision plan; "study for 50 minutes" plays your focus playlist |
| "DBMS on Wednesday 10 to 11 in LT-3" / "today we did BCNF" | your timetable (a nudge 10 minutes before) and class notes |
| "I want to learn Rust" | the learning list: one short resource a day |
| "interview me on OS" / "viva on DBMS" / "Japanese drill" | spoken practice that starts where you got stuck last time |
| "read this page to me" / "continue" | read aloud, a part at a time |
| "add Sharma Sweets as a lead" / "Arjun paid 2k for hosting" | RedClove leads (and maybe-leads noticed in messages) and the money tally |
| (morning) / "anything on GitHub?" | stars, issues, failing CI and PRs waiting on you (gh, read only) |
| "what came out of the call?" | decisions and your action items, added to your to-dos |
| "portfolio entry for redclove" | a draft in `~/Documents/ROSE/portfolio-drafts.md` for you to edit |
| (Saturday) | hackathons and GDG events near Delhi; a deadline goes on your calendar only if you say yes |
| "what did Arjun say about equity?" | `search_chats` over your exported chats and the WhatsApp chats ROSE has read |
| "send this to my phone" | KDE Connect if the phone is paired, else your Telegram bot |
| (a scam message) | called out when it's announced, and never auto-replied |
| "save a snippet called my bio: …" / "clip that" / "type my bio" | snippets made while talking (`snippets.py`); clips of what was just said; typed into the box you're in |
| "what's in work mode?" / "add play music to work mode" / "rename it deep work" | voice shortcuts shown and edited mid-conversation |
| "make a tool that renames my screenshots by date" | `make_tool`: ROSE writes a small script and asks; on your yes it test-runs it once, then it's yours by name (`use_tool`, and in shortcuts). Tools that delete, use sudo or touch keys are refused |
| "start a project RedClove launch" / "add pricing page, due Friday: design, copy, build" / "copy is done" | projects with tasks and steps, progress, and due tasks in the morning briefing |

Your chats are indexed once with `.venv/bin/python chatsearch.py --instagram <export> --ig-name "Your Name"
--snapchat <json dir> --snap-user <you>`. Voice notes and the messages you send reach ROSE through Rose Notch's
WhatsApp link; PC health now covers heat and battery wear too, and the voice lock adds clearly-your turns now and then.

## Instagram DMs (official API)

Instagram's desktop notifications don't say who wrote. With Instagram's own API ROSE gets every DM with the
sender's name and @username, and can reply, with no browser and no password (`assistant/instagram.py`).

1. In the Instagram app: Settings › Account type and tools › Switch to professional account › Creator (free).
2. At developers.facebook.com: Create app › "Other" › Business › add the **Instagram** product ›
   "API setup with Instagram login". Add your Instagram account (you're its admin, so no app review is needed)
   and **Generate token**: that is `IG_ACCESS_TOKEN`. The app secret on the same page is `IG_APP_SECRET`.
3. A public address for this PC's port 8790 (e.g. a Cloudflare tunnel hostname pointing at it).
4. In the same page's **Configure webhooks**: Callback URL `https://<your hostname>/instagram`, Verify token =
   your `IG_VERIFY_TOKEN`, then subscribe to **messages**.
5. Put the three values in `assistant/.env` and restart ROSE.

Replies work within 24 hours of their last message. The token lasts 60 days; ROSE renews it every few weeks.

## Feature kit (Rose 1.1)

The 86 features picked for the first Rose (rounds two to four and the Iron Man set; the list is in the
[README](../README.md#new-in-11-the-feature-kit)) live in `rosekit/` and run inside Rose through `kit_host.py`.

- **How the model reaches them:** two tools. `kit_find` lists the kit tools that fit a request (with their
  arguments); `kit_run` runs one with a JSON object of arguments. A tool that takes longer than 25 seconds keeps
  running in the background, and its result comes back as a system note that Rose says in her own words.
- **Voice, screen, brain:** what the kit wants said goes through Rose's own voice (English only); what it shows
  goes to Rose Notch; urgent notices are spoken, the rest shown. Its brain is Rose's Gemini client, so it never
  reads the key.
- **Approvals:** the kit's guard (send, post, install, restart, commit, run code Rose wrote) becomes a plan
  "Rose needs your yes" on Rose Notch and in the window. Your yes or no is recorded like any plan's; one yes
  covers that one action and doesn't open Rose's own risky tools. No answer in 3 minutes is a no.
- **Owner-only switches** (`[owner_only]` in `~/.config/rose/kit/settings.toml`): auto-texter, webcam, gestures,
  phone HUD, intruder photo, emergency contact, and a few more. Only you change them, by editing that file.
- **Files:** settings and keys in `~/.config/rose/kit` (`settings.toml`, `secrets.env`, your own skills in
  `skills/`), data in `~/.local/share/rose/kit`, cache in `~/.cache/rose/kit`. On Windows: `%APPDATA%\Rose\kit`
  and `%LOCALAPPDATA%\Rose\kit`.
- **Kept out:** the kit's `basics`, `messages`, `selfcheck` and `boot_core` skills, because Rose already does those
  her own way.
- **Off:** `ROSE_KIT=0` in `.env`. A kit skill that fails to load is switched off and reported; Rose carries on.
- **Packages:** light ones are in `requirements.txt`; optional ones in `requirements-kit.txt` (install.sh asks,
  default no). `./run.sh --doctor` shows loaded and failed kit skills and missing extras;
  `.venv/bin/python kit_install.py` prints the same rows on their own.
- **Calendar and Gmail:** make a Google OAuth client (Desktop app, Calendar and Gmail APIs on), put
  `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` in the kit's `secrets.env`, then run
  `.venv/bin/python kit_install.py google-login` once. Where a kit message says `rose google-login`, this is it.
- **Tests:** `cd tests/kit && ../../.venv/bin/python -m pytest -q` (needs `pytest` and `pytest-asyncio`);
  `tests/run_all.sh` runs them too.

## If ROSE won't start

Look at `journalctl --user -u rose -n 30`. If it says `No module named 'dotenv'` (or another package), ROSE's Python
environment (`assistant/.venv`) has lost the Python it was built with. This happens when a version manager such as mise
upgrades Python and moves its `latest` link: the packages stay in the environment, but it now starts under a Python
that has none of them. `run.sh` notices and shows a notification instead of failing quietly.

Fix, quick: point the environment back at the Python it was made with (the number is `version =` in `.venv/pyvenv.cfg`):

```bash
cd assistant/.venv
ln -sfn ~/.local/share/mise/installs/python/3.14.7/bin/python3 bin/python3
sed -i 's#installs/python/latest/bin#installs/python/3.14.7/bin#' pyvenv.cfg
systemctl --user reset-failed rose; systemctl --user start rose
```

Fix, lasting: rebuild it with a Python you will keep (`python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt`),
or tell mise to keep that version (`mise use python@3.14`).

## Code map

| File | Role |
|---|---|
| `agent.py` | entry point, single-instance lock, logging |
| `base.py` | the shared assistant: mic gate, window state, tool/plan/job plumbing, brain switching |
| `rose.py` | assembles the assistant and its three brains |
| `brain_gemini.py` | the Gemini Live brain (resumable, auto-reconnect), turn handling, tool calls |
| `brain_local.py`, `fastpath.py`, `stt.py`, `tts.py` | the Qwen brain: Whisper → Ollama (Qwen, tools) → Kokoro, plus instant command patterns |
| `scripts/install_local.sh` | installs Ollama (user level, no sudo) and the Qwen model |
| `brain_hybrid.py`, `toolpick.py` | the Hybrid brain (Whisper → Gemini text → Kokoro) and per-request tool picking |
| `wake.py`, `sounds.py` | wake word gate and earcons |
| `learned.py` | instant commands Rose teaches himself |
| `machines.py`, `cli_adapter.py` | commands/health/services on this PC and your machines; headless coding agents with fallback |
| `deskctx.py`, `dictate.py`, `focus.py`, `guide.py`, `pair.py`, `phone.py` | focused-window context, dictation, focus mode, guided tours, pair mode, Telegram inbox |
| `notch.py` | ROSE's own pill and approval cards on Rose Notch |
| `ctl.py`, `scripts/rose-ctl`, `rose_mcp.py` | control socket, its CLI for hotkeys, and Rose as an MCP server for coding agents |
| `tools.py` | tool declarations, duplicate guard, approval gate, plan tracking |
| `jobs.py` | background jobs: Claude runs, installs, GNOME extensions (GNOME only), Gemini text models |
| `routines.py`, `daymem.py`, `routines/` | your three scheduled tasks, their voice adapter, and today's memory |
| `delegate.py`, `claude_view.py` | launching Claude in a terminal and its progress view |
| `desktop.py` | local actions: apps, bookmarks, files, URLs, windows, shell |
| `audio.py` | mic (high-pass filtered) and interruptible low-latency speaker |
| `prompt.py` | the voice model's instructions |
| `screen.py`, `helpers/screenshot_portal.py` | screenshot via the desktop portal, Gemini vision (describe / locate) |
| `pointer.py` | the on-screen cursor overlay |
| `llm.py` | hedged Gemini calls (best model first, next one if it is slow or busy) |
| `analytics.py`, `adapt.py`, `insights.py` | what is measured, what ROSE adapts from it, and the Analytics page's snapshot |
| `shortcuts.py`, `predict.py`, `interaction.py` | voice shortcuts, habits offered at their usual time, and how ROSE talks to you (and when) |
| `voicegate.py`, `voicegate_bg.npz` | only his voice and no music reach a brain; the voiceprint and the background voices |
| `health.py`, `briefing.py`, `undo.py` | disk and memory warnings with a cleanup plan; "what did I miss"; undoing the last action |
| `calwatch.py`, `commitments.py`, `people.py`, `replies.py` | calendar-driven focus, meeting holds and prep; promises noticed; notes on people; reply drafts |
| `unmute.py`, `morning.py`, `screenhelp.py`, `gitvoice.py` | unmute by voice; the morning briefing; reading the screen; git by voice |
| `autoreply.py`, `mystyle.py` | replying to messages for you (as ROSE or as you); how you text, kept by person and still learning |
| `care.py`, `promises.py`, `lifelog.py`, `screentime.py` | moods, wind-down, people, the weekly review; promises; small logs, bills, trips, clipboard; screen time |
| `study.py`, `work.py` | exams, timetable, learning, practice, read aloud; RedClove leads and money, GitHub, meetings, portfolio, events |
| `scamguard.py`, `chatsearch.py`, `handoff.py`, `voicenotes.py` | scam warnings; searching his chats; to his phone; voice notes written out |
| `snippets.py`, `usertools.py`, `projects.py` | snippets and clips; tools ROSE writes for him; projects, tasks and steps |
| `summaries.py`, `places.py`, `expenses.py`, `coach.py` | spoken summaries; place reminders; spending; the practice coach |
| `backups.py`, `privacy.py`, `servers.py` | daily backups and what isn't backed up; cloud use and offline mode; Anton on the notch |
| `research.py`, `localdebug.py` | live lookups and watched topics; running and reading failing commands, logs and stack traces |
| `ui.py`, `ui/`, `dashboard.py` | the command-centre window (local websocket, per-run token) and its live data: telemetry, service checks, workspace, settings, window control |
| `kit_host.py`, `rosekit/` | the feature kit (Rose 1.1): its two tools, voice, screen, brain and approvals, and the kit's skills |
| `kit_install.py`, `requirements-kit.txt` | the kit's packages, its doctor rows, and `google-login` |
