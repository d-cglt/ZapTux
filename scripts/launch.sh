#!/bin/sh
# Launch the experimental ZapTux app regardless of the current directory.
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

# Source launches try the experimental X11/EGL renderer; set 0 to use software.
if [ "${ZAPTUX_GL_WORKER+x}" != x ]; then
    ZAPTUX_GL_WORKER=1
    export ZAPTUX_GL_WORKER
fi

# Use a prepared source-only stage unless the developer chose another value.
if [ "${ZAPTUX_STREAMLINK_SITE+x}" != x ] && [ -d "$project_dir/build/streamlink-site/streamlink" ]; then
    ZAPTUX_STREAMLINK_SITE="$project_dir/build/streamlink-site"
    export ZAPTUX_STREAMLINK_SITE
fi
exec python3 "$project_dir/app/main.py" "$@"
