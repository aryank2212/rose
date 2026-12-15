#!/usr/bin/env bash
# Make a friend build of ROSE: a copy of the committed code, set up for one friend, with none of your own settings.
#
#   scripts/make_friend_build.sh <friend's first name> [--pronouns he|she|they] [--maker "Your name"] [--out DIR]
#
# What goes in: the files committed on the current branch (git archive), so your assistant/.env, memory, logs,
# tasks and anything uncommitted stay out. Left out as well: the test suite (it names your own Wi-Fi, people and
# addresses). Added: assistant/friend.env, which the installer turns into the friend's own .env and then runs
# assistant/friend_setup.py, where the friend enters THEIR OWN keys. No key of yours is ever written into a build.
#
# Out: DIR/rose-friend-<name>-<version>.tar.gz and .zip (default DIR: ./dist). Give it to your friend privately.
set -euo pipefail

here="$(cd "$(dirname "$0")/.." && pwd)"
name="" pronouns="he" maker="" out="$here/dist"
while [ $# -gt 0 ]; do
  case "$1" in
    --pronouns) pronouns="${2:-he}"; shift 2 ;;
    --maker) maker="${2:-}"; shift 2 ;;
    --out) out="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) [ -z "$name" ] && name="$1" || { echo "Unexpected: $1" >&2; exit 1; }; shift ;;
  esac
done
[ -n "$name" ] || { echo "Usage: $0 <friend's first name> [--pronouns he|she|they] [--maker NAME] [--out DIR]" >&2; exit 1; }
case "$pronouns" in he|she|they) ;; *) echo "--pronouns must be he, she or they" >&2; exit 1 ;; esac
clean() { printf '%s' "$1" | tr -cd 'A-Za-z .-'; }
name="$(clean "$name")"; maker="$(clean "$maker")"
[ -n "$maker" ] || maker="$(clean "$(git -C "$here" config user.name 2>/dev/null || true)")"
[ -n "$maker" ] || { echo "Say who is making it: --maker \"Your name\"" >&2; exit 1; }
slug="$(printf '%s' "$name" | tr 'A-Z ' 'a-z-')"

cd "$here"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "Note: uncommitted changes are NOT included (only what is committed on $(git branch --show-current))."
fi
version="$(git describe --tags --always 2>/dev/null || echo dev)"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
dir="$stage/rose-friend-$slug"
mkdir -p "$dir"
git archive --format=tar HEAD | tar -x -C "$dir"
rm -rf "$dir/assistant/tests" "$dir/dist"

# The friend's starting settings: no keys, no machines, no homelab, nothing personal. The installer asks the rest.
sed -e 's/^GEMINI_API_KEY=.*/GEMINI_API_KEY=/' \
    -e "s/^USER_NAME=.*/USER_NAME=$name/" \
    -e 's|^PROJECTS_DIR=.*|PROJECTS_DIR=~/Projects|' \
    -e 's/^ANTON_HOST=.*/ANTON_HOST=/' -e 's/^ANTON_FORGE_TOKEN=.*/ANTON_FORGE_TOKEN=/' \
    "$here/assistant/.env.example" > "$dir/assistant/friend.env"
cat >> "$dir/assistant/friend.env" <<EOF

# ---- Friend build ----
ROSE_EDITION=friend
OWNER_NAME=$maker
USER_PRONOUNS=$pronouns
ABOUT_USER=
EOF

# A last look: nothing that reads like a key or a personal address may leave.
if grep -rEIl '(AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|192\.168\.1\.44|100\.77\.54\.107)' "$dir" >/dev/null; then
  echo "Stopped: the build contains something that looks like a key or a personal address:" >&2
  grep -rEIl '(AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9]{20,}|gsk_[A-Za-z0-9]{20,}|192\.168\.1\.44|100\.77\.54\.107)' "$dir" >&2
  exit 1
fi
for f in .env assistant/.env; do [ ! -e "$dir/$f" ] || { echo "Stopped: $f is in the build" >&2; exit 1; }; done

mkdir -p "$out"
base="rose-friend-$slug-$version"
tar -C "$stage" -czf "$out/$base.tar.gz" "rose-friend-$slug"
if command -v zip >/dev/null; then (cd "$stage" && zip -qr "$out/$base.zip" "rose-friend-$slug"); fi
echo "Made for $name (by $maker): $out/$base.tar.gz$( [ -f "$out/$base.zip" ] && echo " and .zip")"
echo "They unpack it and run ./install.sh; it asks for their own Gemini key and an optional backup key."
