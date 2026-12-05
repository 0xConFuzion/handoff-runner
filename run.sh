#!/usr/bin/env bash
# Launch Handoff Runner.
#
#   ./run.sh              # start and open a browser
#   ./run.sh --no-open    # start without opening a browser
#   ./run.sh --port 9000  # pick a port
set -euo pipefail

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

if [ -d ".venv" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
  PYTHON="python"
fi

if ! "$PYTHON" -c "import flask" >/dev/null 2>&1; then
  echo "Flask is not installed for $PYTHON."
  echo "Create a virtual environment first:"
  echo "  python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi

exec "$PYTHON" app.py "$@"
