#!/usr/bin/env bash
# Install Rose for your user on Linux (Arch, Debian/Ubuntu, Fedora).
# It never asks for or touches your Gemini key: run `rose key` yourself afterwards.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
venv="${XDG_DATA_HOME:-$HOME/.local/share}/rose/venv"
bin="$HOME/.local/bin"

need=()
command -v python3 >/dev/null || need+=(python)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || need+=("python>=3.11")
# Capture first: `grep -q` quits early, and with pipefail that made a found library look missing.
libs="$(ldconfig -p 2>/dev/null || true)"
case "$libs" in *libportaudio*) ;; *) need+=(portaudio) ;; esac
# espeak-ng is only Rose's backup voice now (her natural voice comes with Piper), so it's optional.
if ((${#need[@]})); then
  echo "Rose needs some system packages first: ${need[*]}"
  if command -v pacman >/dev/null; then
    echo "  sudo pacman -S --needed python portaudio playerctl"
  elif command -v apt >/dev/null; then
    echo "  sudo apt install python3 python3-venv libportaudio2 playerctl"
  elif command -v dnf >/dev/null; then
    echo "  sudo dnf install python3 portaudio playerctl"
  fi
  echo "Run that, then run this script again."
  exit 1
fi

# Reuse an existing environment: re-running venv would point it at a different python3.
if [ ! -x "$venv/bin/python" ]; then
  python3 -m venv "$venv"
fi
"$venv/bin/python" -m pip install --quiet --upgrade pip
# Rose 0.3 was packaged as rose-assistant; remove it so the two don't fight over the rose command.
"$venv/bin/python" -m pip uninstall --quiet --yes rose-assistant >/dev/null 2>&1 || true
"$venv/bin/python" -m pip install --quiet --upgrade "$here"
mkdir -p "$bin"
ln -sf "$venv/bin/rose" "$bin/rose"

echo "Rose is installed: $bin/rose"
case ":$PATH:" in *":$bin:"*) ;; *) echo "Add $bin to your PATH to run 'rose' from anywhere.";; esac
echo
echo "Next:"
echo "  rose key        # paste your Gemini key; it's hidden and stays on this laptop"
echo "  rose voice      # downloads Rose's natural voice once (about 60 MB)"
echo "  rose check      # everything should say ok"
echo "  rose mic-test   # speak for 5 seconds and see what Rose hears"
echo "  rose            # start Rose, then say \"Rose, what time is it?\""
