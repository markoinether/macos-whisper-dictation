#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew is required to install PortAudio. Install Homebrew first: https://brew.sh" >&2
    exit 1
fi

brew install portaudio

python3 - <<'PY'
import sys

version = sys.version_info
if not ((3, 10) <= (version.major, version.minor) < (3, 13)):
    raise SystemExit(
        "Whisper Dictation Local requires Python 3.10, 3.11, or 3.12. "
        f"Found {version.major}.{version.minor}."
    )
PY

python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip wheel setuptools
python -m pip install -r requirements.txt

echo "Setup complete. Launch with: open 'Whisper Dictation Local.app'"
