#!/usr/bin/env zsh
set -euo pipefail
SCRIPT_DIR="${0:A:h}"
exec python3 "$SCRIPT_DIR/ree_runner.py" "$@"
