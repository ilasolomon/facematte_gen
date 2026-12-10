#!/usr/bin/env bash
# Create the Python environment for the Facematte In-Between Generator (Linux/macOS).
# Uses python3 by default; override with e.g. PYTHON=python3.12 ./setup.sh
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
"$PYTHON" -m venv "$DIR/.venv"
"$DIR/.venv/bin/python" -m pip install --upgrade pip
"$DIR/.venv/bin/python" -m pip install -r "$DIR/requirements.txt"
echo
echo "Done. Start the app with ./run_gui.sh"
