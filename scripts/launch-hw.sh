#!/bin/sh
# Request experimental native video and X11/EGL fallback via the source launcher.
set -eu
exec env ZAPTUX_NATIVE_VIDEO=1 ZAPTUX_GL_WORKER=1 "$(dirname -- "$0")/launch.sh" "$@"
