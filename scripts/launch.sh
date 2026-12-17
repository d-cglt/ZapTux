#!/bin/sh
# Launch the experimental ZapTux app regardless of the current directory.
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 "$project_dir/app/main.py" "$@"
