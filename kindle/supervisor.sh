#!/usr/bin/env sh
# Runs from RAM. Starts dash.sh + power-watch.sh.
#  - USB storage connected -> stop the dashboard, show a message, and when the
#    PC ejects the Kindle, start the normal Kindle UI again.
#  - dash.sh dies -> restore the Kindle UI.
RUN="$(cd "$(dirname "$0")" && pwd)"
LOG="$RUN/dash.log"
USB_DIR=/mnt/us/dashboard

# shellcheck disable=SC1091
[ -f "$RUN/local/env.sh" ] && . "$RUN/local/env.sh"

log() { echo "$(date) supervisor: $*" >>"$LOG"; }

# On Kindles the real storage is usually /mnt/base-us with /mnt/us layered on
# top; /mnt/us can stay "mounted" during USB mode, so watch the real one.
if grep -q " /mnt/base-us " /proc/mounts; then
  STORAGE_MNT=/mnt/base-us
else
  STORAGE_MNT=/mnt/us
fi

storage_ok() {
  grep -q " $STORAGE_MNT " /proc/mounts && [ -f "$USB_DIR/start.sh" ]
}

# Copy the RAM log + latest image to /mnt/us so they can be read from a PC.
sync_files() {
  storage_ok || return 0
  if [ "$(wc -c <"$LOG")" -gt 200000 ]; then
    tail -c 100000 "$LOG" >"$LOG.tmp" && mv -f "$LOG.tmp" "$LOG"
  fi
  cp -f "$LOG" "$USB_DIR/logs/dash.log" 2>/dev/null
  if [ -s "$RUN/dash.png" ] && ! cmp -s "$RUN/dash.png" "$USB_DIR/dash.png"; then
    cp -f "$RUN/dash.png" "$USB_DIR/dash.png" 2>/dev/null
  fi
}

stop_dashboard_only() {
  pkill -f "kindle-dash/dash.sh" 2>/dev/null
  pkill -f "kindle-dash/power-watch.sh" 2>/dev/null
  pkill -f "dd if=/dev/input/event" 2>/dev/null
  pkill -f "lipc-wait-event com.lab126.powerd" 2>/dev/null
}

restore_ui_and_exit() {
  log "$1 -> restoring Kindle UI"
  sync_files
  ("$RUN/stop.sh" >>"$LOG" 2>&1 &) # double fork: stop.sh kills us
  exit 0
}

on_usb_connected() {
  log "USB storage connected -> dashboard stopped, waiting for eject"
  stop_dashboard_only
  /usr/sbin/eips -c >/dev/null 2>&1
  sleep 1
  /usr/sbin/eips 3 20 "Dashboard stopped: USB connected" >/dev/null 2>&1
  /usr/sbin/eips 3 22 "Eject on the PC to return to the Kindle" >/dev/null 2>&1

  # wait for the PC to eject (storage comes back to the Kindle)
  while ! storage_ok; do sleep 3; done
  log "USB ejected"
  /usr/sbin/eips 3 24 "Ejected, starting Kindle..." >/dev/null 2>&1
  sleep 5
  restore_ui_and_exit "back from USB"
}

"$RUN/dash.sh" >>"$LOG" 2>&1 &
dash_pid=$!
"$RUN/power-watch.sh" >>"$LOG" 2>&1 &
log "running from $RUN (dash.sh pid $dash_pid), watching $STORAGE_MNT"
log "mounts: $(grep -E ' /mnt/(us|base-us) ' /proc/mounts | awk '{print $1" on "$2" ("$3")"}' | tr '\n' ';')"
log "volumd driveModeState=$(lipc-get-prop com.lab126.volumd driveModeState 2>&1)"

last_size=0
while true; do
  sleep 5
  storage_ok || on_usb_connected
  kill -0 "$dash_pid" 2>/dev/null || restore_ui_and_exit "dash.sh exited"
  size=$(wc -c <"$LOG")
  if [ "$size" != "$last_size" ]; then
    sync_files
    last_size=$size
  fi
done
