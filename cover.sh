#!/bin/sh
# cover.sh - download a YouTube clip as MP3 and produce disguised variants
# (subtle -> balanced -> strong -> max) so you can upload the lightest one
# that still defeats Suno's audio-fingerprint matching.
#
# Usage:
#   ./cover.sh "URL" [START] [END]
#
#   START / END  seconds or HH:MM:SS (optional; empty END = to the end)
#
# Example (the one you asked for):
#   ./cover.sh "https://www.youtube.com/watch?v=ssN7_u08HFY" 0 144
#
# Output goes to ./downloads :
#   <title> [<id>].mp3                      # original (trimmed)
#   <title> [<id>].subtle.mp3
#   <title> [<id>].balanced.mp3
#   <title> [<id>].strong.mp3
#   <title> [<id>].max.mp3

set -eu

DIR="$(cd "$(dirname "$0")" && pwd)"
Y2MP3="$DIR/y2mp3"
DISGUISE="$DIR/disguise.py"
OUT="$DIR/downloads"

if [ $# -lt 1 ]; then
    echo "usage: $0 \"URL\" [START] [END]" >&2
    exit 2
fi
URL="$1"
START="${2:-}"
END="${3:-}"

mkdir -p "$OUT"

# --- download (trimmed) into a private temp dir ------------------------
# Using a temp dir guarantees there is exactly one mp3 there - the new one -
# regardless of download success/failure or pre-existing files in $OUT.
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

RANGE_ARGS=""
if [ -n "$START" ]; then RANGE_ARGS="$RANGE_ARGS -s $START"; fi
if [ -n "$END" ];   then RANGE_ARGS="$RANGE_ARGS -e $END"; fi

echo "=== 1/5 download: $URL  (start=${START:-0} end=${END:-end}) ==="
# Don't let y2mp3 swallow a failure: it may exit 0 even on download error
# (yt-dlp's ignoreerrors). So check the result explicitly below.
$Y2MP3 -P -o "$TMP" $RANGE_ARGS "$URL" || true

SRC=$(ls "$TMP"/*.mp3 2>/dev/null | head -1)
if [ -z "$SRC" ] || [ ! -f "$SRC" ]; then
    echo "cover.sh: download failed - no mp3 produced for: $URL" >&2
    exit 1
fi

# Move the original into ./downloads
BASENAME=$(basename "$SRC")
mv "$SRC" "$OUT/$BASENAME"
SRC="$OUT/$BASENAME"
STEM="${SRC%.mp3}"

echo
echo "source: $SRC"

# --- disguise: stage by stage -------------------------------------------
for STAGE in subtle balanced strong max; do
    DST="${STEM}.${STAGE}.mp3"
    echo
    echo "=== $STAGE -> $DST ==="
    "$DISGUISE" "$SRC" --preset "$STAGE" -o "$DST"
done

# --- summary ------------------------------------------------------------
echo
echo "=== done ==="
ls -la "$OUT"
