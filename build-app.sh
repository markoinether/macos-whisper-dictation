#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
source venv/bin/activate

pip install --quiet --upgrade py2app

rm -rf build dist

python setup.py py2app

echo
echo "Built: dist/Whisper Dictation Local.app"
echo "Drag it into /Applications or run: open 'dist/Whisper Dictation Local.app'"
