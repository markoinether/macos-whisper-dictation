#!/bin/zsh
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required. Install it from https://brew.sh/ and rerun this script." >&2
  exit 1
fi

brew install portaudio ffmpeg

if [ ! -d venv ]; then
  python3 -m venv venv
fi

source venv/bin/activate
python -m pip install --upgrade pip wheel
python -m pip install -r requirements.txt

chmod +x launch-macos.command run.sh "Whisper Dictation.app/Contents/MacOS/whisper-dictation"
mkdir -p "$HOME/Library/Logs/whisper-dictation"

echo "Setup complete."
echo "Launch with: open \"$(pwd)/Whisper Dictation.app\""
echo "Then grant Microphone and Accessibility permissions if macOS prompts."
