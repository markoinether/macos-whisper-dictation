#!/bin/zsh

set -euo pipefail

cd "$(dirname "$0")"
source venv/bin/activate
mkdir -p "$HOME/Library/Logs/whisper-dictation"

# Override this at launch time if you want a different trigger:
# WHISPER_DICTATION_KEYS='cmd_r+shift' ./launch-macos.command
KEY_COMBINATION="${WHISPER_DICTATION_KEYS:-hyper+space}"

exec python -u whisper-dictation.py --model_name turbo --key_combination "$KEY_COMBINATION" --language sk,en "$@" \
  >> "$HOME/Library/Logs/whisper-dictation/stdout.log" \
  2>> "$HOME/Library/Logs/whisper-dictation/stderr.log"
