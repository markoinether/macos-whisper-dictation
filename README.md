# macOS Whisper Dictation

Offline macOS dictation using OpenAI Whisper. The app runs as a menu bar utility, records while toggled by a global shortcut, transcribes locally, copies the result to the clipboard, and types it into the active app.

## Current Defaults

- English trigger: `hyper+space`
- Slovak trigger: `hyper+s`
- Dictionary trigger: `hyper+i`
- Optional auto-language trigger: configure `--key_combination` separately
- `hyper` means `cmd+ctrl+alt`
- Model: `turbo`
- Languages: `sk,en`
- Device: `auto`, which prefers CUDA, then Apple MPS, then CPU
- Menu bar status: gray dot when idle, red dot while recording, orange dot while transcribing
- Sounds: start beep on activation, different stop beep on deactivation
- Logs: `~/Library/Logs/whisper-dictation/`

## Files

- `whisper-dictation.py`: main app, recorder, hotkey listener, language detection, transcription.
- `Whisper Dictation.app`: hidden macOS menu bar app launcher. This is the recommended launch path.
- `launch-macos.command`: Terminal-based fallback launcher.
- `run.sh`: direct CLI launcher.
- `setup-macos.sh`: installs Homebrew dependencies, creates `venv`, installs Python dependencies.
- `requirements.txt`: pip dependencies.
- `pyproject.toml`: Poetry metadata/dependencies.

## Install On A New Mac

Clone or copy this folder, then run:

```bash
cd macos-whisper-dictation
./setup-macos.sh
```

The first Whisper run may download the selected model into your user cache.

Clone directly from GitHub after the repository is pushed:

```bash
git clone https://github.com/markoinether/macos-whisper-dictation.git
cd macos-whisper-dictation
./setup-macos.sh
open "Whisper Dictation.app"
```

## Launch

Preferred launch:

```bash
open "Whisper Dictation.app"
```

Fallback launch:

```bash
./launch-macos.command
```

Auto-language direct CLI launch with a separate auto shortcut:

```bash
./run.sh --model_name turbo --key_combination hyper+a+space --language sk,en --device auto
```

Default language-specific direct CLI launch:

```bash
./run.sh --model_name turbo --english_key_combination hyper+space --slovak_key_combination hyper+s --language sk,en --device auto
```

Running `./run.sh` with no arguments also uses the current defaults: model `turbo`, languages `sk,en`, device `auto`, English `hyper+space`, Slovak `hyper+s`, and dictionary `hyper+i`.

## Permissions

macOS must allow:

- Microphone access for recording.
- Accessibility access for the global shortcut and simulated typing.

If the shortcut does nothing, check:

```bash
tail -n 200 ~/Library/Logs/whisper-dictation/stdout.log
tail -n 200 ~/Library/Logs/whisper-dictation/stderr.log
```

If Accessibility is missing, open:

```bash
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
```

Then grant access to `Whisper Dictation.app` or the Python app macOS lists for the process.

## Add At Login

Use System Settings:

1. Open Login Items.
2. Add `Whisper Dictation.app`.
3. Restart or log out/in.

Do not use `launch-macos.command` as the login item unless you specifically want Terminal involved.

## Changing Settings

Environment variables used by the app launcher:

```bash
WHISPER_DICTATION_ENGLISH_KEYS="hyper+space"
WHISPER_DICTATION_SLOVAK_KEYS="hyper+s"
WHISPER_DICTATION_DICTIONARY_KEYS="hyper+i"
WHISPER_DICTATION_MODEL="turbo"
WHISPER_DICTATION_LANGUAGE="sk,en"
WHISPER_DICTATION_DEVICE="auto"
WHISPER_DICTATION_DICTIONARY="$HOME/Library/Application Support/whisper-dictation/dictionary.txt"
```

Examples:

```bash
WHISPER_DICTATION_LANGUAGE="sk" open "Whisper Dictation.app"
WHISPER_DICTATION_DEVICE="cpu" open "Whisper Dictation.app"
WHISPER_DICTATION_MODEL="small" open "Whisper Dictation.app"
```

For the command launcher:

```bash
WHISPER_DICTATION_ENGLISH_KEYS="cmd_r+shift" WHISPER_DICTATION_SLOVAK_KEYS="cmd_r+s" ./launch-macos.command
```

## Models

Available OpenAI Whisper models depend on the installed `openai-whisper` package. Common models:

- `tiny.en`, `tiny`
- `base.en`, `base`
- `small.en`, `small`
- `medium.en`, `medium`
- `large-v1`, `large-v2`, `large-v3`, `large`
- `large-v3-turbo`, `turbo`

`turbo` is the current default because it gives strong accuracy with better speed than the full large models.

## How Transcription Works

1. The global hotkey toggles recording.
2. Audio is captured from the default microphone at 16 kHz mono.
3. Audio is converted from `int16` samples to normalized `float32`.
4. Leading and trailing silence is trimmed before transcription.
5. `hyper+space` forces English and skips language detection.
6. `hyper+s` forces Slovak and skips language detection.
7. Menu/manual auto mode keeps the configured allowlist logic: with `sk,en`, the app detects between Slovak and English, then transcribes once with the selected language.
8. Whisper runs deterministically and does not condition each segment on previous generated text.
9. Low-confidence, high-silence, over-compressed, or unexpected-script segments are discarded.
10. Likely silence/hallucination output is discarded.
11. Slovak output has diacritics stripped.
12. Text is copied to the clipboard and typed into the active application.

If a hotkey is pressed while transcription is already running, the app cancels that active transcription by replacing the current Python process, reloads Whisper, and automatically starts the requested replacement recording.

## Custom Vocabulary

Add unusual words, names, or project terms one per line:

```bash
mkdir -p "$HOME/Library/Application Support/whisper-dictation"
printf "tapir\n" >> "$HOME/Library/Application Support/whisper-dictation/dictionary.txt"
```

The app passes this list to Whisper as `initial_prompt` context. It biases recognition toward those terms, but it does not force output.

Open this file from the menu bar app with `hyper+i`.

## Speed Notes

Fastest simple options:

- Use the default language-specific hotkeys to skip language detection.
- Use a smaller model such as `small` or `base`.
- Keep `--device auto` on Apple Silicon so PyTorch can use MPS.

For a larger performance project, evaluate `faster-whisper` against real Slovak and English samples.
