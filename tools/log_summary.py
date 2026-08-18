#!/usr/bin/env python3
import argparse
from collections import Counter
from pathlib import Path
import re


DEFAULT_LOG = Path.home() / "Library" / "Logs" / "whisper-dictation" / "stdout.log"


def summarize(lines):
    listening = Counter()
    transcribed = Counter()
    discarded = 0
    replacements = 0
    media_paused = Counter()
    media_resumed = Counter()
    osascript_failures = 0

    for line in lines:
        if "Listening (" in line:
            match = re.search(r"Listening \(([^)]+)\)", line)
            if match:
                listening[match.group(1)] += 1
        if "Transcribed as:" in line:
            match = re.search(r"Transcribed as:\s*(\S+)", line)
            if match:
                transcribed[match.group(1)] += 1
        if "Discarded likely silence/hallucination" in line:
            discarded += 1
        if "Starting a replacement recording" in line:
            replacements += 1
        if "osascript failed:" in line:
            osascript_failures += 1
        match = re.search(r"Paused (Spotify|Music)", line)
        if match:
            media_paused[match.group(1)] += 1
        match = re.search(r"Resumed (Spotify|Music)", line)
        if match:
            media_resumed[match.group(1)] += 1

    return {
        "recordings_started": dict(listening),
        "transcribed_languages": dict(transcribed),
        "discarded_results": discarded,
        "replacement_recordings": replacements,
        "media_paused": dict(media_paused),
        "media_resumed": dict(media_resumed),
        "osascript_failures": osascript_failures,
    }


def main():
    parser = argparse.ArgumentParser(description="Summarize Whisper Dictation usage logs.")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--lines", type=int, default=300)
    args = parser.parse_args()

    if not args.log.exists():
        raise SystemExit(f"Log file not found: {args.log}")

    lines = args.log.read_text(encoding="utf-8", errors="replace").splitlines()[-args.lines:]
    summary = summarize(lines)

    print(f"Log: {args.log}")
    print(f"Lines analyzed: {len(lines)}")
    for key, value in summary.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
