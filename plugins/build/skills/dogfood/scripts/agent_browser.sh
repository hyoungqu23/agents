#!/bin/sh
exec python3 -B "$(dirname "$0")/agent_browser.py" "$@"
