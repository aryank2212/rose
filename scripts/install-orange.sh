#!/usr/bin/env bash
# Installs the Orange notch over ~/.local/bin/rose-notch (the old one is kept as rose-notch.pre-orange) and says how to
# run the matching assistant. Run it from the checkout that has Orange merged in, after `npx tauri build --no-bundle`
# in notch/. It never touches rose.service: restart that yourself when you are ready.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
new="$here/notch/target/release/rose-notch"
[ -x "$new" ] || { echo "build it first: (cd $here/notch && npx tauri build --no-bundle)" >&2; exit 1; }
dest="$HOME/.local/bin/rose-notch"
[ -e "$dest" ] && cp -p "$dest" "$dest.pre-orange"
install -m 755 "$new" "$dest"
echo "installed $dest (the old one is $dest.pre-orange)"
echo "now: systemctl --user restart rose.service   (and relaunch the notch)"
