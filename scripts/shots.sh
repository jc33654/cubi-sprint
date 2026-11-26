#!/bin/sh
# The README's pictures of the panel, from demo data only: a new demo folder, a HOME of its own (so
# nothing of the user's is read), serve.py without its minute tick, and scripts/shot.swift taking
# each picture in a window far off screen. Each step gives up after a while instead of hanging.
#
#   sh scripts/shots.sh <out folder>
set -eu
[ $# -eq 1 ] || { echo "用法：sh scripts/shots.sh <放圖的資料夾>" >&2; exit 64; }
repo="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
out="$(cd "$1" && pwd)"
work="$(mktemp -d "${TMPDIR:-/tmp}/sprint-shots.XXXXXX")"
mkdir -p "$work/home/.config/atlassian"
# A made-up account, so the settings picture shows the file found; it never leaves $work.
printf 'machine example.atlassian.net login demo@example.com password not-a-real-token\n' > "$work/home/.config/atlassian/netrc"
chmod 600 "$work/home/.config/atlassian/netrc"
limit() { /usr/bin/perl -e 'alarm shift; exec @ARGV' "$@"; }

limit 60 /usr/bin/python3 -I "$repo/scripts/demo_data.py" "$work/data" >/dev/null
limit 300 /usr/bin/xcrun swiftc -O -o "$work/shot" "$repo/scripts/shot.swift" 2>/dev/null

HOME="$work/home" CUBI_SPRINT_DIR="$work/data" /usr/bin/python3 -I "$repo/serve.py" --no-open --no-tick > "$work/serve.log" &
server=$!
trap 'kill $server 2>/dev/null' EXIT
for _ in $(seq 1 50); do grep -q http "$work/serve.log" && break; sleep 0.2; done
url="$(grep -o 'http://[^ ]*' "$work/serve.log")"

tab() { printf 'document.querySelector(%s).click(); await new Promise(ok => setTimeout(ok, 1000));\n' "'[data-tab=\"$1\"]'" > "$work/$1.js"; }
tab review
tab settings
limit 60 "$work/shot" "$url" "$out/overview.png" light
limit 60 "$work/shot" "$url" "$out/overview-dark.png" dark
limit 60 "$work/shot" "$url" "$out/review.png" light "$work/review.js"
limit 60 "$work/shot" "$url" "$out/settings.png" light "$work/settings.js"
echo "截圖在 ${out}（示範資料在 ${work}/data）"
