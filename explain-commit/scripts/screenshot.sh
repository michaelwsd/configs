#!/bin/bash
# Screenshot one part of a report with headless Chrome.
# usage: screenshot.sh <report.html> <out.png> [anchor] [width] [light|dark]
#   anchor: summary, fits, files, walk, alts, findings, or b-<block-id>
# Headless Chrome paints a blank page when it scrolls to an #anchor itself, so the
# report is loaded in an iframe at the anchor and the outer page is captured instead.
set -e
report=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
out=$2; anchor=${3:-summary}; width=${4:-1440}
scheme=1; [ "$5" = dark ] && scheme=0
chrome=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
tmp=$(mktemp -d)
printf '<!DOCTYPE html><body style="margin:0"><iframe src="file://%s#%s" style="border:0;width:100vw;height:100vh;display:block"></iframe>' \
  "$report" "$anchor" > "$tmp/frame.html"
rm -f "$out"
"$chrome" --headless=new --disable-gpu --hide-scrollbars --user-data-dir="$tmp/profile" \
  --blink-settings=preferredColorScheme=$scheme --allow-file-access-from-files \
  --virtual-time-budget=2000 --window-size="$width,1500" --screenshot="$out" "file://$tmp/frame.html" >/dev/null 2>&1 || true
rm -rf "$tmp"
[ -s "$out" ] || { echo "no screenshot written: is Chrome at \$CHROME?" >&2; exit 1; }
echo "$out"
