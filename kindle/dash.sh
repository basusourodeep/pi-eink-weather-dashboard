#!/usr/bin/env sh
DEBUG=${DEBUG:-false}
[ "$DEBUG" = true ] && set -x

DIR="$(dirname "$0")"
DASH_PNG="$DIR/dash.png"
FETCH_DASHBOARD_CMD="$DIR/local/fetch-dashboard.sh"
LOW_BATTERY_CMD="$DIR/local/low-battery.sh"

REFRESH_SCHEDULE=${REFRESH_SCHEDULE:-"2,32 8-17 * * MON-FRI"}
FULL_DISPLAY_REFRESH_RATE=${FULL_DISPLAY_REFRESH_RATE:-0}
SLEEP_SCREEN_INTERVAL=${SLEEP_SCREEN_INTERVAL:-3600}
RTC=/sys/devices/platform/mxc_rtc.0/wakeup_enable

LIGHT_OFF=${LIGHT_OFF:-true}
LIGHT_SAVE=/var/local/kindle-dash-fl-intensity # user's light level, restored by stop.sh

LOW_BATTERY_REPORTING=${LOW_BATTERY_REPORTING:-false}
LOW_BATTERY_THRESHOLD_PERCENT=${LOW_BATTERY_THRESHOLD_PERCENT:-10}

num_refresh=0

init() {
  if [ -z "$TIMEZONE" ] || [ -z "$REFRESH_SCHEDULE" ]; then
    echo "Missing required configuration."
    echo "Timezone: ${TIMEZONE:-(not set)}."
    echo "Schedule: ${REFRESH_SCHEDULE:-(not set)}."
    exit 1
  fi

  echo "Starting dashboard with $REFRESH_SCHEDULE refresh..."

  stop_kindle_ui
  initctl stop webreader >/dev/null 2>&1
  echo powersave >/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
  lipc-set-prop com.lab126.powerd preventScreenSaver 1
  light_off

  show_last_image
}

stop_kindle_ui() {
  # Stop the Kindle UI so it doesn't draw over the dashboard.
  # Old firmware: /etc/init.d/framework. 5.x firmware: upstart jobs.
  if [ -x /etc/init.d/framework ]; then
    /etc/init.d/framework stop
  else
    stop lab126_gui >/dev/null 2>&1 || stop framework >/dev/null 2>&1
  fi

  # Wait until it has really stopped (it repaints the library while shutting
  # down), then give its last repaint time to land before we draw.
  waited=0
  while [ "$waited" -lt 20 ]; do
    status lab126_gui 2>/dev/null | grep -q "start/" || break
    sleep 1
    waited=$((waited + 1))
  done
  sleep 2
  echo "Kindle UI stopped (${waited}s)"
}

show_last_image() {
  # Show the last dashboard right away with a full refresh: no white gap and
  # no ghosting of the library while Wi-Fi connects and the new one loads.
  if [ -s "$DASH_PNG" ]; then
    echo "Showing last dashboard image"
    /usr/sbin/eips -f -g "$DASH_PNG" >/dev/null 2>&1
    num_refresh=1
  else
    # nothing cached: make the first real draw a full refresh
    num_refresh=$FULL_DISPLAY_REFRESH_RATE
  fi
}

prepare_sleep() {
  echo "Preparing sleep"

  /usr/sbin/eips -f -g "$DIR/sleeping.png"

  # Give screen time to refresh
  sleep 2

  # Ensure a full screen refresh is triggered after wake from sleep
  num_refresh=$FULL_DISPLAY_REFRESH_RATE
}

refresh_dashboard() {
  echo "Refreshing dashboard"
  "$DIR/wait-for-wifi.sh" "$WIFI_TEST_IP"

  "$FETCH_DASHBOARD_CMD" "$DASH_PNG"
  fetch_status=$?

  if [ "$fetch_status" -ne 0 ]; then
    echo "Not updating screen, fetch-dashboard returned $fetch_status"
    return 1
  fi

  if [ "$num_refresh" -eq "$FULL_DISPLAY_REFRESH_RATE" ]; then
    num_refresh=0

    # trigger a full refresh once in every 4 refreshes, to keep the screen clean
    echo "Full screen refresh"
    /usr/sbin/eips -f -g "$DASH_PNG" >/dev/null 2>&1
  else
    echo "Partial screen refresh"
    /usr/sbin/eips -g "$DASH_PNG" >/dev/null 2>&1
  fi

  num_refresh=$((num_refresh + 1))
}

wifi_off() {
  # Save battery: Wi-Fi is only needed while fetching.
  # wait-for-wifi.sh turns it back on before the next fetch.
  if [ "$WIFI_OFF_BETWEEN" = true ]; then
    lipc-set-prop com.lab126.wifid enable 0 >/dev/null 2>&1
    sleep 3
    echo "Wi-Fi off until next refresh (enable=$(lipc-get-prop com.lab126.wifid enable 2>&1), cmState=$(lipc-get-prop com.lab126.wifid cmState 2>&1))"
  fi
}

light_off() {
  # E-ink needs no front light; it was left at brightness 120 (a big drain).
  [ "$LIGHT_OFF" = true ] || return 0
  if [ ! -f "$LIGHT_SAVE" ]; then
    lvl=$(lipc-get-prop com.lab126.powerd flIntensity 2>/dev/null | tr -dc '0-9')
    [ -n "$lvl" ] && [ "$lvl" -gt 0 ] && echo "$lvl" >"$LIGHT_SAVE"
  fi
  lipc-set-prop com.lab126.powerd flIntensity 0 >/dev/null 2>&1
  for f in /sys/class/backlight/*/brightness; do
    [ -w "$f" ] && echo 0 >"$f"
  done
}

log_battery_stats() {
  battery_level=$(gasgauge-info -c)
  # diagnostics: voltage, current (negative = draining), front light, charger
  volt=$(gasgauge-info -v 2>/dev/null)
  curr=$(gasgauge-info -l 2>/dev/null)
  light=$(cat /sys/class/backlight/*/brightness 2>/dev/null | head -1)
  usb=$(cat /sys/class/power_supply/*/online 2>/dev/null | tr '\n' ' ')
  echo "$(date) Battery level: $battery_level. volt=$volt current=$curr light=$light charger=$usb"

  if [ "$LOW_BATTERY_REPORTING" = true ]; then
    battery_level_numeric=${battery_level%?}
    if [ "$battery_level_numeric" -le "$LOW_BATTERY_THRESHOLD_PERCENT" ]; then
      "$LOW_BATTERY_CMD" "$battery_level_numeric"
    fi
  fi
}

# Candidate wake alarms; ones that fail to wake us get dropped.
WAKEALARMS=${WAKEALARMS:-"/sys/class/rtc/rtc1/wakealarm /sys/class/rtc/rtc0/wakealarm"}
suspend_failures=0

disable_suspend() {
  echo "Suspend disabled for this session: $1"
  USE_SUSPEND=false
}

rtc_sleep() {
  duration=$1

  # Short waits aren't worth a suspend/resume cycle.
  if [ "$DEBUG" = true ] || [ "$USE_SUSPEND" != true ] || [ "$duration" -lt 60 ]; then
    sleep "$duration"
    return
  fi

  wakealarm=""
  for w in $WAKEALARMS; do
    if [ -w "$w" ]; then
      wakealarm=$w
      break
    fi
  done
  if [ -z "$wakealarm" ]; then
    disable_suspend "no usable RTC wake alarm"
    sleep "$duration"
    return
  fi

  echo 0 >"$wakealarm" 2>/dev/null
  if ! echo "+$duration" >"$wakealarm" 2>/dev/null; then
    WAKEALARMS=$(echo "$WAKEALARMS" | sed "s|$wakealarm||")
    echo "Could not set $wakealarm, trying the next one next time"
    sleep "$duration"
    return
  fi

  echo "Suspending for ${duration}s (alarm: $wakealarm)"
  sync
  before=$(date +%s)
  echo mem >/sys/power/state 2>/dev/null
  suspend_status=$?
  after=$(date +%s)
  slept=$((after - before))
  echo 0 >"$wakealarm" 2>/dev/null
  echo "Woke after ${slept}s (planned ${duration}s)"

  if [ "$suspend_status" -ne 0 ] || [ "$slept" -lt $((duration / 2)) ]; then
    # Suspend refused, or something (button, USB, charger) woke us early.
    suspend_failures=$((suspend_failures + 1))
    [ "$suspend_failures" -ge 3 ] && disable_suspend "3 suspends in a row failed or ended early"
    remaining=$((duration - slept))
    [ "$remaining" -gt 0 ] && sleep "$remaining"
  elif [ "$slept" -gt $((duration + 120)) ]; then
    # The alarm never fired; something else woke us much later. Don't use it again.
    echo "$wakealarm did not wake the Kindle (late by $((slept - duration))s)"
    WAKEALARMS=$(echo "$WAKEALARMS" | sed "s|$wakealarm||")
    [ -z "$(echo "$WAKEALARMS" | tr -d ' ')" ] && disable_suspend "no wake alarm works"
    suspend_failures=0
  else
    suspend_failures=0
  fi
}

# REFRESH_SCHEDULE may hold several cron lines separated by ";": wake for the soonest.
next_wakeup() {
  best=""
  old_ifs=$IFS
  IFS=';'
  for sched in $REFRESH_SCHEDULE; do
    IFS=$old_ifs
    secs=$("$DIR/next-wakeup" --schedule="$sched" --timezone="$TIMEZONE")
    case "$secs" in
      '' | *[!0-9]*) echo "next-wakeup rejected schedule '$sched': $secs" >&2; IFS=';'; continue ;;
    esac
    if [ -z "$best" ] || [ "$secs" -lt "$best" ]; then best=$secs; fi
    IFS=';'
  done
  IFS=$old_ifs
  echo "$best"
}

main_loop() {
  while true; do
    cycle_start=$(date +%s)
    log_battery_stats
    light_off

    next_wakeup_secs=$(next_wakeup)
    # Guard against an empty/garbage answer (seen in logs as "next wakeup in s").
    case "$next_wakeup_secs" in
      '' | *[!0-9]*) echo "next-wakeup returned '$next_wakeup_secs', using 600s"; next_wakeup_secs=600 ;;
    esac
    # Never spin: wait at least 30s between refreshes.
    [ "$next_wakeup_secs" -lt 30 ] && next_wakeup_secs=30

    if [ "$next_wakeup_secs" -gt "$SLEEP_SCREEN_INTERVAL" ]; then
      action="sleep"
      prepare_sleep
    else
      action="suspend"
      refresh_dashboard
      wifi_off
    fi

    # take a bit of time before going to sleep, so this process can be aborted
    sleep 10

    echo "Going to $action, next wakeup in ${next_wakeup_secs}s (awake $(( $(date +%s) - cycle_start ))s this cycle)"

    rtc_sleep "$next_wakeup_secs"
  done
}

init
main_loop
