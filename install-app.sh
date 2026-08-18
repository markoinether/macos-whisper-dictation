#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d "dist/Whisper Dictation Local.app" ]; then
    echo "dist/Whisper Dictation Local.app missing; run ./build-app.sh first." >&2
    exit 1
fi

DEST="/Applications/Whisper Dictation Local.app"
APP_PROCESS_PATTERN='^/Applications/Whisper Dictation Local\.app/Contents/MacOS/(Whisper Dictation Local|python)( |$)'

app_pids=()
while IFS= read -r pid; do
    if [ -n "$pid" ]; then
        app_pids+=("$pid")
    fi
done < <(pgrep -f "$APP_PROCESS_PATTERN" || true)

if [ "${#app_pids[@]}" -gt 0 ]; then
    kill -TERM "${app_pids[@]}"
    for _ in {1..10}; do
        running=0
        for pid in "${app_pids[@]}"; do
            if kill -0 "$pid" 2>/dev/null; then
                running=1
                break
            fi
        done
        if [ "$running" -eq 0 ]; then
            break
        fi
        sleep 0.5
    done

    if [ "$running" -ne 0 ]; then
        echo "Whisper Dictation Local did not stop; installation aborted." >&2
        exit 1
    fi
fi

if [ -d "$DEST" ]; then
    rsync -a --delete "dist/Whisper Dictation Local.app/" "$DEST/"
    echo "Updated $DEST in place (bundle identity preserved)."
else
    cp -R "dist/Whisper Dictation Local.app" "$DEST"
    echo "Installed $DEST."
fi

codesign --force --deep --sign - "$DEST" 2>&1 | tail -5
echo "Re-signed (ad-hoc)."

open "$DEST"
echo "Launched $DEST."
