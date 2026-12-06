#!/usr/bin/env sh
# Start the dashboard.
# Everything is copied to RAM (/tmp) and run from there: plugging in USB
# unmounts /mnt/us, which would kill scripts running from it and leave the
# Kindle with no UI. The supervisor notices USB / crashes and restores the UI.
DEBUG=${DEBUG:-false}
[ "$DEBUG" = true ] && set -x

SRC="$(cd "$(dirname "$0")" && pwd)"

# Trace every start to logs/start.log (so failures are visible from a PC).
if [ "$DEBUG" != true ] && [ -z "$START_TRACED" ]; then
  mkdir -p "$SRC/logs"
  {
    echo "=== $(date) start.sh"
    df -h /tmp /var/local 2>&1
  } >>"$SRC/logs/start.log" 2>&1
  START_TRACED=1 sh -x "$0" >>"$SRC/logs/start.log" 2>&1
  echo "=== exit code $?" >>"$SRC/logs/start.log"
  exit 0
fi

# Only ever run one dashboard.
"$SRC/stop.sh" --keep-ui >/dev/null 2>&1
sleep 1

copy_to() {
  rm -rf "$1" && mkdir -p "$1/local/state" &&
    cp "$SRC"/*.sh "$SRC"/*.png "$SRC/xh" "$SRC/next-wakeup" "$1/" &&
    cp "$SRC"/local/*.sh "$1/local/" &&
    chmod +x "$1"/*.sh "$1"/local/*.sh "$1/xh" "$1/next-wakeup"
}

RUN=/tmp/kindle-dash
if ! copy_to "$RUN"; then
  rm -rf "$RUN"
  RUN=/var/local/kindle-dash # fallback if /tmp is too small
  copy_to "$RUN" || { echo "Could not copy dashboard to RAM"; exit 1; }
fi

# Keep the previous session's log, start a fresh one.
mkdir -p "$SRC/logs"
if [ -f "$SRC/logs/dash.log" ]; then
  # keep a longer history across restarts (for battery diagnosis), capped at ~400 KB
  cat "$SRC/logs/dash.log" >>"$SRC/logs/dash.history"
  if [ "$(wc -c <"$SRC/logs/dash.history")" -gt 400000 ]; then
    tail -c 200000 "$SRC/logs/dash.history" >"$SRC/logs/dash.history.tmp" &&
      mv -f "$SRC/logs/dash.history.tmp" "$SRC/logs/dash.history"
  fi
  mv -f "$SRC/logs/dash.log" "$SRC/logs/dash.log.old"
fi

if [ "$DEBUG" = true ]; then
  "$RUN/supervisor.sh"
else
  nohup "$RUN/supervisor.sh" >/dev/null 2>&1 &
fi
