#!/usr/bin/env bash
# Launch the Facematte In-Between Generator (Linux/macOS).
# Arguments (keyframes, folders or a .fmsession file) are passed on.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$DIR/.venv/bin/python"
if [ ! -x "$PY" ]; then
    echo "The Python environment is missing. Run ./setup.sh first." >&2
    exit 1
fi
exec "$PY" "$DIR/facematte_gui.py" "$@"
