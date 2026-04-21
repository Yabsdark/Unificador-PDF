#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV_DIR="$ROOT_DIR/.venv"
DIST_DIR="$ROOT_DIR/dist-mac"

if [ ! -d "$VENV_DIR" ]; then
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

python -m pip install -U pip
python -m pip install -r "$ROOT_DIR/requirements.txt"

rm -rf "$ROOT_DIR/build" "$DIST_DIR"
WORK_PATH="$ROOT_DIR/_pyi_work_$(date +%Y%m%d_%H%M%S)"

python -m PyInstaller \
  --noconfirm \
  --clean \
  --workpath "$WORK_PATH" \
  --distpath "$DIST_DIR" \
  "$ROOT_DIR/unificador_pdf.spec"

if [ -d "$DIST_DIR/UnificadorPDF.app" ]; then
  echo "OK -> APP en: $DIST_DIR/UnificadorPDF.app"
else
  echo "OK -> build en: $DIST_DIR"
fi
