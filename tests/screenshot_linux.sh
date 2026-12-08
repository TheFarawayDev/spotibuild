#!/usr/bin/env bash
# Launches the app on a virtual X display and saves screenshots.
# Usage: tests/screenshot_linux.sh <command to start the app...>
# Needs: Xvfb, python3 with Pillow. Output: screenshots/linux-*.png
set -euo pipefail
OUT="${SCREENSHOT_DIR:-screenshots}"
mkdir -p "$OUT"
DEMO="$(mktemp -d)"
"${SCREENSHOT_PYTHON:-python3}" tests/make_demo_drive.py "$DEMO"
PY="${SCREENSHOT_PYTHON:-python3}"

Xvfb :99 -screen 0 1280x860x24 >/dev/null 2>&1 &
XPID=$!
trap 'kill $XPID 2>/dev/null || true; rm -rf "$DEMO"' EXIT
sleep 1
export DISPLAY=:99

shoot() {  # name, seconds-to-wait, extra env...
  local name="$1" wait="$2"; shift 2
  env "$@" "${APP[@]}" --path "$DEMO" --smoke-test 9 &
  local pid=$!
  sleep "$wait"
  "$PY" -c "from PIL import ImageGrab; ImageGrab.grab(xdisplay=':99').save('$OUT/linux-$name.png')" \
    && echo "saved $OUT/linux-$name.png" || echo "(screenshot tool unavailable; still checking the window)"
  wait "$pid"   # fails the script if the window reported an error
}

APP=("$@")
FAKE=(MUSICDRIVESYNC_SPOTDL='["'"$PY"'","tests/fake_spotdl.py"]' MUSICDRIVESYNC_FFMPEG="$(command -v "$PY")")
shoot main 5 "${FAKE[@]}"
shoot syncing 4 "${FAKE[@]}" MDS_DEMO_DIALOG=syncing
shoot add 5 "${FAKE[@]}" MDS_DEMO_DIALOG=add
shoot prune 4 "${FAKE[@]}" MDS_DEMO_DIALOG=prune
shoot settings 4 "${FAKE[@]}" MDS_DEMO_DIALOG=settings
shoot settings-pc 4 "${FAKE[@]}" MDS_DEMO_DIALOG=settings-pc
shoot menu 4 "${FAKE[@]}" MDS_DEMO_DIALOG=menu
shoot drive 4 "${FAKE[@]}" MDS_DEMO_DIALOG=drive
shoot setup 6 MDS_SHOW_SETUP=1 MUSICDRIVESYNC_SPOTDL=/nonexistent PATH=/usr/bin:/bin MUSICDRIVESYNC_FFMPEG=
