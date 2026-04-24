# Whisper Dictation

Offline macOS dictation using faster-whisper/CTranslate2 with Whisper models. The app runs as a menu bar utility, records while toggled by a global shortcut, transcribes locally, copies the result to the clipboard, and types it into the active app.

## Current Defaults

- Trigger: `hyper+space`
- `hyper` means `cmd+ctrl+alt`
- Model: `turbo`
- Languages: `sk,en`
- Device: `auto`, which prefers CUDA if CTranslate2 supports it and otherwise uses CPU
- Compute type: `auto`, which uses `float16` on CUDA and `int8` on CPU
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
cd whisper-dictation
./setup-macos.sh
```

The first Whisper run may download the selected model into your user cache.

## Launch

Preferred launch:

```bash
open "Whisper Dictation.app"
```

Fallback launch:

```bash
./launch-macos.command
```

Direct CLI launch:

```bash
./run.sh --model_name turbo --key_combination hyper+space --language sk,en --device auto --compute_type auto
```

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
WHISPER_DICTATION_KEYS="hyper+space"
WHISPER_DICTATION_MODEL="turbo"
WHISPER_DICTATION_LANGUAGE="sk,en"
WHISPER_DICTATION_DEVICE="auto"
WHISPER_DICTATION_COMPUTE_TYPE="auto"
```

Examples:

```bash
WHISPER_DICTATION_LANGUAGE="sk" open "Whisper Dictation.app"
WHISPER_DICTATION_DEVICE="cpu" open "Whisper Dictation.app"
WHISPER_DICTATION_COMPUTE_TYPE="float32" open "Whisper Dictation.app"
WHISPER_DICTATION_MODEL="small" open "Whisper Dictation.app"
```

For the command launcher:

```bash
WHISPER_DICTATION_KEYS="cmd_r+shift" ./launch-macos.command
```

## Models

Available model names come from `faster-whisper`. Common models:

- `tiny.en`, `tiny`
- `base.en`, `base`
- `small.en`, `small`
- `medium.en`, `medium`
- `large-v1`, `large-v2`, `large-v3`, `large`
- `large-v3-turbo`, `turbo`
- `distil-large-v2`, `distil-medium.en`, `distil-small.en`, `distil-large-v3`, `distil-large-v3.5`

`turbo` is the current default because it gives strong accuracy with better speed than the full large models.

## How Transcription Works

1. The global hotkey toggles recording.
2. Audio is captured from the default microphone at 16 kHz mono.
3. Audio is converted from `int16` samples to normalized `float32`.
4. If multiple languages are configured, the app detects among the allowlist.
5. faster-whisper transcribes with the selected language.
6. Likely silence/hallucination output is discarded.
7. Slovak output has diacritics stripped.
8. Text is copied to the clipboard and typed into the active application.

## Speed Notes

Fastest simple options:

- Use one fixed language such as `sk` or `en` to skip language detection.
- Use a smaller model such as `small` or `base`.
- Keep `--compute_type auto` for CPU `int8` speed.
- Use `--compute_type float32` if CPU quantization hurts accuracy on your real samples.

On Apple Silicon, faster-whisper does not use PyTorch MPS. It runs through CTranslate2 on CPU unless you are on a CUDA machine.
