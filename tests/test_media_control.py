import unittest
from unittest import mock
import threading

import media_control


class MediaControlTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.states = {"Music": "paused", "Spotify": None}

        self.platform_patcher = mock.patch("media_control.platform.system", return_value="Darwin")
        self.platform_patcher.start()

        self.running_patcher = mock.patch(
            "media_control.is_app_running",
            side_effect=lambda app: self.states.get(app) is not None,
        )
        self.running_patcher.start()

        self.state_patcher = mock.patch(
            "media_control.media_player_state",
            side_effect=lambda app: self.states.get(app),
        )
        self.state_patcher.start()

        self.script_patcher = mock.patch(
            "media_control.run_osascript",
            side_effect=self._record_script,
        )
        self.script_patcher.start()

    def tearDown(self):
        mock.patch.stopall()

    def _record_script(self, script, timeout=2.0):
        self.calls.append(script)
        return ""

    def test_paused_media_is_not_resumed(self):
        state = media_control.pause_media_playback()
        self.assertEqual(state, {})

        self.states["Music"] = "playing"
        media_control.pause_hotkey_started_media_playback(state)
        self.assertTrue(any('tell application "Music" to pause' in call for call in self.calls))

        self.calls.clear()
        media_control.resume_media_playback(state)
        self.assertEqual(self.calls, [])

    def test_playing_media_is_resumed_only_if_pause_succeeded(self):
        self.states["Music"] = "playing"
        state = media_control.pause_media_playback()
        self.assertEqual(state, {"Music": True})

        self.calls.clear()
        media_control.resume_media_playback(state)
        self.assertTrue(any('tell application "Music" to play' in call for call in self.calls))

    def test_failed_pause_is_not_remembered_for_resume(self):
        self.script_patcher.stop()
        self.script_patcher = mock.patch("media_control.run_osascript", return_value=None)
        self.script_patcher.start()

        self.states["Music"] = "playing"
        state = media_control.pause_media_playback()
        self.assertEqual(state, {})

    def test_canceled_media_worker_does_nothing_before_start(self):
        cancel_event = threading.Event()
        cancel_event.set()

        with mock.patch("media_control.pause_media_playback") as pause:
            media_control.manage_media_playback(cancel_event)

        pause.assert_not_called()

    def test_media_worker_resumes_only_apps_it_paused(self):
        cancel_event = threading.Event()
        state = {"Music": True}

        with (
            mock.patch("media_control.pause_media_playback", return_value=state),
            mock.patch("media_control.HOTKEY_MEDIA_GUARD_DELAYS", ()),
            mock.patch("media_control.resume_media_playback") as resume,
        ):
            worker = threading.Thread(
                target=media_control.manage_media_playback,
                args=(cancel_event,),
            )
            worker.start()
            cancel_event.set()
            worker.join(timeout=1)

        self.assertFalse(worker.is_alive())
        resume.assert_called_once_with(state)


if __name__ == "__main__":
    unittest.main()
