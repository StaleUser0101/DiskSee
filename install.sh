#!/bin/sh
set -eu

if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' 'DiskSee needs Python 3.11 or newer. Install Python 3 with venv and ensurepip using your distribution package manager.' >&2
    exit 1
fi
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec python3 -I -B "$script_dir/scripts/user_install.py" install "$@"
