import platform
import subprocess
import threading

MEDIA_APPS = ("Spotify", "Music")
HOTKEY_MEDIA_GUARD_DELAYS = (0.15, 0.45)
MEDIA_CONTROL_LOCK = threading.Lock()


def run_osascript(script, timeout=2.0):
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip()
            print(f"osascript failed: {message}", flush=True)
            return None
        return result.stdout.strip()
    except Exception as exc:
        print(f"osascript failed: {exc}", flush=True)
        return None


def is_app_running(app):
    result = run_osascript(f'return application "{app}" is running')
    return result == "true"


def media_player_state(app):
    if not is_app_running(app):
        return None

    return run_osascript(f'tell application "{app}" to return (player state as string)')


def pause_media_playback():
    state = {}
    if platform.system() != "Darwin":
        return state

    for app in MEDIA_APPS:
        player_state = media_player_state(app)
        if player_state == "playing":
            if run_osascript(f'tell application "{app}" to pause') is not None:
                state[app] = True
                print(f"Paused {app}", flush=True)

    return state


def resume_media_playback(state):
    if not state or platform.system() != "Darwin":
        return

    for app in MEDIA_APPS:
        if state.get(app):
            if not is_app_running(app):
                continue
            if run_osascript(f'tell application "{app}" to play') is not None:
                print(f"Resumed {app}", flush=True)


def pause_hotkey_started_media_playback(state):
    if platform.system() != "Darwin":
        return

    state = state or {}
    for app in MEDIA_APPS:
        if state.get(app):
            continue

        if media_player_state(app) == "playing":
            if run_osascript(f'tell application "{app}" to pause') is not None:
                print(f"Paused {app} after hotkey-triggered playback.", flush=True)


def manage_media_playback(cancel_event):
    with MEDIA_CONTROL_LOCK:
        if cancel_event.is_set():
            return

        state = pause_media_playback()
        previous_delay = 0
        for delay in HOTKEY_MEDIA_GUARD_DELAYS:
            if cancel_event.wait(max(0, delay - previous_delay)):
                break
            pause_hotkey_started_media_playback(state)
            previous_delay = delay

        cancel_event.wait()
        resume_media_playback(state)
