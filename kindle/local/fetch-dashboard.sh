#!/usr/bin/env sh
# Fetch the dashboard image to "$1".
# Downloads to a temp file, checks it is a real PNG, then swaps it in,
# so a half-downloaded or error response never reaches the screen.
out=$1
tmp="$out.tmp"
url=${DASHBOARD_URL:-http://YOUR_PI_IP:8000/status.png}
xh="$(dirname "$0")/../xh"

# Report battery to the Pi (drawn in the dashboard footer); the Pi ignores it if unsupported.
batt=$(gasgauge-info -c 2>/dev/null | tr -dc '0-9')
curr=$(gasgauge-info -l 2>/dev/null | tr -dc '0-9-')
chg=0
case "$curr" in '' | -* | 0) ;; *) chg=1 ;; esac
if [ -n "$batt" ]; then
  case "$url" in *\?*) url="$url&batt=$batt&chg=$chg" ;; *) url="$url?batt=$batt&chg=$chg" ;; esac
fi

attempt=1
while [ "$attempt" -le 4 ]; do
  rm -f "$tmp"
  if "$xh" -d -q --timeout 30 -o "$tmp" get "$url" &&
    [ -s "$tmp" ] && head -c 4 "$tmp" | grep -q PNG; then
    mv -f "$tmp" "$out"
    echo "Fetched $url (attempt $attempt)"
    exit 0
  fi
  echo "Fetch attempt $attempt failed"
  attempt=$((attempt + 1))
  sleep 5
done

rm -f "$tmp"
exit 1
