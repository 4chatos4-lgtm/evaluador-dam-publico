#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "===================================================================="
echo "  PANEL CENTRAL HTML - EVALUADOR DAM"
echo "===================================================================="
echo

if command -v python3 >/dev/null 2>&1; then
    exec python3 panel_web.py "$@"
elif command -v python >/dev/null 2>&1; then
    exec python panel_web.py "$@"
else
    echo "[ERROR] No se encontró Python 3 en el PATH." >&2
    exit 1
fi
