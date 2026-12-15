# Rose

A small voice assistant for your laptop. Say "Rose", ask something, and she answers out loud.

- Hears you with Whisper running on your own computer (no audio leaves the laptop).
- Thinks with Google Gemini, using your own key.
- Speaks with a natural Piper voice that also runs on your laptop (espeak-ng is the backup).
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

    rose voice      # downloads her natural voice once (about 60 MB), then says hello
    rose check      # everything should say ok (asks Gemini one tiny question)
    rose mic-test   # speak for 5 seconds: shows your mic level and what Whisper heard
    rose            # start Rose

Say "Rose, what time is it?". After she answers you have 8 seconds to ask a follow-up
without saying her name. Say "thanks" or "stop" to end early.

Other commands: `rose chat` (type in the terminal), `rose ask "question"`, `rose devices`
(list microphones), `rose models` (Gemini models your key can use), `rose voice --list`,
`rose say "text"`, `rose --no-window`, `rose --no-voice`.

## Settings

`~/.config/rose/rose.toml` (Windows: `%APPDATA%\Rose\rose.toml`). Everything is optional:

    owner_name = "Aryan"
    mic_device = ""          # a number or part of a name from `rose devices`
    mic_sensitivity = 1.0    # raise to 1.5 or 2 if Rose misses quiet speech
    stt_model = "base.en"    # "small.en" is more accurate, slower
    stt_device = "cpu"       # "cuda" if you have CUDA and cuBLAS installed
    gemini_model = "gemini-3.5-flash-lite"  # if Google refuses it, Rose switches to one that works
    voice = "en_US-lessac-medium"  # see `rose voice --list`
    speech_rate = 1.0        # 1.1 speaks a little faster
    piper_voice = ""         # or the path to any Piper .onnx voice file
    follow_up_seconds = 8.0

## If something doesn't work

- **Rose never hears you:** run `rose mic-test`. If the level bar doesn't move, pick your
  microphone with `rose devices` and set `mic_device`. If it moves but nothing is heard,
  raise `mic_sensitivity`.
- **She hears you but doesn't answer:** the window shows "Heard ... (not for Rose)" when
  the wake word wasn't caught. Start with "Rose," or "Hey Rose,".
- **Key errors:** run `rose key` again.
- **Robotic voice:** run `rose voice`. Until her natural voice is downloaded she uses espeak-ng.
- **"Model isn't available":** Google retires models now and then. Rose switches to a working
  one by herself; `rose models` lists what your key can use.
- The log is at `~/.local/share/rose/rose.log`.

## What she can do

Open apps and websites, search the web, set the volume, control music, tell the battery
and system status, lock the screen, take and read notes, tell the time and set timers.
