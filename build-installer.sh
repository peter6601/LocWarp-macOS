#!/usr/bin/env bash
# LocWarp, one-shot build: backend exe + Electron DMG (macOS).
#
# Prereqs (install once):
#   - Python 3.13 (brew install python@3.13)
#   - pip install -r backend/requirements.txt pyinstaller
#   - Node.js 18+ (brew install node)
#   - cd frontend && npm install && npm install -D electron-builder

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

# Pick a python3 binary (Homebrew first, then system).
PYTHON_BIN=""
for candidate in /opt/homebrew/bin/python3.13 /usr/local/bin/python3.13 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$candidate" ]; then
    PYTHON_BIN="$candidate"
    break
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "❌ python3 not found"; exit 1
fi
echo "Using $PYTHON_BIN"

echo
echo "============================================================"
echo " [1/3] Build backend with PyInstaller"
echo "============================================================"
cd "$ROOT/backend"
"$PYTHON_BIN" -m PyInstaller locwarp-backend.spec --noconfirm --distpath "$ROOT/dist-py" --workpath "$ROOT/build-py/backend"

echo
echo "============================================================"
echo " [2/3] Build frontend (Vite)"
echo "============================================================"
cd "$ROOT/frontend"
npm run build

echo
echo "============================================================"
echo " [3/3] Package Electron DMG (electron-builder)"
echo "============================================================"
npx electron-builder --mac dmg

echo
echo "============================================================"
echo " DONE — DMG at frontend/release/"
echo "============================================================"
ls -1 "$ROOT/frontend/release/"*.dmg 2>/dev/null || true
