# Rose

A small voice assistant for your laptop. Say "Rose", ask something, and she answers out loud.

- Hears you with Whisper running on your own computer (no audio leaves the laptop).
- Thinks with Google Gemini, using your own key.
- Speaks with Piper or espeak-ng.
- Shows a small window with what she heard and what she said. You can type there too.

## Install

Linux (Arch, Debian/Ubuntu, Fedora):

    ./install/install.sh

Windows (PowerShell):

    powershell -ExecutionPolicy Bypass -File install\install.ps1

## Your Gemini key stays on your laptop

    rose key

You paste the key; nothing is shown on screen. It is saved to `~/.config/rose/.env`
(only your user can read it). `.env` files are in `.gitignore`, the key is sent to Google
in a request header and never in a web address, and Rose blanks it out of every log line.
You can also set `GEMINI_API_KEY` in your environment instead.

## First run

    rose check      # everything should say ok
    rose mic-test   # speak for 5 seconds: shows your mic level and what Whisper heard
    rose            # start Rose

Say "Rose, what time is it?". After she answers you have 8 seconds to ask a follow-up
without saying her name. Say "thanks" or "stop" to end early.

Other commands: `rose chat` (type in the terminal), `rose ask "question"`, `rose devices`
(list microphones), `rose --no-window`, `rose --no-voice`.

## Settings

`~/.config/rose/rose.toml` (Windows: `%APPDATA%\Rose\rose.toml`). Everything is optional:

    owner_name = "Aryan"
    mic_device = ""          # a number or part of a name from `rose devices`
    mic_sensitivity = 1.0    # raise to 1.5 or 2 if Rose misses quiet speech
    stt_model = "base.en"    # "small.en" is more accurate, slower
    stt_device = "cpu"       # "cuda" if you have CUDA and cuBLAS installed
    gemini_model = "gemini-2.5-flash"
    piper_voice = ""         # path to a Piper .onnx voice, for a nicer voice
    follow_up_seconds = 8.0

## If something doesn't work

- **Rose never hears you:** run `rose mic-test`. If the level bar doesn't move, pick your
  microphone with `rose devices` and set `mic_device`. If it moves but nothing is heard,
  raise `mic_sensitivity`.
- **She hears you but doesn't answer:** the window shows "Heard ... (not for Rose)" when
  the wake word wasn't caught. Start with "Rose," or "Hey Rose,".
- **Key errors:** run `rose key` again.
- **No voice:** install `espeak-ng`, or set `piper_voice`.
- The log is at `~/.local/share/rose/rose.log`.

## What she can do

Open apps and websites, search the web, set the volume, control music, tell the battery
and system status, lock the screen, take and read notes, tell the time and set timers.
