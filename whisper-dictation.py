import argparse
import sys
import re
import time
import threading
import queue
import unicodedata
import subprocess
import os
import ctypes
from datetime import datetime
import pyaudio
import numpy as np
import rumps
import torch
from pynput import keyboard
from whisper import available_models, load_model
from whisper.audio import log_mel_spectrogram, pad_or_trim
from whisper.tokenizer import LANGUAGES, TO_LANGUAGE_CODE
import platform
from media_control import (
    manage_media_playback,
)
from version import APP_VERSION

MACOS_ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
MACOS_MICROPHONE_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
)
MACOS_ACCESSIBILITY_MESSAGE = (
    "Whisper Dictation Local needs Accessibility permission before global shortcuts "
    "and automatic typing can work. Enable /Applications/Whisper Dictation Local.app, "
    "then relaunch."
)
LOG_DIR = os.path.expanduser("~/Library/Logs/whisper-dictation")
STDOUT_LOG_PATH = os.path.join(LOG_DIR, "stdout.log")
STDERR_LOG_PATH = os.path.join(LOG_DIR, "stderr.log")
DEFAULT_KEY_COMBINATION = None
DEFAULT_ENGLISH_KEY_COMBINATION = "hyper+space" if platform.system() == "Darwin" else "ctrl+alt"
DEFAULT_SLOVAK_KEY_COMBINATION = "hyper+s" if platform.system() == "Darwin" else None
DEFAULT_DICTIONARY_KEY_COMBINATION = "hyper+shift+d" if platform.system() == "Darwin" else None
DEFAULT_RESTART_KEY_COMBINATION = "hyper+shift+r" if platform.system() == "Darwin" else None
START_SOUND = "/System/Library/Sounds/Tink.aiff"
STOP_SOUND = "/System/Library/Sounds/Pop.aiff"
DEFAULT_DICTIONARY_PATH = os.path.expanduser(
    "~/Library/Application Support/whisper-dictation/dictionary.txt"
)
MAX_DICTIONARY_ENTRIES = 200
MAX_DICTIONARY_PROMPT_CHARS = 1200
_LOG_FILE_HANDLES = []


class TimestampedWriter:
    def __init__(self, stream, name):
        self.stream = stream
        self.name = name
        self._line_start = True

    def write(self, text):
        if not text:
            return 0

        for chunk in text.splitlines(keepends=True):
            if self._line_start and chunk != "\n":
                timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self.stream.write(f"{timestamp} [{self.name}] ")
            self.stream.write(chunk)
            self._line_start = chunk.endswith("\n")
        return len(text)

    def flush(self):
        self.stream.flush()

    def isatty(self):
        return self.stream.isatty()


def install_timestamped_stdio():
    redirect_devnull_stdio_to_logs()
    if not isinstance(sys.stdout, TimestampedWriter):
        sys.stdout = TimestampedWriter(sys.stdout, "stdout")
    if not isinstance(sys.stderr, TimestampedWriter):
        sys.stderr = TimestampedWriter(sys.stderr, "stderr")


def redirect_devnull_stdio_to_logs():
    if _stream_points_to_devnull(sys.stdout):
        sys.stdout = _open_log_stream(STDOUT_LOG_PATH)
    if _stream_points_to_devnull(sys.stderr):
        sys.stderr = _open_log_stream(STDERR_LOG_PATH)


def _stream_points_to_devnull(stream):
    try:
        stream_stat = os.fstat(stream.fileno())
        devnull_stat = os.stat(os.devnull)
    except Exception:
        return False
    return (
        stream_stat.st_dev == devnull_stat.st_dev
        and stream_stat.st_ino == devnull_stat.st_ino
    )


def _open_log_stream(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rotate_log(path)
    stream = open(path, "a", encoding="utf-8", buffering=1)
    _LOG_FILE_HANDLES.append(stream)
    return stream


def rotate_log(path, max_bytes=1048576):
    try:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            backup_path = f"{path}.1"
            if os.path.exists(backup_path):
                os.remove(backup_path)
            os.rename(path, backup_path)
    except OSError:
        pass


def play_sound(path):
    if platform.system() != "Darwin" or not os.path.exists(path):
        return

    try:
        subprocess.Popen(
            ["afplay", path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        print(f"Could not play sound {path}: {exc}", flush=True)


def restart_app_process():
    print("Restarting Whisper Dictation Local by hotkey.", flush=True)
    os.execvpe(sys.executable, [sys.executable] + sys.argv, os.environ.copy())


def create_status_icon(name, color):
    if platform.system() != "Darwin":
        return None

    try:
        import AppKit
    except Exception as exc:
        print(f"Could not create status icon: {exc}", flush=True)
        return None

    try:
        icon_dir = os.path.join(
            os.path.expanduser("~"),
            "Library",
            "Application Support",
            "whisper-dictation",
        )
        os.makedirs(icon_dir, exist_ok=True)
        icon_path = os.path.join(icon_dir, f"status-{name}.png")

        image_size = 20.0
        dot_size = 10.0
        origin = (image_size - dot_size) / 2.0
        image = AppKit.NSImage.alloc().initWithSize_((image_size, image_size))
        image.lockFocus()
        AppKit.NSColor.clearColor().set()
        AppKit.NSRectFill(AppKit.NSMakeRect(0, 0, image_size, image_size))
        AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(*color).set()
        dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(
            AppKit.NSMakeRect(origin, origin, dot_size, dot_size)
        )
        dot.fill()
        image.unlockFocus()

        image_data = image.TIFFRepresentation()
        image_rep = AppKit.NSBitmapImageRep.imageRepWithData_(image_data)
        png_data = image_rep.representationUsingType_properties_(AppKit.NSPNGFileType, {})
        if png_data is None:
            print(f"Could not encode status icon: {name}", flush=True)
            return None
        png_data.writeToFile_atomically_(icon_path, True)
        return icon_path
    except Exception as exc:
        print(f"Could not create status icon {name}: {exc}", flush=True)
        return None


def load_dictionary_entries(dictionary_path):
    if not dictionary_path:
        return []

    dictionary_path = os.path.expanduser(dictionary_path)
    if not os.path.exists(dictionary_path):
        return []

    entries = []
    try:
        with open(dictionary_path, "r", encoding="utf-8") as dictionary_file:
            for line in dictionary_file:
                entry = line.split("#", 1)[0].strip()
                if entry:
                    entries.append(entry)
                if len(entries) >= MAX_DICTIONARY_ENTRIES:
                    print(
                        f"Dictionary entry limit reached ({MAX_DICTIONARY_ENTRIES}); ignoring the rest.",
                        flush=True,
                    )
                    break
    except OSError as exc:
        print(f"Could not read dictionary file {dictionary_path}: {exc}", flush=True)
        return []
    except UnicodeDecodeError as exc:
        print(f"Dictionary file must be UTF-8 text ({dictionary_path}): {exc}", flush=True)
        return []

    print(f"Loaded {len(entries)} dictionary entr{'y' if len(entries) == 1 else 'ies'} from {dictionary_path}", flush=True)
    return entries


def ensure_dictionary_file(dictionary_path):
    dictionary_path = os.path.expanduser(dictionary_path)
    directory = os.path.dirname(dictionary_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    if not os.path.exists(dictionary_path):
        with open(dictionary_path, "w", encoding="utf-8"):
            pass
    return dictionary_path


def open_dictionary_file(dictionary_path):
    try:
        dictionary_path = ensure_dictionary_file(dictionary_path)
        subprocess.run(["open", dictionary_path], check=False)
        print(f"Opened dictionary file: {dictionary_path}", flush=True)
    except Exception as exc:
        print(f"Could not open dictionary file {dictionary_path}: {exc}", flush=True)


def ensure_macos_accessibility_permission():
    if platform.system() != "Darwin":
        return True

    try:
        import ApplicationServices
    except Exception as exc:
        print(f"Could not check Accessibility permission: {exc}", flush=True)
        return True

    if ApplicationServices.AXIsProcessTrusted():
        return True

    print(MACOS_ACCESSIBILITY_MESSAGE, flush=True)
    try:
        ApplicationServices.AXIsProcessTrustedWithOptions(
            {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
        )
    except Exception as exc:
        print(f"Could not request Accessibility permission: {exc}", flush=True)

    subprocess.run(["open", MACOS_ACCESSIBILITY_SETTINGS_URL], check=False)
    return False


def ensure_macos_microphone_permission():
    if platform.system() != "Darwin":
        return True

    try:
        import AVFoundation
    except Exception as exc:
        print(f"Could not check Microphone permission: {exc}", flush=True)
        return True

    authorization_status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
        AVFoundation.AVMediaTypeAudio
    )
    status = int(authorization_status)
    authorized = int(AVFoundation.AVAuthorizationStatusAuthorized)
    denied = int(AVFoundation.AVAuthorizationStatusDenied)
    restricted = int(AVFoundation.AVAuthorizationStatusRestricted)
    not_determined = int(AVFoundation.AVAuthorizationStatusNotDetermined)

    if status == authorized:
        return True

    if status == not_determined:
        print("Requesting Microphone permission...", flush=True)
        event = threading.Event()
        result = {"granted": False}

        def completion_handler(granted):
            result["granted"] = bool(granted)
            event.set()

        try:
            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVFoundation.AVMediaTypeAudio,
                completion_handler,
            )
        except Exception as exc:
            print(f"Could not request Microphone permission: {exc}", flush=True)
            subprocess.run(["open", MACOS_MICROPHONE_SETTINGS_URL], check=False)
            return False

        if event.wait(30) and result["granted"]:
            return True

        print(
            "Whisper Dictation Local needs Microphone permission to record audio.",
            flush=True,
        )
        subprocess.run(["open", MACOS_MICROPHONE_SETTINGS_URL], check=False)
        return False

    if status in {denied, restricted}:
        print(
            "Whisper Dictation Local does not have Microphone permission. Enable it for "
            "/Applications/Whisper Dictation Local.app under Privacy & Security > Microphone, "
            "then relaunch.",
            flush=True,
        )
        subprocess.run(["open", MACOS_MICROPHONE_SETTINGS_URL], check=False)
        return False

    print(f"Unknown Microphone permission status: {status}", flush=True)
    subprocess.run(["open", MACOS_MICROPHONE_SETTINGS_URL], check=False)
    return False


MACOS_INPUT_MONITORING_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
)


def ensure_macos_input_monitoring_permission():
    if platform.system() != "Darwin":
        return True

    try:
        iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        iokit.IOHIDCheckAccess.argtypes = [ctypes.c_int]
        iokit.IOHIDCheckAccess.restype = ctypes.c_int
        iokit.IOHIDRequestAccess.argtypes = [ctypes.c_int]
        iokit.IOHIDRequestAccess.restype = ctypes.c_bool
    except Exception as exc:
        print(f"Could not check Input Monitoring permission: {exc}", flush=True)
        return True

    kIOHIDRequestTypeListenEvent = 1
    kIOHIDAccessTypeGranted = 0

    try:
        access = iokit.IOHIDCheckAccess(kIOHIDRequestTypeListenEvent)
        if access == kIOHIDAccessTypeGranted:
            return True
    except Exception as exc:
        print(f"Could not query Input Monitoring permission: {exc}", flush=True)
        return True

    print(
        "Whisper Dictation Local needs Input Monitoring permission so global hotkeys "
        "can be detected. Add /Applications/Whisper Dictation Local.app under "
        "Privacy & Security > Input Monitoring, then relaunch.",
        flush=True,
    )
    try:
        if iokit.IOHIDRequestAccess(kIOHIDRequestTypeListenEvent):
            return True
    except Exception as exc:
        print(f"Could not request Input Monitoring permission: {exc}", flush=True)

    subprocess.run(["open", MACOS_INPUT_MONITORING_SETTINGS_URL], check=False)
    return False


def warn_for_unreliable_hotkey(key_combination):
    if not key_combination:
        return

    key_count = len([part for part in key_combination.split("+") if part.strip()])
    if key_count > 3:
        print(
            "Warning: hotkeys with more than three simultaneous keys may not be "
            "detected reliably by all keyboards.",
            flush=True,
        )


def parse_language_list(language_arg):
    if language_arg is None:
        return None

    languages = []
    invalid_languages = []
    for raw_language in language_arg.split(","):
        language = raw_language.strip().lower()
        if not language:
            continue

        language = TO_LANGUAGE_CODE.get(language, language)
        if language not in LANGUAGES:
            invalid_languages.append(raw_language.strip())
            continue

        if language not in languages:
            languages.append(language)

    if invalid_languages:
        raise ValueError(
            "Unsupported language code(s): "
            + ", ".join(invalid_languages)
            + ". Use Whisper language codes such as en, sk, de, or language names such as english."
        )

    return languages or None


def resolve_device(device):
    normalized_device = device.lower()
    if normalized_device == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if platform.system() == "Darwin" and torch.backends.mps.is_available():
            return "mps"
        return "cpu"

    if normalized_device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA was requested, but CUDA is not available in this environment.")

    if normalized_device == "mps" and not torch.backends.mps.is_available():
        raise ValueError("MPS was requested, but PyTorch MPS is not available in this environment.")

    if normalized_device not in {"cpu", "cuda", "mps"}:
        raise ValueError("Unsupported device. Use auto, cpu, cuda, or mps.")

    return normalized_device


class SpeechTranscriber:
    DETECT_CONFIDENCE_THRESHOLD = 0.50
    HALLUCINATIONS = {
        "i",
        "ill",
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "please subscribe",
        "like and subscribe",
        "subtitles by",
        "bye",
        "bye bye",
    }
    MIN_RMS_ENERGY = 0.003
    MIN_PEAK_ENERGY = 0.020
    SILENCE_TRIM_RMS = 0.006
    SILENCE_TRIM_FRAME_SECONDS = 0.03
    SILENCE_TRIM_PADDING_SECONDS = 0.35
    HIGH_NO_SPEECH_THRESHOLD = 0.70
    BAD_SEGMENT_NO_SPEECH_THRESHOLD = 0.75
    BAD_SEGMENT_AVG_LOGPROB_THRESHOLD = -1.20
    BAD_SEGMENT_COMPRESSION_RATIO_THRESHOLD = 3.20

    def __init__(self, model, dictionary_entries=None):
        self.model = model
        self.dictionary_entries = dictionary_entries or []
        self.pykeyboard = keyboard.Controller()
        self.model_lock = threading.Lock()
        self.output_lock = threading.Lock()

    def cancel(self, cancel_event):
        if not self.output_lock.acquire(blocking=False):
            print("Output commit already in progress; allowing it to finish.", flush=True)
            return False
        try:
            cancel_event.set()
            return True
        finally:
            self.output_lock.release()

    def _acquire_model(self, cancel_event):
        while True:
            if cancel_event is not None and cancel_event.is_set():
                print("Discarded superseded transcription before inference.", flush=True)
                return False
            if self.model_lock.acquire(timeout=0.05):
                return True

    def transcribe(self, audio_data, language=None, allowed_languages=None, cancel_event=None):
        audio_data = self._trim_silence(audio_data)
        if not self._acquire_model(cancel_event):
            return False

        try:
            if cancel_event is not None and cancel_event.is_set():
                print("Discarded superseded transcription before inference.", flush=True)
                return False
            result = self._transcribe_with_strategy(audio_data, language, allowed_languages)
        finally:
            self.model_lock.release()

        if cancel_event is not None and cancel_event.is_set():
            print("Discarded superseded transcription after inference.", flush=True)
            return False

        print(f"Transcribed as: {result['language']}", flush=True)
        text = self._text_from_accepted_segments(audio_data, result).strip()
        if self._should_discard_result(audio_data, result, text):
            print("Discarded likely silence/hallucination.", flush=True)
            return True

        text = self._postprocess_text(text, result["language"])
        if result["language"] == "sk":
            text = self._strip_diacritics(text)
        if not text.strip():
            print("Discarded empty text after post-processing.", flush=True)
            return True
        return self._commit_output(text, cancel_event)

    def _commit_output(self, text, cancel_event=None):
        with self.output_lock:
            if cancel_event is not None and cancel_event.is_set():
                print("Discarded superseded transcription before output.", flush=True)
                return False
            print(f"Output text: {text[:200]}", flush=True)
            self._copy_to_clipboard(text)
            self._type_text(text)
            return True

    def _trim_silence(self, audio_data, sample_rate=16000):
        if len(audio_data) == 0:
            return audio_data

        frame_size = max(1, int(sample_rate * self.SILENCE_TRIM_FRAME_SECONDS))
        frame_count = len(audio_data) // frame_size
        if frame_count == 0:
            return audio_data

        trimmed_length = frame_count * frame_size
        frames = audio_data[:trimmed_length].reshape(frame_count, frame_size)
        rms_by_frame = np.sqrt(np.mean(np.square(frames), axis=1))
        voiced_frames = np.flatnonzero(rms_by_frame >= self.SILENCE_TRIM_RMS)
        if len(voiced_frames) == 0:
            return audio_data

        padding_frames = int(self.SILENCE_TRIM_PADDING_SECONDS / self.SILENCE_TRIM_FRAME_SECONDS)
        start_frame = max(0, int(voiced_frames[0]) - padding_frames)
        end_frame = min(frame_count, int(voiced_frames[-1]) + padding_frames + 1)
        start_sample = start_frame * frame_size
        end_sample = min(len(audio_data), end_frame * frame_size)

        trimmed = audio_data[start_sample:end_sample]
        removed_seconds = (len(audio_data) - len(trimmed)) / sample_rate
        if removed_seconds >= 0.5:
            print(f"Trimmed {removed_seconds:.1f}s of leading/trailing silence.", flush=True)
        return trimmed

    def _text_from_accepted_segments(self, audio_data, result, sample_rate=16000):
        segments = result.get("segments") or []
        if not segments:
            return result.get("text", "")

        accepted_text = []
        rejected_count = 0
        for segment in segments:
            segment_text = (segment.get("text") or "").strip()
            if not segment_text:
                continue

            rejection_reason = self._segment_rejection_reason(audio_data, segment, segment_text, result.get("language"), sample_rate)
            if rejection_reason:
                rejected_count += 1
                print(f"Discarded segment as {rejection_reason}: {segment_text[:120]!r}", flush=True)
                continue

            accepted_text.append(segment_text)

        if rejected_count:
            print(f"Accepted {len(accepted_text)} segment(s), discarded {rejected_count}.", flush=True)

        if not accepted_text:
            return ""

        return " ".join(accepted_text)

    def _segment_rejection_reason(self, audio_data, segment, text, language, sample_rate):
        normalized_text = self._normalize_for_match(text)
        if not normalized_text or normalized_text in self.HALLUCINATIONS:
            return "empty or known hallucination"

        if language in {"en", "sk"} and self._contains_unexpected_script(text):
            return "unexpected script characters"

        no_speech_prob = float(segment.get("no_speech_prob", 0.0) or 0.0)
        avg_logprob = float(segment.get("avg_logprob", 0.0) or 0.0)
        compression_ratio = float(segment.get("compression_ratio", 0.0) or 0.0)
        segment_rms = self._segment_rms(audio_data, segment, sample_rate)

        if no_speech_prob >= self.BAD_SEGMENT_NO_SPEECH_THRESHOLD:
            return f"high no_speech_prob={no_speech_prob:.3f}"
        if avg_logprob <= self.BAD_SEGMENT_AVG_LOGPROB_THRESHOLD:
            return f"low avg_logprob={avg_logprob:.3f}"
        if compression_ratio >= self.BAD_SEGMENT_COMPRESSION_RATIO_THRESHOLD:
            return f"high compression_ratio={compression_ratio:.3f}"
        if segment_rms < self.MIN_RMS_ENERGY and (no_speech_prob >= 0.45 or avg_logprob <= -0.80):
            return f"quiet low-confidence audio rms={segment_rms:.4f}"

        return None

    def _segment_rms(self, audio_data, segment, sample_rate):
        start = max(0, int(float(segment.get("start", 0.0) or 0.0) * sample_rate))
        end = min(len(audio_data), int(float(segment.get("end", 0.0) or 0.0) * sample_rate))
        if end <= start:
            return 0.0
        segment_audio = audio_data[start:end]
        return float(np.sqrt(np.mean(np.square(segment_audio)))) if len(segment_audio) else 0.0

    def _contains_unexpected_script(self, text):
        return bool(re.search(r"[\u0400-\u052f\u2e80-\u9fff\uac00-\ud7af]", text))

    def _type_text(self, text):
        for element in text.lstrip(" "):
            try:
                self.pykeyboard.type(element)
                time.sleep(0.0025)
            except Exception as exc:
                print(f"Stopped typing because keyboard injection failed: {exc}", flush=True)
                return True
        return True

    def _should_discard_result(self, audio_data, result, text):
        peak_energy = float(np.max(np.abs(audio_data))) if len(audio_data) else 0.0
        rms_energy = float(np.sqrt(np.mean(np.square(audio_data)))) if len(audio_data) else 0.0
        if peak_energy < self.MIN_PEAK_ENERGY and rms_energy < self.MIN_RMS_ENERGY:
            print(f"Audio too quiet (peak={peak_energy:.4f}, rms={rms_energy:.4f})", flush=True)
            return True

        normalized_text = self._normalize_for_match(text)
        if normalized_text in self.HALLUCINATIONS:
            print(f"Matched hallucination phrase: {normalized_text!r}", flush=True)
            return True

        segments = result.get("segments") or []
        if segments:
            no_speech_values = [
                float(segment.get("no_speech_prob", 0.0) or 0.0)
                for segment in segments
            ]
            avg_no_speech = sum(no_speech_values) / len(no_speech_values)
            if avg_no_speech >= self.HIGH_NO_SPEECH_THRESHOLD and len(normalized_text) <= 24:
                print(f"High no_speech probability ({avg_no_speech:.3f}) on short output.", flush=True)
                return True

        return not normalized_text

    def _postprocess_text(self, text, language):
        if language == "en":
            text = re.sub(r"^\s*i(?:'|’)ll do\b\s*", "do ", text, flags=re.IGNORECASE)
            text = re.sub(r"^\s*i will do\b\s*", "do ", text, flags=re.IGNORECASE)
        return text.strip()

    def _normalize_for_match(self, text):
        text = unicodedata.normalize("NFKD", text)
        text = "".join(char for char in text if not unicodedata.combining(char))
        text = text.lower().strip()
        text = re.sub(r"[^\w\s]", "", text)
        text = re.sub(r"\s+", " ", text)
        return text

    def _strip_diacritics(self, text):
        normalized = unicodedata.normalize("NFKD", text)
        return "".join(char for char in normalized if not unicodedata.combining(char))

    def _copy_to_clipboard(self, text):
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        except Exception as exc:
            print(f"Could not copy transcription to clipboard: {exc}", flush=True)

    def _prompt_for_language(self, language):
        vocabulary = ", ".join(self.dictionary_entries)
        if len(vocabulary) > MAX_DICTIONARY_PROMPT_CHARS:
            vocabulary = vocabulary[:MAX_DICTIONARY_PROMPT_CHARS].rsplit(",", 1)[0]
            print(
                f"Trimmed dictionary prompt to {MAX_DICTIONARY_PROMPT_CHARS} characters.",
                flush=True,
            )
        if language == "sk":
            prompt = "Toto je slovensky diktat. Prepisuj iba po slovensky."
            if vocabulary:
                prompt += f" Mozne vyrazy: {vocabulary}."
            return prompt

        if language == "en":
            prompt = "This is English dictation. Transcribe only in English."
            if vocabulary:
                prompt += f" Possible vocabulary: {vocabulary}."
            return prompt

        if vocabulary:
            return "Possible vocabulary in this dictation: " + vocabulary + "."

        return None

    def _transcribe(self, audio_data, language=None):
        return self.model.transcribe(
            audio_data,
            task="transcribe",
            language=language,
            initial_prompt=self._prompt_for_language(language),
            temperature=0.0,
            condition_on_previous_text=False,
        )

    def _transcribe_with_strategy(self, audio_data, language=None, allowed_languages=None):
        if language is not None:
            print(f"Forcing transcription language: {language}", flush=True)
            return self._transcribe(audio_data, language)

        if not allowed_languages:
            return self._transcribe(audio_data)

        if len(allowed_languages) == 1:
            print(f"Forcing only allowed transcription language: {allowed_languages[0]}", flush=True)
            return self._transcribe(audio_data, allowed_languages[0])

        probabilities = self._detect_allowed_language(audio_data, allowed_languages)
        print(f"Language probabilities: {probabilities}", flush=True)
        primary_language = allowed_languages[0]
        primary_probability = probabilities.get(primary_language, 0.0)
        detected_language = max(probabilities, key=probabilities.get)
        detected_probability = probabilities.get(detected_language, 0.0)

        if primary_probability >= self.DETECT_CONFIDENCE_THRESHOLD:
            print(
                f"Primary language '{primary_language}' passed the {self.DETECT_CONFIDENCE_THRESHOLD:.0%} threshold.",
                flush=True,
            )
            return self._transcribe(audio_data, primary_language)

        if detected_language == primary_language:
            print(
                f"Primary language '{primary_language}' is still the most likely allowed language "
                f"({primary_probability:.3f}); using primary.",
                flush=True,
            )
            return self._transcribe(audio_data, primary_language)

        print(
            f"Primary language '{primary_language}' below {self.DETECT_CONFIDENCE_THRESHOLD:.0%} and "
            f"'{detected_language}' is stronger ({detected_probability:.3f} > {primary_probability:.3f}); "
            f"forcing '{detected_language}'.",
            flush=True,
        )
        return self._transcribe(audio_data, detected_language)

    def _detect_allowed_language(self, audio_data, allowed_languages):
        n_mels = getattr(self.model.dims, "n_mels", 80)
        mel_segment = log_mel_spectrogram(
            pad_or_trim(audio_data),
            n_mels=n_mels,
        ).to(self.model.device)
        _, probabilities = self.model.detect_language(mel_segment)
        return {
            language: float(probabilities.get(language, 0.0)) for language in allowed_languages
        }

class Recorder:
    def __init__(self, transcriber):
        self.recording = False
        self.transcriber = transcriber
        self.lock = threading.Lock()
        self.capture_lock = threading.Lock()
        self.on_finished = None
        self.session_id = 0
        self.stop_event = None
        self.cancel_event = None

    def start(self, language=None, allowed_languages=None):
        with self.lock:
            if self.recording:
                print("Recorder is already recording.", flush=True)
                return False

            if self.cancel_event is not None:
                cancel = getattr(self.transcriber, "cancel", None)
                if cancel is None:
                    self.cancel_event.set()
                else:
                    cancel(self.cancel_event)

            self.session_id += 1
            session_id = self.session_id
            stop_event = threading.Event()
            cancel_event = threading.Event()
            self.stop_event = stop_event
            self.cancel_event = cancel_event
            self.recording = True
            threading.Thread(
                target=self._record_impl,
                args=(session_id, stop_event, cancel_event, language, allowed_languages),
                daemon=True,
            ).start()
        return session_id

    def stop(self):
        with self.lock:
            if self.stop_event is not None:
                self.stop_event.set()
            self.recording = False

    def _record_impl(self, session_id, stop_event, cancel_event, language, allowed_languages):
        frames_per_buffer = 1024
        p = None
        stream = None
        frames = []
        status = "finished"

        with self.capture_lock:
            try:
                p = pyaudio.PyAudio()
                stream = p.open(format=pyaudio.paInt16,
                                channels=1,
                                rate=16000,
                                frames_per_buffer=frames_per_buffer,
                                input=True)

                while not stop_event.is_set():
                    data = stream.read(frames_per_buffer, exception_on_overflow=False)
                    frames.append(data)
            except Exception as exc:
                print(f"Recording failed: {exc}", flush=True)
                if p is not None:
                    print_audio_diagnostics(p)
                status = "failed"
            finally:
                with self.lock:
                    if session_id == self.session_id:
                        self.recording = False
                if stream is not None:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception as exc:
                        print(f"Could not close audio stream: {exc}", flush=True)
                if p is not None:
                    try:
                        p.terminate()
                    except Exception as exc:
                        print(f"Could not terminate audio interface: {exc}", flush=True)

        if status == "failed":
            self._notify_finished(session_id, status)
            return

        if not frames:
            print("No audio frames captured.", flush=True)
            status = "empty"
            self._notify_finished(session_id, status)
            return

        audio_data = np.frombuffer(b''.join(frames), dtype=np.int16)
        audio_data_fp32 = audio_data.astype(np.float32) / 32768.0
        try:
            completed = self.transcriber.transcribe(
                audio_data_fp32,
                language,
                allowed_languages,
                cancel_event=cancel_event,
            )
            if completed is False:
                status = "cancelled"
        except Exception as exc:
            print(f"Transcription failed: {exc}", flush=True)
            status = "failed"
        finally:
            print("Done.", flush=True)
            self._notify_finished(session_id, status)

    def _notify_finished(self, session_id, status):
        with self.lock:
            if session_id != self.session_id:
                print(f"Ignored completion from superseded session {session_id}.", flush=True)
                return
            callback = self.on_finished

        if callback is not None:
            try:
                callback(session_id, status)
            except Exception as exc:
                print(f"Recording completion callback failed: {exc}", flush=True)


def print_audio_diagnostics(audio_interface):
    try:
        default_input = audio_interface.get_default_input_device_info()
        print(f"Default input device: {format_audio_device(default_input)}", flush=True)
    except Exception as exc:
        print(f"Could not read default input device: {exc}", flush=True)

    try:
        device_count = audio_interface.get_device_count()
    except Exception as exc:
        print(f"Could not enumerate audio devices: {exc}", flush=True)
        return

    input_devices = []
    for index in range(device_count):
        try:
            device = audio_interface.get_device_info_by_index(index)
        except Exception as exc:
            print(f"Could not read audio device {index}: {exc}", flush=True)
            continue

        if int(device.get("maxInputChannels", 0) or 0) > 0:
            input_devices.append(format_audio_device(device))

    if input_devices:
        print("Input audio devices: " + "; ".join(input_devices), flush=True)
    else:
        print("No input audio devices were reported by PyAudio.", flush=True)


def format_audio_device(device):
    return (
        f"#{device.get('index')} {device.get('name')} "
        f"inputs={device.get('maxInputChannels')} "
        f"default_rate={device.get('defaultSampleRate')}"
    )


class GlobalKeyListener:
    KEY_ALIASES = {
        "cmd": "<cmd>",
        "cmd_l": "<cmd_l>",
        "cmd_r": "<cmd_r>",
        "command": "<cmd>",
        "ctrl": "<ctrl>",
        "ctrl_l": "<ctrl_l>",
        "ctrl_r": "<ctrl_r>",
        "control": "<ctrl>",
        "alt": "<alt>",
        "alt_l": "<alt_l>",
        "alt_r": "<alt_r>",
        "option": "<alt>",
        "hyper": "<cmd>+<ctrl>+<alt>",
        "shift": "<shift>",
        "shift_l": "<shift_l>",
        "shift_r": "<shift_r>",
        "space": "<space>",
        "backspace": "<backspace>",
        "delete": "<backspace>",
        "enter": "<enter>",
        "return": "<enter>",
        "tab": "<tab>",
    }
    PREFIX_DELAY_SECONDS = 0.18

    def __init__(self, hotkeys):
        self.hotkeys = []
        seen_hotkeys = {}
        for label, key_combination, callback in hotkeys:
            normalized_combination = self.normalize_key_combination(key_combination)
            parsed_keys = frozenset(keyboard.HotKey.parse(normalized_combination))
            if parsed_keys in seen_hotkeys:
                raise ValueError(
                    f"Duplicate hotkey for {label} and {seen_hotkeys[parsed_keys]}: "
                    f"{normalized_combination}"
                )
            seen_hotkeys[parsed_keys] = label
            self.hotkeys.append(
                {
                    "label": label,
                    "combination": normalized_combination,
                    "keys": set(parsed_keys),
                    "callback": callback,
                    "cleanup_needed": self.requires_space_cleanup(normalized_combination),
                    "active": False,
                    "pending_timer": None,
                }
            )
        for hotkey in self.hotkeys:
            hotkey["prefix_of_longer"] = any(
                hotkey["keys"] < other["keys"] for other in self.hotkeys
            )
        self.pressed_keys = set()
        self.listener = None
        self.controller = keyboard.Controller()
        self.lock = threading.RLock()

    def normalize_key_combination(self, key_combination):
        normalized_parts = []
        for part in key_combination.split('+'):
            token = part.strip().lower()
            if not token:
                raise ValueError(f"Invalid empty key in shortcut: {key_combination!r}")
            normalized_parts.extend(self.KEY_ALIASES.get(token, token).split("+"))
        return '+'.join(normalized_parts)

    def requires_space_cleanup(self, normalized_combination):
        parts = [part.strip() for part in normalized_combination.split('+') if part.strip()]
        return len(parts) == 2 and set(parts) == {"<alt>", "<space>"}

    def start(self):
        for hotkey in self.hotkeys:
            print(
                f"Using global hotkey ({hotkey['label']}): {hotkey['combination']}",
                flush=True,
            )
        self.listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
        )
        self.listener.start()

    def _on_press(self, key):
        try:
            with self.lock:
                canonical_key = self.listener.canonical(key)
                self.pressed_keys.add(canonical_key)
                matches = [
                    hotkey for hotkey in self.hotkeys
                    if hotkey["keys"].issubset(self.pressed_keys)
                ]
                if not matches:
                    return

                hotkey = max(matches, key=lambda item: len(item["keys"]))
                self._cancel_shorter_pending_hotkeys(hotkey)
                if hotkey["active"]:
                    return

                if hotkey["prefix_of_longer"]:
                    self._schedule_pending_activation(hotkey)
                    return

                self._activate_hotkey(hotkey)
        except Exception as exc:
            print(f"Hotkey press handling failed: {exc}", flush=True)

    def _schedule_pending_activation(self, hotkey):
        if hotkey["pending_timer"] is not None:
            return

        timer = threading.Timer(
            self.PREFIX_DELAY_SECONDS,
            self._activate_pending_hotkey,
            args=(hotkey,),
        )
        hotkey["pending_timer"] = timer
        timer.daemon = True
        timer.start()

    def _activate_pending_hotkey(self, hotkey):
        try:
            with self.lock:
                if hotkey["keys"].issubset(self.pressed_keys):
                    self._activate_hotkey(hotkey)
        finally:
            with self.lock:
                hotkey["pending_timer"] = None

    def _activate_hotkey(self, hotkey):
        if hotkey["active"]:
            return

        try:
            hotkey["active"] = True
            hotkey["callback"]()
            if hotkey["cleanup_needed"]:
                threading.Thread(target=self._remove_trigger_character, daemon=True).start()
        except Exception as exc:
            print(f"Hotkey activation failed: {exc}", flush=True)

    def _cancel_pending_hotkey(self, hotkey):
        timer = hotkey.get("pending_timer")
        if timer is not None:
            timer.cancel()
            hotkey["pending_timer"] = None

    def _cancel_shorter_pending_hotkeys(self, active_hotkey):
        for hotkey in self.hotkeys:
            if hotkey is not active_hotkey and hotkey["keys"] < active_hotkey["keys"]:
                self._cancel_pending_hotkey(hotkey)

    def _on_release(self, key):
        try:
            with self.lock:
                canonical_key = self.listener.canonical(key)
                for hotkey in self.hotkeys:
                    if canonical_key in hotkey["keys"] and hotkey.get("pending_timer") is not None:
                        self._cancel_pending_hotkey(hotkey)
                        self._activate_hotkey(hotkey)
                self.pressed_keys.discard(canonical_key)
                for hotkey in self.hotkeys:
                    if canonical_key in hotkey["keys"]:
                        hotkey["active"] = False
        except Exception as exc:
            print(f"Hotkey release handling failed: {exc}", flush=True)

    def _remove_trigger_character(self):
        time.sleep(0.02)
        try:
            self.controller.press(keyboard.Key.backspace)
            self.controller.release(keyboard.Key.backspace)
        except Exception as exc:
            print(f"Could not remove trigger character: {exc}", flush=True)

class DoubleCommandKeyListener:
    def __init__(self, app):
        self.app = app
        self.key = keyboard.Key.cmd_r
        self.last_press_time = 0

    def on_key_press(self, key):
        is_listening = self.app.started
        if key == self.key:
            current_time = time.time()
            if not is_listening and current_time - self.last_press_time < 0.5:  # Double click to start listening
                self.app.toggle()
            elif is_listening:  # Single click to stop listening
                self.app.toggle()
            self.last_press_time = current_time

    def on_key_release(self, key):
        pass

class StatusBarApp(rumps.App):
    TITLE = "Dict: idle"
    FALLBACK_TITLES = {
        "idle": "Dict: idle",
        "recording": "Dict: rec",
        "transcribing": "Dict: tx",
    }
    ICON_COLORS = {
        "idle": (0.55, 0.55, 0.55, 1.0),
        "recording": (1.0, 0.55, 0.05, 1.0),
        "transcribing": (0.20, 0.78, 0.35, 1.0),
    }

    def __init__(
        self,
        recorder,
        languages=None,
        max_time=None,
        dictionary_path=None,
        media_control_enabled=True,
    ):
        self.status_icons = {
            status: create_status_icon(status, color)
            for status, color in self.ICON_COLORS.items()
        }
        idle_icon = self.status_icons.get("idle")
        super().__init__(
            "whisper",
            title=None if idle_icon else self.FALLBACK_TITLES["idle"],
            icon=idle_icon,
            template=False,
        )
        print(
            "Status item initialized as icon" if idle_icon else "Status item initialized as text label: Dict: idle",
            flush=True,
        )
        self.languages = languages
        self.current_language = languages[0] if languages is not None and len(languages) == 1 else None

        menu = [
            'Start Recording',
            'Stop Recording',
            'Open Dictionary',
            None,
        ]

        if languages is not None and len(languages) == 1:
            for lang in languages:
                callback = self.change_language if lang != self.current_language else None
                menu.append(rumps.MenuItem(lang, callback=callback))
            menu.append(None)
            
        self.menu = menu
        self.menu['Stop Recording'].set_callback(None)

        self.started = False
        self.processing = False
        self.recorder = recorder
        self.recorder.on_finished = self.recording_finished
        self.dictionary_path = dictionary_path
        self.max_time = max_time
        self.stop_at = None
        self.actions = queue.Queue()
        self.action_timer = rumps.Timer(self._drain_actions, 0.1)
        self.clock_timer = rumps.Timer(self.update_title, 1)
        self.session_id = None
        self.media_cancel_event = None
        self.media_control_enabled = media_control_enabled
        self.action_timer.start()

    def set_status(self, status):
        icon_path = self.status_icons.get(status)
        if icon_path and not os.path.exists(icon_path):
            icon_path = create_status_icon(status, self.ICON_COLORS[status])
            self.status_icons[status] = icon_path
        if icon_path:
            self.title = ""
            self.icon = icon_path
        else:
            self.icon = None
            self.title = self.FALLBACK_TITLES[status]

    def change_language(self, sender):
        self.current_language = sender.title
        for lang in self.languages:
            self.menu[lang].set_callback(self.change_language if lang != self.current_language else None)

    @rumps.clicked('Start Recording')
    def start_app(self, _, language_override=None):
        if self.processing:
            print("Starting a replacement recording; previous output will be discarded.", flush=True)

        if language_override is None:
            language = self.current_language
            allowed_languages = self.languages
            mode = "auto" if allowed_languages and len(allowed_languages) > 1 else language
        else:
            language = language_override
            allowed_languages = None
            mode = language_override

        session_id = self.recorder.start(language, allowed_languages)
        if not session_id:
            return

        self.session_id = session_id
        print(f"Listening ({mode})...", flush=True)
        if self.media_control_enabled:
            self.media_cancel_event = threading.Event()
            threading.Thread(
                target=manage_media_playback,
                args=(self.media_cancel_event,),
                daemon=True,
            ).start()
        play_sound(START_SOUND)
        self.started = True
        self.processing = False
        self.menu['Start Recording'].set_callback(None)
        self.menu['Stop Recording'].set_callback(self.stop_app)

        self.start_time = time.time()
        self.stop_at = self.start_time + self.max_time if self.max_time is not None else None
        self.update_title(None)
        self.clock_timer.start()

    @rumps.clicked('Stop Recording')
    def stop_app(self, _):
        if not self.started:
            return
        
        self.stop_at = None
        self.clock_timer.stop()

        print('Recording stopped; transcribing...', flush=True)
        play_sound(STOP_SOUND)
        self._stop_media_control()
        self.set_status("transcribing")
        self.started = False
        self.processing = True
        self.menu['Stop Recording'].set_callback(None)
        self.menu['Start Recording'].set_callback(self.start_app)
        self.recorder.stop()

    def _stop_media_control(self):
        if self.media_cancel_event is not None:
            self.media_cancel_event.set()
            self.media_cancel_event = None

    def _drain_actions(self, _):
        while True:
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                return

            try:
                self._handle_action(action)
            except Exception as exc:
                print(f"Action handling failed for {action!r}: {exc}", flush=True)

    def _handle_action(self, action):
        if isinstance(action, tuple) and action[0] == "toggle":
            self._toggle_now(action[1])
        elif isinstance(action, tuple) and action[0] == "recording_finished":
            self._recording_finished_now(action[1], action[2])
        elif isinstance(action, tuple) and action[0] == "open_dictionary":
            open_dictionary_file(self.dictionary_path)
        elif isinstance(action, tuple) and action[0] == "restart":
            restart_app_process()
        else:
            print(f"Ignoring unknown action: {action!r}", flush=True)

    def update_title(self, _):
        if self.started:
            if self.stop_at is not None and time.time() >= self.stop_at:
                self.stop_app(None)
                return

            self.set_status("recording")

    def toggle(self, language_override=None):
        self.actions.put(("toggle", language_override))

    def recording_finished(self, session_id, status):
        self.actions.put(("recording_finished", session_id, status))

    def open_dictionary(self):
        self.actions.put(("open_dictionary", None))

    def restart(self):
        self.actions.put(("restart", None))

    @rumps.clicked('Open Dictionary')
    def open_dictionary_menu(self, _):
        self.open_dictionary()

    def _recording_finished_now(self, session_id, status):
        if session_id != self.session_id:
            print(f"Ignored queued completion from superseded session {session_id}.", flush=True)
            return

        self.session_id = None
        self.started = False
        self.processing = False
        self.stop_at = None
        self.clock_timer.stop()
        self._stop_media_control()
        self.set_status("idle")
        self.menu['Stop Recording'].set_callback(None)
        self.menu['Start Recording'].set_callback(self.start_app)
        if status != "finished":
            print(f"Recording ended with status: {status}", flush=True)

    def _toggle_now(self, language_override=None):
        if self.started:
            self.stop_app(None)
        else:
            self.start_app(None, language_override)


def parse_args():
    models = available_models()
    parser = argparse.ArgumentParser(
        description='Dictation app using the OpenAI whisper ASR model. By default hyper+space '
        'forces English dictation and hyper+s forces Slovak dictation.')
    parser.add_argument('-m', '--model_name', type=str,
                        choices=models,
                        default='turbo',
                        help='Specify the whisper ASR model to use. '
                        'To see the  most up to date list of models along with model size, memory footprint, and estimated '
                        'transcription speed check out this [link](https://github.com/openai/whisper#available-models-and-languages). '
                        'Note that the models ending in .en are trained only on English speech and will perform better on English '
                        'language. Larger models improve accuracy but increase startup time, download size, and memory use. '
                        'Default: turbo.')
    parser.add_argument('-k', '--key_combination', type=str, default=DEFAULT_KEY_COMBINATION,
                        help='Optional key combination for auto-language mode. Disabled by default.')
    parser.add_argument('--english_key_combination', type=str, default=DEFAULT_ENGLISH_KEY_COMBINATION,
                        help='Key combination that forces English transcription. Default: hyper+space on macOS.')
    parser.add_argument('--slovak_key_combination', type=str, default=DEFAULT_SLOVAK_KEY_COMBINATION,
                        help='Key combination that forces Slovak transcription. Default: hyper+s on macOS.')
    parser.add_argument('--dictionary_key_combination', type=str, default=DEFAULT_DICTIONARY_KEY_COMBINATION,
                        help='Key combination that opens the custom vocabulary file. Default: hyper+shift+d on macOS.')
    parser.add_argument('--restart_key_combination', type=str, default=DEFAULT_RESTART_KEY_COMBINATION,
                        help='Key combination that restarts Whisper Dictation Local. Default: hyper+shift+r on macOS.')
    parser.add_argument('--k_double_cmd', action='store_true',
                            help='If set, use double Right Command key press on macOS to toggle the app (double click to begin recording, single click to stop recording). '
                                 'Ignores the --key_combination argument.')
    parser.add_argument('-l', '--language', type=str, default="sk,en",
                        help='Specify the two-letter language code (e.g., "en" for English) to improve recognition accuracy. '
                        'This can be especially helpful for smaller model sizes.  To see the full list of supported languages, '
                        'check out the official list [here](https://github.com/openai/whisper/blob/main/whisper/tokenizer.py). '
                        'Default: sk,en.')
    parser.add_argument('-t', '--max_time', type=float, default=0,
                        help='Specify the maximum recording time in seconds. '
                        'Use 0 to disable the automatic recording timeout. Default: disabled.')
    parser.add_argument('--device', type=str, default='auto',
                        help='Device for Whisper inference: auto, cpu, cuda, or mps. '
                        'Default: auto, which prefers CUDA, then Apple MPS, then CPU.')
    parser.add_argument('--dictionary_path', type=str, default=DEFAULT_DICTIONARY_PATH,
                        help='Optional newline-delimited vocabulary file used as Whisper initial_prompt context. '
                        f'Default: {DEFAULT_DICTIONARY_PATH}')
    parser.add_argument('--disable_media_control', action='store_true',
                        default=os.environ.get("WHISPER_DICTATION_DISABLE_MEDIA_CONTROL") == "1",
                        help='Do not pause or resume Music/Spotify around recordings. '
                        'Can also be enabled with WHISPER_DICTATION_DISABLE_MEDIA_CONTROL=1.')

    args = parser.parse_args()
    warn_for_unreliable_hotkey(args.key_combination)
    warn_for_unreliable_hotkey(args.english_key_combination)
    warn_for_unreliable_hotkey(args.slovak_key_combination)
    warn_for_unreliable_hotkey(args.dictionary_key_combination)
    warn_for_unreliable_hotkey(args.restart_key_combination)

    args.language = parse_language_list(args.language)

    if args.max_time is not None and args.max_time <= 0:
        args.max_time = None

    if args.model_name.endswith('.en') and args.language is not None and any(lang != 'en' for lang in args.language):
        raise ValueError('If using a model ending in .en, you cannot specify a language other than English.')

    args.device = resolve_device(args.device)

    return args


def main():
    install_timestamped_stdio()
    print(
        f"Starting Whisper Dictation Local {APP_VERSION} pid={os.getpid()} argv={sys.argv[1:]}",
        flush=True,
    )

    args = parse_args()
    permissions_ok = ensure_macos_accessibility_permission()
    permissions_ok = ensure_macos_input_monitoring_permission() and permissions_ok
    permissions_ok = ensure_macos_microphone_permission() and permissions_ok
    if not permissions_ok:
        print("Required permissions are missing; exiting before loading Whisper.", flush=True)
        return 2

    print(f"Loading model on {args.device}...", flush=True)
    model_name = args.model_name
    model = load_model(model_name, device=args.device)
    print(f"{model_name} model loaded on {model.device}", flush=True)

    dictionary_path = args.dictionary_path
    try:
        dictionary_path = ensure_dictionary_file(args.dictionary_path)
        dictionary_entries = load_dictionary_entries(dictionary_path)
    except Exception as exc:
        print(
            f"Could not initialize dictionary file {args.dictionary_path}: {exc}. "
            "Continuing without custom vocabulary.",
            flush=True,
        )
        dictionary_entries = []

    transcriber = SpeechTranscriber(model, dictionary_entries)
    recorder = Recorder(transcriber)
    
    app = StatusBarApp(
        recorder,
        args.language,
        args.max_time,
        dictionary_path,
        media_control_enabled=not args.disable_media_control,
    )
    if args.k_double_cmd:
        key_listener = DoubleCommandKeyListener(app)
        listener = keyboard.Listener(on_press=key_listener.on_key_press, on_release=key_listener.on_key_release)
        listener.start()
    else:
        hotkeys = []
        if args.key_combination:
            hotkeys.append(("auto", args.key_combination, app.toggle))
        if args.english_key_combination:
            hotkeys.append(
                ("English", args.english_key_combination, lambda: app.toggle("en"))
            )
        if args.slovak_key_combination:
            hotkeys.append(
                ("Slovak", args.slovak_key_combination, lambda: app.toggle("sk"))
            )
        if args.dictionary_key_combination:
            hotkeys.append(
                ("Dictionary", args.dictionary_key_combination, app.open_dictionary)
            )
        if args.restart_key_combination:
            hotkeys.append(
                ("Restart", args.restart_key_combination, app.restart)
            )
        if not hotkeys:
            raise ValueError("At least one hotkey must be configured.")

        key_listener = GlobalKeyListener(hotkeys)
        key_listener.start()

    print("Running... ", flush=True)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
