import importlib.util
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np


def load_app_module():
    repo_root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "whisper_dictation_app",
        repo_root / "whisper-dictation.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


app = load_app_module()


class DummyKeyboard:
    def __init__(self):
        self.text = ""

    def type(self, element):
        self.text += element


class BlockingTranscriber:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()

    def transcribe(self, *_args, cancel_event=None, **_kwargs):
        self.started.set()
        self.release.wait(timeout=1)
        return cancel_event is None or not cancel_event.is_set()


class FakeAudioStream:
    def read(self, frames_per_buffer, exception_on_overflow=False):
        del exception_on_overflow
        time.sleep(0.005)
        return np.zeros(frames_per_buffer, dtype=np.int16).tobytes()

    def stop_stream(self):
        pass

    def close(self):
        pass


class FakeAudioInterface:
    def open(self, **_kwargs):
        return FakeAudioStream()

    def terminate(self):
        pass


class WhisperDictationTests(unittest.TestCase):
    def test_canceled_transcription_stops_waiting_for_model(self):
        cancel_event = threading.Event()
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.model_lock = threading.Lock()
        transcriber.model_lock.acquire()
        transcriber._trim_silence = lambda audio: audio
        result = []
        thread = threading.Thread(
            target=lambda: result.append(
                transcriber.transcribe(
                    np.zeros(1, dtype=np.float32),
                    cancel_event=cancel_event,
                )
            )
        )
        thread.start()
        time.sleep(0.02)
        cancel_event.set()
        thread.join(timeout=0.2)

        try:
            self.assertFalse(thread.is_alive())
            self.assertEqual(result, [False])
        finally:
            transcriber.model_lock.release()

    def test_output_commit_and_cancellation_are_atomic(self):
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.output_lock = threading.Lock()
        transcriber.pykeyboard = DummyKeyboard()
        copy_started = threading.Event()
        allow_copy = threading.Event()
        cancel_event = threading.Event()

        def copy_to_clipboard(_text):
            copy_started.set()
            allow_copy.wait(timeout=1)

        transcriber._copy_to_clipboard = copy_to_clipboard
        commit_thread = threading.Thread(
            target=transcriber._commit_output,
            args=("complete output", cancel_event),
        )
        commit_thread.start()
        self.assertTrue(copy_started.wait(timeout=1))

        cancel_thread = threading.Thread(target=transcriber.cancel, args=(cancel_event,))
        cancel_thread.start()
        cancel_thread.join(timeout=0.2)
        self.assertFalse(cancel_thread.is_alive())
        self.assertFalse(cancel_event.is_set())

        allow_copy.set()
        commit_thread.join(timeout=1)

        self.assertEqual(transcriber.pykeyboard.text, "complete output")
        self.assertFalse(cancel_event.is_set())

    def test_replacement_recording_waits_for_old_stream_to_close(self):
        close_started = threading.Event()
        allow_close = threading.Event()
        open_streams = 0
        max_open_streams = 0
        stream_lock = threading.Lock()

        class SlowCloseStream(FakeAudioStream):
            def close(self):
                nonlocal open_streams
                close_started.set()
                allow_close.wait(timeout=1)
                with stream_lock:
                    open_streams -= 1

        class TrackingAudioInterface(FakeAudioInterface):
            def open(self, **_kwargs):
                nonlocal open_streams, max_open_streams
                with stream_lock:
                    open_streams += 1
                    max_open_streams = max(max_open_streams, open_streams)
                return SlowCloseStream()

        transcriber = BlockingTranscriber()
        transcriber.release.set()
        recorder = app.Recorder(transcriber)
        with mock.patch.object(app.pyaudio, "PyAudio", TrackingAudioInterface):
            self.assertTrue(recorder.start("sk"))
            time.sleep(0.02)
            recorder.stop()
            self.assertTrue(close_started.wait(timeout=1))
            self.assertTrue(recorder.start("sk"))
            time.sleep(0.02)
            self.assertEqual(max_open_streams, 1)
            allow_close.set()
            time.sleep(0.03)
            recorder.stop()

        self.assertEqual(max_open_streams, 1)

    def test_superseded_transcription_cannot_copy_or_type(self):
        started = threading.Event()
        release = threading.Event()
        cancel_event = threading.Event()
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.model_lock = threading.Lock()
        transcriber.output_lock = threading.Lock()
        transcriber.dictionary_entries = []
        transcriber.pykeyboard = DummyKeyboard()
        transcriber._copy_to_clipboard = mock.Mock()

        def transcribe_with_strategy(*_args):
            started.set()
            release.wait(timeout=1)
            return {"language": "sk", "text": "stale output", "segments": []}

        transcriber._transcribe_with_strategy = transcribe_with_strategy
        result = []
        thread = threading.Thread(
            target=lambda: result.append(
                transcriber.transcribe(
                    np.full(16000, 0.1, dtype=np.float32),
                    language="sk",
                    cancel_event=cancel_event,
                )
            )
        )
        thread.start()
        self.assertTrue(started.wait(timeout=1))
        cancel_event.set()
        release.set()
        thread.join(timeout=1)

        self.assertEqual(result, [False])
        transcriber._copy_to_clipboard.assert_not_called()
        self.assertEqual(transcriber.pykeyboard.text, "")

    def test_new_recording_replaces_blocked_transcription_immediately(self):
        transcriber = BlockingTranscriber()
        recorder = app.Recorder(transcriber)
        finished = threading.Event()
        statuses = []

        def on_finished(_session_id, status):
            statuses.append(status)
            finished.set()

        recorder.on_finished = on_finished

        with mock.patch.object(app.pyaudio, "PyAudio", FakeAudioInterface):
            self.assertTrue(recorder.start("sk"))
            time.sleep(0.02)
            recorder.stop()
            self.assertTrue(transcriber.started.wait(timeout=1))

            try:
                self.assertTrue(recorder.start("sk"))
                transcriber.release.set()
                time.sleep(0.05)
                self.assertEqual(statuses, [])
            finally:
                recorder.stop()
                transcriber.release.set()

            self.assertTrue(finished.wait(timeout=1))

        self.assertEqual(statuses, ["finished"])

    def test_type_text_preserves_internal_spaces(self):
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.pykeyboard = DummyKeyboard()

        transcriber._type_text("hello world from test")

        self.assertEqual(transcriber.pykeyboard.text, "hello world from test")

    def test_type_text_strips_leading_spaces_only(self):
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.pykeyboard = DummyKeyboard()

        transcriber._type_text(" leading space")

        self.assertEqual(transcriber.pykeyboard.text, "leading space")

    def test_parse_language_list_accepts_names_and_deduplicates(self):
        self.assertEqual(app.parse_language_list(" slovak, english, en "), ["sk", "en"])

    def test_dictionary_loader_limits_and_ignores_comments(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dictionary_path = os.path.join(tmpdir, "dictionary.txt")
            with open(dictionary_path, "w", encoding="utf-8") as dictionary_file:
                dictionary_file.write("# comment\n")
                dictionary_file.write("first # inline comment\n")
                for index in range(app.MAX_DICTIONARY_ENTRIES + 5):
                    dictionary_file.write(f"entry-{index}\n")

            entries = app.load_dictionary_entries(dictionary_path)

        self.assertEqual(entries[0], "first")
        self.assertEqual(len(entries), app.MAX_DICTIONARY_ENTRIES)

    def test_quiet_audio_is_discarded(self):
        transcriber = app.SpeechTranscriber.__new__(app.SpeechTranscriber)
        transcriber.HALLUCINATIONS = app.SpeechTranscriber.HALLUCINATIONS
        transcriber.MIN_PEAK_ENERGY = app.SpeechTranscriber.MIN_PEAK_ENERGY
        transcriber.MIN_RMS_ENERGY = app.SpeechTranscriber.MIN_RMS_ENERGY
        transcriber.HIGH_NO_SPEECH_THRESHOLD = app.SpeechTranscriber.HIGH_NO_SPEECH_THRESHOLD
        transcriber._normalize_for_match = app.SpeechTranscriber._normalize_for_match.__get__(
            transcriber,
            app.SpeechTranscriber,
        )

        self.assertTrue(
            transcriber._should_discard_result(
                np.zeros(16000, dtype=np.float32),
                {"segments": []},
                "thank you",
            )
        )


if __name__ == "__main__":
    unittest.main()
