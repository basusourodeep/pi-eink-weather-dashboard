#!/usr/bin/env sh
# Make sure Wi-Fi is up and $1 (the dashboard server) answers ping.
# Turns Wi-Fi on explicitly (it is often off after resume) and, if that
# doesn't work, toggles it off/on once before giving up.
test_ip=$1

if [ -z "$test_ip" ]; then
  echo "No test ip specified"
  exit 1
fi

reachable() { ping -c 1 -W 2 "$test_ip" >/dev/null 2>&1; }

wait_reachable() { # $1 = max seconds
  waited=0
  while [ "$waited" -lt "$1" ]; do
    reachable && return 0
    sleep 1
    waited=$((waited + 3))
  done
  return 1
}

wifi_on() {
  lipc-set-prop com.lab126.wifid enable 1 >/dev/null 2>&1
  lipc-set-prop com.lab126.cmd ensureConnection "wifi" >/dev/null 2>&1
}

reachable && { echo "Wi-Fi connected"; exit 0; }

wifi_on
if wait_reachable 45; then
  echo "Wi-Fi connected"
  exit 0
fi

echo "Server not reachable (wifid state: $(lipc-get-prop com.lab126.wifid cmState 2>/dev/null)), toggling Wi-Fi"
lipc-set-prop com.lab126.wifid enable 0 >/dev/null 2>&1
sleep 3
wifi_on
if wait_reachable 60; then
  echo "Wi-Fi connected after toggle"
  exit 0
fi

echo "Couldn't connect to Wi-Fi / reach $test_ip"
exit 1
