#!/usr/bin/env bash
# One-time: put the Rose Hands extension into Chrome (or Edge: ./install_extension.sh edge).
# Chrome never lets a program install an unpacked extension silently, so this opens the page and copies the folder path.
here="$(cd "$(dirname "$0")" && pwd)"
# The permanent folder (kept equal to this checkout's extension by ROSE itself): Chrome keeps pointing at it when this
# checkout moves, is merged, or sits on a drive that is mounted late.
dir="${XDG_DATA_HOME:-$HOME/.local/share}/rose/chrome_extension"
mkdir -p "$dir" && cp -f "$here"/chrome_extension/{manifest.json,background.js,lib.js,popup.js,popup.html,wake.js} "$dir"/
if command -v wl-copy >/dev/null; then printf %s "$dir" | wl-copy; elif command -v xclip >/dev/null; then printf %s "$dir" | xclip -selection clipboard; fi
if [ "$1" = edge ]; then nohup microsoft-edge "edge://extensions" >/dev/null 2>&1 & else nohup google-chrome "chrome://extensions" >/dev/null 2>&1 & fi
cat <<MSG
In the page that just opened:
  1. Turn on "Developer mode" (top right)
  2. Click "Load unpacked"
  3. (If Chrome says it is already installed from another folder, click Remove on the old Rose Hands first)
  4. Choose this folder (path is on your clipboard, or type it):  $dir
The extension icon then shows "ON" whenever Rose is running.
MSG
