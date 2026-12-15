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
ldconfig -p 2>/dev/null | grep -q libportaudio || need+=(portaudio)
command -v espeak-ng >/dev/null || command -v espeak >/dev/null || need+=(espeak-ng)
if ((${#need[@]})); then
  echo "Rose needs some system packages first: ${need[*]}"
  if command -v pacman >/dev/null; then
    echo "  sudo pacman -S --needed python portaudio espeak-ng playerctl"
  elif command -v apt >/dev/null; then
    echo "  sudo apt install python3 python3-venv libportaudio2 espeak-ng playerctl"
  elif command -v dnf >/dev/null; then
    echo "  sudo dnf install python3 portaudio espeak-ng playerctl"
  fi
  echo "Run that, then run this script again."
  exit 1
fi

python3 -m venv "$venv"
"$venv/bin/pip" install --quiet --upgrade pip
"$venv/bin/pip" install --quiet "$here"
mkdir -p "$bin"
ln -sf "$venv/bin/rose" "$bin/rose"

echo "Rose is installed: $bin/rose"
case ":$PATH:" in *":$bin:"*) ;; *) echo "Add $bin to your PATH to run 'rose' from anywhere.";; esac
echo
echo "Next:"
echo "  rose key        # paste your Gemini key; it's hidden and stays on this laptop"
echo "  rose check      # everything should say ok"
echo "  rose mic-test   # speak for 5 seconds and see what Rose hears"
echo "  rose            # start Rose, then say \"Rose, what time is it?\""
