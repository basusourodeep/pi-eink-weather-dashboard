#!/usr/bin/env sh

# Export environment variables here
export DASHBOARD_URL=${DASHBOARD_URL:-http://YOUR_PI_IP:8000/status.png}
export WIFI_TEST_IP=${WIFI_TEST_IP:-YOUR_PI_IP}
# Refresh plan (several cron lines separated by ";", the soonest one wins).
# Fetches run 3 min after the Pi renders status.png (Pi: :00/:10/... - see its crontab).
#   00:00-05:59 every day : hourly
#   06:00-23:59 Mon-Fri   : every 20 min
#   06:00-23:59 Sat, Sun  : every 10 min
export REFRESH_SCHEDULE=${REFRESH_SCHEDULE:-"3 0-5 * * *;3,23,43 6-23 * * MON-FRI;3,13,23,33,43,53 6-23 * * SAT,SUN"}
export TIMEZONE=${TIMEZONE:-"Asia/Kolkata"}
# By default, partial screen updates are used to update the screen,
# to prevent the screen from flashing. After a few partial updates,
# the screen will start to look a bit distorted (due to e-ink ghosting).
# This number determines when a full refresh is triggered. By default it's
# triggered after 4 partial updates.
export FULL_DISPLAY_REFRESH_RATE=${FULL_DISPLAY_REFRESH_RATE:-4}

# When the time until the next wakeup is greater or equal to this number,
# the dashboard will not be refreshed anymore, but instead show a
# 'kindle is sleeping' screen. This can be useful if your schedule only runs
# during the day, for example.
export SLEEP_SCREEN_INTERVAL=3600

export LOW_BATTERY_REPORTING=${LOW_BATTERY_REPORTING:-false}
export LOW_BATTERY_THRESHOLD_PERCENT=10

# true  = deep-suspend between refreshes (best battery, needs a working RTC wake alarm)
# false = stay awake and just sleep (Wi-Fi stays up, most reliable, more battery use)
export USE_SUSPEND=${USE_SUSPEND:-true}

# true = turn Wi-Fi off after each fetch, back on just before the next one
# (saves battery; each refresh takes ~5-20s longer while Wi-Fi reconnects)
export WIFI_OFF_BETWEEN=${WIFI_OFF_BETWEEN:-true}

# true = keep the front light off while the dashboard runs (restored by stop.sh)
export LIGHT_OFF=${LIGHT_OFF:-true}
