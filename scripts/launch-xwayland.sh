#!/bin/sh
# Run ZapTux through XWayland without changing the desktop session.
set -eu
exec env QT_QPA_PLATFORM=xcb "$(dirname -- "$0")/launch.sh" "$@"
