# macOS Whisper Dictation Local

Whisper Dictation Local is an offline macOS dictation app using OpenAI Whisper. It runs as a hidden menu bar utility, records while toggled by a global shortcut, transcribes locally, copies the result to the clipboard, and types it into the active app.

## Current Defaults

- **English dictation trigger**: `hyper+space` (forces English)
- **Slovak dictation trigger**: `hyper+s` (forces Slovak)
- **Dictionary trigger**: `hyper+shift+d` (opens custom vocabulary file)
- **Restart trigger**: `hyper+shift+r` (restarts Whisper Dictation)
- `hyper` means `cmd+ctrl+alt`
- Model: `turbo`
- Device: `auto` — prefers CUDA, then Apple MPS, then CPU
- Menu bar status: text label, `Dict: idle` / `Dict: rec` / `Dict: tx`
- Sounds: start beep on activation, different stop beep on deactivation
- Logs: `~/Library/Logs/whisper-dictation/`

The optional `--key_combination` auto-language hotkey is **off by default**. The original auto-detect codepath still exists if you want to opt back in via `--key_combination`/`-k`, but the standard usage is one hotkey per language.

## Files

| Path | Purpose |
|---|---|
| `whisper-dictation.py` | Main app: recorder, hotkey listener, language handling, transcription. |
| `Whisper Dictation Local.app/` | Source-tree menu bar bundle. Runs the script via the local `venv`. Convenient for development. |
| `setup.py` | py2app configuration for building a self-contained `.app`. |
| `build-app.sh` | One-command build: produces `dist/Whisper Dictation Local.app`. |
| `install-app.sh` | Copies the built standalone app into `/Applications`, re-signs it ad hoc, and restarts the LaunchAgent if loaded. |
| `setup-macos.sh` | Installs Homebrew dependencies, creates `venv`, and installs Python dependencies. |
| `run.sh` | Direct CLI launcher (uses `venv`). |
| `requirements.txt` | pip dependencies. |
| `pyproject.toml` | Poetry metadata/dependencies. |

`launch-macos.command` was removed because `.command` files always open Terminal.app on launch.

## Install On A New Mac

```bash
git clone https://github.com/markoinether/macos-whisper-dictation.git
cd macos-whisper-dictation
./setup-macos.sh
open "Whisper Dictation Local.app"
```

The first Whisper run downloads the selected model into `~/.cache/whisper/`.

## Launch

Two variants of the app are produced by this repo:

### A. Source-tree bundle (`Whisper Dictation Local.app/` in the repo)

Runs the script using `venv` next to the bundle. Convenient during development, but **not portable** — moving the bundle out of the repo breaks it.

```bash
open "Whisper Dictation Local.app"
```

### B. Standalone bundle (`dist/Whisper Dictation Local.app`, built via py2app)

Self-contained. Embeds Python, torch, whisper, etc. Portable — drag into `/Applications` or share between machines.

```bash
./build-app.sh
open "dist/Whisper Dictation Local.app"
```

First build takes ~3–5 minutes and produces a ~600 MB bundle. Whisper model weights are still downloaded to `~/.cache/whisper/` on first transcription.

The standalone is **not code-signed/notarized**. macOS Gatekeeper blocks it on first launch — right-click → Open to bypass once.

### C. Direct CLI

```bash
./run.sh
```

Custom flags:

```bash
./run.sh --english_key_combination hyper+space --slovak_key_combination hyper+s
```

## Permissions

macOS must allow:

- **Microphone** access for recording.
- **Accessibility** access for the global shortcut and simulated typing.
- **Input Monitoring** access for low-level global hotkey listening.
- **Automation** access for controlling Music or Spotify when the app pauses/resumes media during dictation.

Permissions are **per-app bundle** on macOS. Granting access to the source-tree `Whisper Dictation Local.app` does **not** carry over to the standalone `dist/Whisper Dictation Local.app` or vice versa — each will prompt on first use.

The installed app uses the distinct identity `com.markus.whisper-dictation-local` at `/Applications/Whisper Dictation Local.app`. This replaces the previous app identity so macOS presents a fresh, unambiguous permission entry.

At startup, the app checks Accessibility, Input Monitoring, and Microphone access before loading the Whisper model. If a required permission is missing, it opens the relevant System Settings pane and exits; grant the permission, then launch the app again.

If a shortcut does nothing, check the logs:

```bash
tail -n 200 ~/Library/Logs/whisper-dictation/stdout.log
tail -n 200 ~/Library/Logs/whisper-dictation/stderr.log
```

If Accessibility is missing:

```bash
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
```

Then grant access to `Whisper Dictation Local.app` (or to the Python interpreter macOS lists for the process).

If Input Monitoring is missing:

```bash
open "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
```

Then add and enable the currently launched app bundle.

If Microphone access is missing:

```bash
open "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
```

Then enable `Whisper Dictation Local.app`. If recording still fails after permission is enabled, the log now prints the default input device plus all PyAudio input devices reported by macOS.

## Add At Login

System Settings → General → Login Items → add `Whisper Dictation Local.app` (either the source-tree bundle or the standalone built one). Both have `LSUIElement=true`, so they launch hidden — no Dock icon, no Terminal window.

## Changing Settings

The bundled launcher reads these env vars:

```bash
WHISPER_DICTATION_ENGLISH_KEYS="hyper+space"
WHISPER_DICTATION_SLOVAK_KEYS="hyper+s"
WHISPER_DICTATION_DICTIONARY_KEYS="hyper+shift+d"
WHISPER_DICTATION_RESTART_KEYS="hyper+shift+r"
WHISPER_DICTATION_MODEL="turbo"
WHISPER_DICTATION_DEVICE="auto"
WHISPER_DICTATION_DICTIONARY="$HOME/Library/Application Support/whisper-dictation/dictionary.txt"
WHISPER_DICTATION_DISABLE_MEDIA_CONTROL="0"
```

Examples:

```bash
WHISPER_DICTATION_DEVICE="cpu" open "Whisper Dictation Local.app"
WHISPER_DICTATION_MODEL="small" open "Whisper Dictation Local.app"
WHISPER_DICTATION_ENGLISH_KEYS="cmd_r+shift" open "Whisper Dictation Local.app"
WHISPER_DICTATION_DISABLE_MEDIA_CONTROL="1" open "Whisper Dictation Local.app"
```

Note: env vars set in your shell only propagate into apps launched via `open` from that shell. To override on every login, set them in a launchd plist or wrap the `.app` in a shell launcher.

## Models

Common Whisper models:

- `tiny.en`, `tiny`
- `base.en`, `base`
- `small.en`, `small`
- `medium.en`, `medium`
- `large-v1`, `large-v2`, `large-v3`, `large`
- `large-v3-turbo`, `turbo`

`turbo` is the current default — strong accuracy with better speed than the full large models.

## How Transcription Works

1. A language-specific global hotkey toggles recording. `hyper+space` records as English, `hyper+s` as Slovak.
2. Audio is captured from the default microphone at 16 kHz mono.
3. `int16` samples are normalized to `float32`.
4. Leading and trailing silence is trimmed.
5. Whisper transcribes with the language already forced — no detection step.
6. Whisper runs deterministically (`temperature=0`) and does not condition each segment on previous generated text.
7. Low-confidence, high-silence, over-compressed, or unexpected-script segments are discarded.
8. Likely silence/hallucination outputs are discarded.
9. Slovak output has diacritics stripped.
10. Text is copied to the clipboard and typed into the active application.

If a hotkey is pressed while a transcription is still running, the app immediately starts a replacement recording and marks the older transcription as superseded. The old inference is allowed to finish safely, but its text is discarded. Whisper stays loaded and the hotkeys remain active throughout. Inference jobs are serialized, so the replacement recording can begin immediately even if its transcription must briefly wait for the superseded inference to release the model.

Press `hyper+shift+r` to restart Whisper Dictation without using Activity Monitor or Terminal.

While recording, the app pauses Spotify and Music if either is actively playing, and resumes only the apps it paused after recording stops. If the `space` key from a hotkey accidentally starts a paused media app, the app pauses it again and does not resume it later. Failures in those AppleScript calls are logged but do not block dictation.

Set `WHISPER_DICTATION_DISABLE_MEDIA_CONTROL=1` or pass `--disable_media_control` to leave Music and Spotify completely untouched.

## Custom Vocabulary

Add unusual words, names, or project terms one per line:

```bash
mkdir -p "$HOME/Library/Application Support/whisper-dictation"
printf "tapir\n" >> "$HOME/Library/Application Support/whisper-dictation/dictionary.txt"
```

The app passes this list to Whisper as `initial_prompt` context. It biases recognition toward those terms but does not force the output.

Open the file from the menu bar app with `hyper+shift+d`.

The dictionary file must be UTF-8. Empty lines and text after `#` are ignored. To keep prompts bounded, the app reads at most 200 entries and trims the combined vocabulary prompt to 1200 characters.

## Building The Standalone `.app` (py2app)

```bash
./build-app.sh
```

Bump `APP_VERSION` in `version.py` before every behavior-changing rebuild. `setup.py` writes that value into `CFBundleShortVersionString` and `CFBundleVersion`, and the app logs the version at startup. This is important for permission debugging because macOS privacy entries can look identical after an in-place app update.

Internals:

- `setup.py` raises Python's recursion limit (torch's module graph is deeper than the default 1000-frame limit, which crashes `modulegraph`).
- `tiktoken_ext.openai_public` is added to `includes` because `tiktoken_ext` is a namespace package and py2app can't auto-discover it via `packages`.
- `LSUIElement=true`, `NSMicrophoneUsageDescription`, and `NSAppleEventsUsageDescription` are written into the bundled `Info.plist`.

Build output: `dist/Whisper Dictation Local.app`. Build artifacts (`build/`, `dist/`, `*.egg-info/`) are gitignored.

Re-running `build-app.sh` deletes `build/` and `dist/` first.

## Speed Notes

- Forced-language hotkeys (the new defaults) skip the detection step — already the fastest path.
- Use a smaller model such as `small` or `base` for further latency wins.
- Keep `--device auto` on Apple Silicon so PyTorch uses MPS.
- For a larger performance project, evaluate `faster-whisper` against real Slovak and English samples.

## Troubleshooting

**Terminal window opens on launch.** You're launching the deleted `launch-macos.command`, or a Login Item / Shortcut still points at it. Replace any reference with `Whisper Dictation Local.app`.

**Hotkeys don't fire.** Accessibility permission is missing or was granted to a different bundle (e.g. you used the source-tree version, then switched to the standalone). Re-grant for the bundle currently launched.

**The app exits right after launch.** Check `~/Library/Logs/whisper-dictation/stdout.log`. Missing Accessibility, Input Monitoring, or Microphone permission now causes an intentional early exit before the model loads.

**Permissions still fail after allowing the app.** macOS may keep a stale TCC record for the same bundle identifier/path after an in-place rebuild. Reset the affected records, relaunch, then approve the prompts/settings again:

```bash
tccutil reset Accessibility com.markus.whisper-dictation-local
tccutil reset ListenEvent com.markus.whisper-dictation-local
tccutil reset Microphone com.markus.whisper-dictation-local
open "/Applications/Whisper Dictation Local.app"
```

**Music or Spotify does not pause/resume.** macOS may be waiting for Automation permission for the current app bundle. Allow `Whisper Dictation Local.app` to control the media app when prompted.

## Tests

Run lightweight regression tests without launching the app:

```bash
./venv/bin/python -m unittest discover -s tests
```

Summarize recent runtime usage from the app logs:

```bash
./venv/bin/python tools/log_summary.py --lines 300
```

**Standalone won't open ("damaged" or "unidentified developer").** It's unsigned. Right-click the bundle → Open → Open. Required only on first launch.

**`build-app.sh` fails with `RecursionError`.** Make sure `setup.py` still calls `sys.setrecursionlimit(10000)` near the top.

**`build-app.sh` fails on `tiktoken_ext`.** It must be in `includes` (as `tiktoken_ext.openai_public`), not `packages` — namespace packages can't be auto-discovered by py2app.
