#!/usr/bin/env bash
# ROSE installer. Run it from the ROSE folder:  ./install.sh
# It sets up the assistant (a Python environment and your settings), then offers the login service, the Chrome
# extension and Rose Notch. Nothing needs root except installing missing system packages, which it only
# suggests. Safe to run again: it keeps your settings and skips what is already done.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
app="$here/assistant"
bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
ask() { local a; read -r -p "  $1 [Y/n] " a; [[ -z "$a" || "$a" =~ ^[Yy] ]]; }
ask_no() { local a; read -r -p "  $1 [y/N] " a; [[ "$a" =~ ^[Yy] ]]; }

[ "$(uname -s)" = Linux ] || { echo "ROSE runs on Linux only for now (README.md, section Windows, says what works there)."; exit 1; }

bold "1. Checking this PC"
missing=()
py=""
for c in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then py="$c"; break; fi
done
[ -n "$py" ] && ok "Python: $("$py" --version)" || missing+=("python (3.11 or newer)")
for tool in pactl wtype wl-copy grim; do
  command -v "$tool" >/dev/null && ok "$tool" || warn "$tool not found (some features need it)"
done
command -v google-chrome >/dev/null || command -v google-chrome-stable >/dev/null || command -v chromium >/dev/null \
  && ok "Chrome or Chromium" || warn "No Chrome or Chromium: ROSE can't control the web without one"
if [ ${#missing[@]} -gt 0 ]; then
  echo; echo "  Install first: ${missing[*]}"
  if command -v pacman >/dev/null; then echo "  e.g.  sudo pacman -S python"
  elif command -v apt-get >/dev/null; then echo "  e.g.  sudo apt install python3 python3-venv"
  elif command -v dnf >/dev/null; then echo "  e.g.  sudo dnf install python3"; fi
  exit 1
fi

bold "2. Setting up the assistant"
if [ ! -x "$app/.venv/bin/python" ]; then
  "$py" -m venv "$app/.venv"
fi
"$app/.venv/bin/python" -m pip install --quiet --upgrade pip
echo "  Installing Python packages (a few minutes the first time)…"
"$app/.venv/bin/python" -m pip install --quiet -r "$app/requirements.txt"
ok "Python packages installed"

# The feature kit's optional extras (Rose 1.1). Rose works without them: each feature says what it's missing.
kit_req="$app/requirements-kit.txt"
if [ -f "$kit_req" ] && ask_no "Also install the feature kit's optional extras (sky, charts, slides, OCR, webcam, PDFs; can take a while)?"; then
  failed=()
  while IFS= read -r line; do
    line="${line%%#*}"; line="${line%"${line##*[![:space:]]}"}"
    [ -z "$line" ] && continue
    "$app/.venv/bin/python" -m pip install --quiet "$line" >/dev/null 2>&1 || failed+=("${line%%[<>=;]*}")
  done < "$kit_req"
  if [ ${#failed[@]} -eq 0 ]; then ok "Feature kit extras installed"
  else warn "Not installed (no build for this Python or PC): ${failed[*]}. Those features say what they need."; fi
  command -v tesseract >/dev/null || warn "tesseract not found: screen OCR on this PC needs it (e.g. sudo pacman -S tesseract tesseract-data-eng)"
else
  ok "Feature kit extras skipped (later: assistant/.venv/bin/python -m pip install -r assistant/requirements-kit.txt)"
fi

env="$app/.env"
# CLOVE's own settings file, if CLOVE is on this PC: CLOVE_DIR, its login service, or the usual folders.
find_clove_env() {
  local d dirs=()
  [ -n "${CLOVE_DIR:-}" ] && dirs+=("$CLOVE_DIR")
  d="$(systemctl --user show -p WorkingDirectory --value clove.service 2>/dev/null || true)"
  [ -n "$d" ] && dirs+=("$d" "$(dirname "$d")")
  dirs+=("$HOME/Projects/CLOVE" "$HOME/Projects/clove" "$HOME/CLOVE" "$HOME/clove" "$HOME/apps/CLOVE" "$HOME/apps/clove")
  for d in "${dirs[@]}"; do
    for f in "$d/assistant/.env" "$d/.env"; do
      if [ -f "$f" ] && [ "$(cd "$(dirname "$f")" && pwd)" != "$app" ]; then printf '%s' "$f"; return 0; fi
    done
  done
  return 1
}
if [ ! -f "$env" ] && [ -f "$app/friend.env" ]; then
  # A friend build: its own setup asks for your name, your own keys, voice and how much control ROSE gets.
  cp "$app/friend.env" "$env"
  chmod 600 "$env"
  "$app/.venv/bin/python" "$app/friend_setup.py" || warn "Setup skipped: run  assistant/.venv/bin/python assistant/friend_setup.py  later"
  ok "Settings saved: assistant/.env"
elif [ ! -f "$env" ] && clove_env="$(find_clove_env)" && ask "Use your CLOVE settings for ROSE (your Gemini key and the rest, copied on this PC only)?"; then
  # The values are copied file to file and never printed. CLOVE_* names become ROSE_*; ROSE speaks as Rose.
  (umask 077; sed -e 's/^\(export \)\{0,1\}CLOVE_/\1ROSE_/' -e 's/^ASSISTANT_VOICE=.*/ASSISTANT_VOICE=rose/' "$clove_env" > "$env")
  grep -q '^ASSISTANT_VOICE=' "$env" || printf 'ASSISTANT_VOICE=rose\n' >> "$env"
  chmod 600 "$env"
  ok "Settings copied from CLOVE into assistant/.env (only you can read that file; it is never committed)"
elif [ ! -f "$env" ]; then
  cp "$app/.env.example" "$env"
  chmod 600 "$env"
  read -r -p "  Your first name (how ROSE addresses you, Enter to skip): " name
  [ -n "$name" ] && sed -i "s/^USER_NAME=.*/USER_NAME=${name//[^A-Za-z -]/}/" "$env"
  echo "  ROSE thinks with Google's Gemini. A free key: https://aistudio.google.com/apikey"
  read -r -s -p "  Paste your Gemini API key (hidden, Enter to skip and use the local brain only): " key; echo
  if [ -n "$key" ]; then
    if grep -q "^GEMINI_API_KEY=" "$env"; then sed -i "s|^GEMINI_API_KEY=.*|GEMINI_API_KEY=${key//[^A-Za-z0-9_-]/}|" "$env"
    else printf 'GEMINI_API_KEY=%s\n' "${key//[^A-Za-z0-9_-]/}" >> "$env"; fi
    ok "Key saved to assistant/.env (only you can read that file)"
  else
    warn "No key: add GEMINI_API_KEY to assistant/.env later, or install the local brain (step 6)"
  fi
else
  ok "Settings kept: assistant/.env"
fi

bold "3. Start with your session"
if ask "Start ROSE automatically when you log in (a systemd user service)?"; then
  "$app/scripts/install_autostart.sh"
fi

bold "4. Chrome extension (lets ROSE use the web for you)"
if ask "Open Chrome's extension page now to add it (two clicks)?"; then
  "$app/install_extension.sh" || warn "Could not open Chrome; run assistant/install_extension.sh later"
fi

bold "5. Rose Notch (the notch at the top of the screen, and the ROSE app)"
if command -v cargo >/dev/null && command -v npm >/dev/null; then
  if ask "Build and install Rose Notch now (about 10 minutes the first time)?"; then
    (cd "$here/notch" && npm install --no-audit --no-fund && npx tauri build --no-bundle)
    mkdir -p "$HOME/.local/bin"
    install -m755 "$here/notch/target/release/rose-notch" "$HOME/.local/bin/rose-notch"
    install -m755 "$here/notch/target/release/rose-notch-hook" "$HOME/.local/bin/rose-notch-hook"
    ok "Installed to ~/.local/bin. Start it with:  rose-notch"
  fi
else
  warn "Building Rose Notch needs Rust (cargo) and Node.js (npm). Install them, then run ./install.sh again."
fi

bold "6. Optional: the local brain (private, offline; needs an NVIDIA GPU with 8 GB)"
echo "  Run later if you want it:  assistant/scripts/install_local.sh"

bold "Checking everything"
(cd "$app" && ./run.sh --doctor) || true

bold "Done"
if systemctl --user is-enabled rose.service >/dev/null 2>&1; then
  echo "  Start ROSE now:  systemctl --user start rose     (from now on it starts when you log in)"
else
  echo "  Start ROSE:  $app/run.sh"
fi
echo "  Then say \"Rose\", and ask it something."
