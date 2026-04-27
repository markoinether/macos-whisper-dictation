#!/bin/zsh

set -euo pipefail

cd "$(dirname "$0")"
source venv/bin/activate
mkdir -p "$HOME/Library/Logs/whisper-dictation"

# Override these at launch time if you want different triggers:
# WHISPER_DICTATION_ENGLISH_KEYS='hyper+space' WHISPER_DICTATION_SLOVAK_KEYS='hyper+shift+space' ./launch-macos.command
ENGLISH_KEY_COMBINATION="${WHISPER_DICTATION_ENGLISH_KEYS:-hyper+space}"
SLOVAK_KEY_COMBINATION="${WHISPER_DICTATION_SLOVAK_KEYS:-hyper+shift+space}"
DICTIONARY_KEY_COMBINATION="${WHISPER_DICTATION_DICTIONARY_KEYS:-hyper+space+backspace}"
DICTIONARY_PATH="${WHISPER_DICTATION_DICTIONARY:-$HOME/Library/Application Support/whisper-dictation/dictionary.txt}"

exec python -u whisper-dictation.py \
  --model_name turbo \
  --english_key_combination "$ENGLISH_KEY_COMBINATION" \
  --slovak_key_combination "$SLOVAK_KEY_COMBINATION" \
  --dictionary_key_combination "$DICTIONARY_KEY_COMBINATION" \
  --language sk,en \
  --dictionary_path "$DICTIONARY_PATH" "$@" \
  >> "$HOME/Library/Logs/whisper-dictation/stdout.log" \
  2>> "$HOME/Library/Logs/whisper-dictation/stderr.log"
