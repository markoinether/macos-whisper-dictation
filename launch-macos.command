#!/bin/zsh

set -euo pipefail

cd "$(dirname "$0")"
source venv/bin/activate
mkdir -p "$HOME/Library/Logs/whisper-dictation"

# Override this at launch time if you want a different trigger:
# WHISPER_DICTATION_KEYS='hyper+a+space' ./launch-macos.command
KEY_COMBINATION="${WHISPER_DICTATION_KEYS:-hyper+space}"
DICTIONARY_KEY_COMBINATION="${WHISPER_DICTATION_DICTIONARY_KEYS:-hyper+i}"
DICTIONARY_PATH="${WHISPER_DICTATION_DICTIONARY:-$HOME/Library/Application Support/whisper-dictation/dictionary.txt}"

exec python -u whisper-dictation.py \
  --model_name turbo \
  --key_combination "$KEY_COMBINATION" \
  --dictionary_key_combination "$DICTIONARY_KEY_COMBINATION" \
  --language sk,en \
  --dictionary_path "$DICTIONARY_PATH" "$@" \
  >> "$HOME/Library/Logs/whisper-dictation/stdout.log" \
  2>> "$HOME/Library/Logs/whisper-dictation/stderr.log"
