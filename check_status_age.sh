#!/bin/sh
# Warn in make_status.log when the dashboard image stops updating.
# Run from cron every 10 minutes (at :05, :15, ...) on the Pi; logs while the image is stale.
DIR="$(cd "$(dirname "$0")" && pwd)"
IMG="$DIR/kindle_auto/status.png"
LOG="$DIR/make_status.log"
# Allowed age follows the render schedule (see crontab): hourly 00-05, every 20 min
# on weekdays, every 10 min on weekends; plus some slack.
HOUR=$(date +%-H); DOW=$(date +%u)          # DOW: 1=Mon .. 7=Sun
if [ "$HOUR" -lt 6 ]; then MAX_MIN=75
elif [ "$DOW" -le 5 ]; then MAX_MIN=30
else MAX_MIN=20
fi
if [ ! -f "$IMG" ]; then
    echo "$(date '+%F %T') STALE: $IMG is missing" >> "$LOG"
    exit 1
fi
AGE_MIN=$(( ( $(date +%s) - $(stat -c %Y "$IMG") ) / 60 ))
if [ "$AGE_MIN" -gt "$MAX_MIN" ]; then
    echo "$(date '+%F %T') STALE: status.png not updated for $AGE_MIN min" >> "$LOG"
    exit 1
fi
