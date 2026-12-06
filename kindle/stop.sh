#!/usr/bin/env sh
# Stop the dashboard and give the Kindle back its normal UI.
#   stop.sh             -> stop everything and restore the Kindle UI
#   stop.sh --keep-ui   -> only kill dashboard processes (used by start.sh)

for pid in $(pgrep -f "kindle-dash/") $(pgrep -f "dashboard/dash.sh") $(pgrep -f "dashboard/power-watch.sh"); do
  [ "$pid" = "$$" ] && continue
  kill "$pid" 2>/dev/null
done
# leftovers blocked on input devices / lipc
pkill -f "dd if=/dev/input/event" 2>/dev/null
pkill -f "lipc-wait-event com.lab126.powerd" 2>/dev/null

[ "$1" = "--keep-ui" ] && exit 0

lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
lipc-set-prop com.lab126.wifid enable 1 2>/dev/null # dashboard may have left it off
echo ondemand >/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null
# give back the front light level the dashboard switched off
if [ -f /var/local/kindle-dash-fl-intensity ]; then
  lipc-set-prop com.lab126.powerd flIntensity "$(cat /var/local/kindle-dash-fl-intensity)" 2>/dev/null
  rm -f /var/local/kindle-dash-fl-intensity
fi

start_ui() {
  if [ -x /etc/init.d/framework ]; then
    /etc/init.d/framework start
  else
    start lab126_gui >/dev/null 2>&1 || start framework >/dev/null 2>&1
  fi
}

ui_running() {
  [ -x /etc/init.d/framework ] && return 0 # old firmware: can't check, assume ok
  status lab126_gui 2>/dev/null | grep -q "start/running" ||
    status framework 2>/dev/null | grep -q "start/running"
}

for attempt in 1 2 3; do
  start_ui
  waited=0
  while [ "$waited" -lt 30 ] && ! ui_running; do
    sleep 2
    waited=$((waited + 2))
  done
  if ui_running; then
    echo "$(date) Dashboard stopped, Kindle UI restored (attempt $attempt)"
    break
  fi
  echo "$(date) Kindle UI not running yet ($(status lab126_gui 2>&1)), retrying"
done

# Save the final log to /mnt/us if it is available.
if grep -q " /mnt/us " /proc/mounts; then
  for d in /tmp/kindle-dash /var/local/kindle-dash; do
    [ -f "$d/dash.log" ] && cp -f "$d/dash.log" /mnt/us/dashboard/logs/dash.log
  done
fi
exit 0
