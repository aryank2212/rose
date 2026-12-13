#!/usr/bin/env bash
# Rose installer for Linux (Arch, Manjaro, EndeavourOS, Debian, Ubuntu, Mint, Fedora).
# From a clone:   ./install/install.sh
# One line:       curl -fsSL https://raw.githubusercontent.com/aryank2212/Rose/main/install/install.sh | bash
set -euo pipefail

REPO="${ROSE_REPO:-https://github.com/aryank2212/Rose.git}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/rose"
VENV="$DATA/venv"
BIN="$HOME/.local/bin"

say() { printf '\033[1;35mRose:\033[0m %s\n' "$*"; }
ask() { local a; read -r -p "$1 [Y/n] " a </dev/tty || a=y; [[ -z "$a" || "$a" =~ ^[Yy] ]]; }

# 1. Find the source: this folder if we're in a clone, otherwise clone it.
SRC="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." 2>/dev/null && pwd || true)"
if [[ ! -f "$SRC/pyproject.toml" ]]; then
  SRC="$DATA/src"
  if [[ -d "$SRC/.git" ]]; then git -C "$SRC" pull --ff-only; else git clone --depth 1 "$REPO" "$SRC"; fi
fi

# 2. System packages for sound, the voice, typing and screenshots.
session="${XDG_CURRENT_DESKTOP:-}${HYPRLAND_INSTANCE_SIGNATURE:+ hyprland}"
if command -v pacman >/dev/null; then
  pkgs=(python python-pip portaudio ffmpeg espeak-ng playerctl brightnessctl libnotify tk openssh git)
  [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && pkgs+=(wtype grim) || pkgs+=(xdotool wmctrl scrot)
  install_cmd=(sudo pacman -S --needed --noconfirm "${pkgs[@]}")
elif command -v apt-get >/dev/null; then
  pkgs=(python3 python3-venv python3-pip python3-tk libportaudio2 ffmpeg espeak-ng playerctl brightnessctl libnotify-bin openssh-client git)
  [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && pkgs+=(wtype grim ydotool) || pkgs+=(xdotool wmctrl scrot)
  install_cmd=(sudo apt-get install -y "${pkgs[@]}")
elif command -v dnf >/dev/null; then
  pkgs=(python3 python3-pip python3-tkinter portaudio ffmpeg-free espeak-ng playerctl brightnessctl libnotify openssh-clients git)
  [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && pkgs+=(wtype grim ydotool) || pkgs+=(xdotool wmctrl scrot)
  install_cmd=(sudo dnf install -y "${pkgs[@]}")
else
  install_cmd=()
  say "I don't know this system's package manager. Install: Python 3.11+, PortAudio, ffmpeg, espeak-ng, playerctl, brightnessctl."
fi
if [[ ${#install_cmd[@]} -gt 0 ]]; then
  say "These system packages are needed: ${pkgs[*]}"
  if ask "Install them now (uses sudo)?"; then "${install_cmd[@]}"; fi
fi
[[ "$session" == *KDE* ]] && ! command -v kdotool >/dev/null && say "On KDE, also install kdotool (AUR: kdotool-bin) for window control."

# 3. Python 3.11 or newer.
PY=""
for p in python3.13 python3.12 python3.11 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then PY="$p"; break; fi
done
[[ -z "$PY" ]] && { say "Rose needs Python 3.11 or newer."; exit 1; }

# 4. Rose's own environment.
say "Setting up Rose in $VENV"
mkdir -p "$DATA" "$BIN"
"$PY" -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet "$SRC"
if ask "Install voice ID (Rose only obeys your voice; adds about 100 MB)?"; then
  "$VENV/bin/pip" install --quiet "$SRC[voiceid]" || say "Voice ID didn't install; Rose works without it."
fi
ln -sf "$VENV/bin/rose" "$BIN/rose"

# 5. Settings and the English voice.
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/rose"
mkdir -p "$CONF" && chmod 700 "$CONF"
[[ -f "$CONF/settings.toml" ]] || cp "$SRC/config.example.toml" "$CONF/settings.toml"
if [[ ! -f "$CONF/secrets.env" ]]; then cp "$SRC/secrets.env.example" "$CONF/secrets.env"; chmod 600 "$CONF/secrets.env"; fi
say "Downloading the English voice"
"$VENV/bin/rose" voice || say "The voice will download on first start instead."

# 6. Start on login (systemd user service).
if command -v systemctl >/dev/null && ask "Start Rose automatically when you log in?"; then
  mkdir -p "$HOME/.config/systemd/user"
  cat > "$HOME/.config/systemd/user/rose.service" <<UNIT
[Unit]
Description=Rose voice assistant
After=graphical-session.target pipewire.service
PartOf=graphical-session.target

[Service]
ExecStart=$VENV/bin/rose
Restart=on-failure
RestartSec=5

[Install]
WantedBy=graphical-session.target
UNIT
  systemctl --user daemon-reload
  systemctl --user enable rose.service
  say "Rose will start when you log in. Start her now with: systemctl --user start rose"
fi

say "Done. Next: run 'rose settings' to add your Gemini key, then 'rose check', then 'rose'."
case ":$PATH:" in *":$BIN:"*) ;; *) say "Add $BIN to your PATH to use the rose command.";; esac
