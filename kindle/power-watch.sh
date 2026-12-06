#!/usr/bin/env sh
# Runs next to dash.sh. Pressing the power button stops the dashboard and
# gives the Kindle its normal UI back.
#
# Two detectors run in parallel, whichever fires first wins:
#   1. raw key events (KEY_POWER = 116) read from /dev/input/event*
#   2. powerd's "goingToScreenSaver" lipc event (works on some firmware)
DIR="$(dirname "$0")"
KEY_POWER=116

log() { echo "$(date) power-watch: $*"; }

stop_dashboard() {
  log "power button pressed ($1), stopping dashboard"
  # Double fork so stop.sh is not our child: it kills every power-watch
  # process and their children, and must survive that.
  ("$DIR/stop.sh" &)
  exit 0
}

# Input devices that can send keys, skipping touchscreens (they would flood
# us with events on every tap).
key_devices() {
  awk '
    /^N: Name=/ { name = $0 }
    /^H: Handlers=/ {
      for (i = 1; i <= NF; i++) if ($i ~ /^event[0-9]+$/) ev = $i
    }
    /^$/ {
      if (ev != "" && tolower(name) !~ /touch|zforce|cyttsp|wacom|pt_mt|elan|_mt/)
        print "/dev/input/" ev "|" name
      ev = ""; name = ""
    }
    END {
      if (ev != "" && tolower(name) !~ /touch|zforce|cyttsp|wacom|pt_mt|elan|_mt/)
        print "/dev/input/" ev "|" name
    }' /proc/bus/input/devices
}

# One 16-byte input_event at a time (32-bit ARM):
#   sec(2 words) usec(2 words) type code value_lo value_hi
# "od -d" prints the offset first, so: $6=type $7=code $8=value_lo
watch_device() {
  dev=$1
  while true; do
    ev=$(dd if="$dev" bs=16 count=1 2>/dev/null | od -d | head -n 1)
    if [ -z "$ev" ]; then
      sleep 5
      continue
    fi
    # shellcheck disable=SC2086
    set -- $ev
    [ "$6" = 1 ] || continue # EV_KEY only
    [ "$7" = 330 ] || [ "$7" = 325 ] && continue # BTN_TOUCH / BTN_TOOL_FINGER
    log "key event on $dev: code=$7 value=$8"
    if [ "$7" = "$KEY_POWER" ] && [ "$8" = 1 ]; then
      stop_dashboard "$dev"
    fi
  done
}

watch_lipc() {
  while true; do
    event=$(lipc-wait-event com.lab126.powerd goingToScreenSaver,suspending 2>/dev/null)
    if [ $? -eq 0 ] && [ -n "$event" ]; then
      stop_dashboard "lipc: $event"
    fi
    sleep 5
  done
}

# Let dash.sh take over the screen first.
sleep 5

key_devices | while IFS='|' read -r dev name; do
  log "watching $dev ($name)"
  watch_device "$dev" &
done

watch_lipc &
log "ready, press power to exit the dashboard"
wait
