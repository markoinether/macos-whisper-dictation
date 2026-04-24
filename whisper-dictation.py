import argparse
import sys
import re
import time
import threading
import queue
import unicodedata
import subprocess
import pyaudio
import numpy as np
import rumps
import ctranslate2
from pynput import keyboard
from faster_whisper import WhisperModel, available_models
from faster_whisper.tokenizer import _LANGUAGE_CODES
import platform

MACOS_ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
MACOS_ACCESSIBILITY_MESSAGE = (
    "Whisper Dictation needs Accessibility permission before global shortcuts "
    "and automatic typing can work. Enable it for the Python app or Terminal, "
    "then launch this command again."
)
DEFAULT_KEY_COMBINATION = "hyper+space" if platform.system() == "Darwin" else "ctrl+alt"
LANGUAGE_NAME_ALIASES = {
    "english": "en",
    "slovak": "sk",
    "slovakian": "sk",
}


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


def warn_for_unreliable_hotkey(key_combination):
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

        language = LANGUAGE_NAME_ALIASES.get(language, language)
        if language not in _LANGUAGE_CODES:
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
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
        return "cpu"

    if normalized_device == "cuda" and ctranslate2.get_cuda_device_count() == 0:
        raise ValueError("CUDA was requested, but CTranslate2 CUDA is not available in this environment.")

    if normalized_device not in {"cpu", "cuda"}:
        raise ValueError("Unsupported faster-whisper device. Use auto, cpu, or cuda.")

    return normalized_device


def resolve_compute_type(compute_type, device):
    normalized_compute_type = compute_type.lower()
    if normalized_compute_type == "auto":
        return "float16" if device == "cuda" else "int8"

    supported = ctranslate2.get_supported_compute_types(device)
    if normalized_compute_type not in supported:
        raise ValueError(
            f"Compute type {compute_type!r} is not supported on {device}. "
            f"Supported values: {', '.join(sorted(supported))}."
        )

    return normalized_compute_type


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
    HIGH_NO_SPEECH_THRESHOLD = 0.70

    def __init__(self, model):
        self.model = model
        self.pykeyboard = keyboard.Controller()

    def transcribe(self, audio_data, language=None, allowed_languages=None):
        result = self._transcribe_with_strategy(audio_data, language, allowed_languages)
        print(f"Transcribed as: {result['language']}", flush=True)
        text = result["text"].strip()
        if self._should_discard_result(audio_data, result, text):
            print("Discarded likely silence/hallucination.", flush=True)
            return

        text = self._postprocess_text(text, result["language"])
        if result["language"] == "sk":
            text = self._strip_diacritics(text)
        if not text.strip():
            print("Discarded empty text after post-processing.", flush=True)
            return
        self._copy_to_clipboard(text)
        self._type_text(text)

    def _type_text(self, text):
        is_first = True
        for element in text:
            if is_first and element == " ":
                is_first = False
                continue

            try:
                self.pykeyboard.type(element)
                time.sleep(0.0025)
            except Exception as exc:
                print(f"Stopped typing because keyboard injection failed: {exc}", flush=True)
                break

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
            avg_no_speech = sum(segment.get("no_speech_prob", 0.0) for segment in segments) / len(segments)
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

    def _transcribe_with_strategy(self, audio_data, language=None, allowed_languages=None):
        if language is not None:
            return self._transcribe(audio_data, language=language)

        if not allowed_languages:
            return self._transcribe(audio_data)

        if len(allowed_languages) == 1:
            return self._transcribe(audio_data, language=allowed_languages[0])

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
            return self._transcribe(audio_data, language=primary_language)

        if detected_language == primary_language:
            print(
                f"Primary language '{primary_language}' is still the most likely allowed language "
                f"({primary_probability:.3f}); using primary.",
                flush=True,
            )
            return self._transcribe(audio_data, language=primary_language)

        print(
            f"Primary language '{primary_language}' below {self.DETECT_CONFIDENCE_THRESHOLD:.0%} and "
            f"'{detected_language}' is stronger ({detected_probability:.3f} > {primary_probability:.3f}); "
            f"forcing '{detected_language}'.",
            flush=True,
        )
        return self._transcribe(audio_data, language=detected_language)

    def _transcribe(self, audio_data, language=None):
        segments, info = self.model.transcribe(
            audio_data,
            language=language,
            beam_size=1,
            best_of=1,
            vad_filter=False,
        )
        segments = list(segments)
        return {
            "language": info.language,
            "language_probability": info.language_probability,
            "text": "".join(segment.text for segment in segments),
            "segments": [
                {
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text,
                    "avg_logprob": segment.avg_logprob,
                    "no_speech_prob": segment.no_speech_prob,
                }
                for segment in segments
            ],
        }

    def _detect_allowed_language(self, audio_data, allowed_languages):
        _, _, all_language_probs = self.model.detect_language(audio=audio_data)
        probabilities_by_language = dict(all_language_probs)
        return {
            language: float(probabilities_by_language.get(language, 0.0))
            for language in allowed_languages
        }

class Recorder:
    def __init__(self, transcriber):
        self.recording = False
        self.transcriber = transcriber
        self.thread = None
        self.lock = threading.Lock()
        self.on_finished = None

    def start(self, language=None, allowed_languages=None):
        with self.lock:
            if self.recording or (self.thread is not None and self.thread.is_alive()):
                print("Recorder is busy.", flush=True)
                return False
            self.recording = True
            self.thread = threading.Thread(
                target=self._record_impl,
                args=(language, allowed_languages),
                daemon=True,
            )
            self.thread.start()
        return True

    def stop(self):
        with self.lock:
            self.recording = False


    def _record_impl(self, language, allowed_languages):
        frames_per_buffer = 1024
        p = None
        stream = None
        frames = []
        status = "finished"

        try:
            p = pyaudio.PyAudio()
            stream = p.open(format=pyaudio.paInt16,
                            channels=1,
                            rate=16000,
                            frames_per_buffer=frames_per_buffer,
                            input=True)

            while self.recording:
                data = stream.read(frames_per_buffer, exception_on_overflow=False)
                frames.append(data)
        except Exception as exc:
            print(f"Recording failed: {exc}", flush=True)
            status = "failed"
        finally:
            with self.lock:
                self.recording = False
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception as exc:
                    print(f"Could not close audio stream: {exc}", flush=True)
            if p is not None:
                p.terminate()

        if status == "failed":
            self._notify_finished(status)
            return

        if not frames:
            print("No audio frames captured.", flush=True)
            status = "empty"
            self._notify_finished(status)
            return

        audio_data = np.frombuffer(b''.join(frames), dtype=np.int16)
        audio_data_fp32 = audio_data.astype(np.float32) / 32768.0
        try:
            self.transcriber.transcribe(audio_data_fp32, language, allowed_languages)
        except Exception as exc:
            print(f"Transcription failed: {exc}", flush=True)
            status = "failed"
        finally:
            print("Done.", flush=True)
            self._notify_finished(status)

    def _notify_finished(self, status):
        if self.on_finished is not None:
            self.on_finished(status)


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
        "enter": "<enter>",
        "return": "<enter>",
        "tab": "<tab>",
    }

    def __init__(self, app, key_combination):
        self.app = app
        self.normalized_combination = self.normalize_key_combination(key_combination)
        self.hotkey = keyboard.HotKey(
            keyboard.HotKey.parse(self.normalized_combination),
            self.app.toggle,
        )
        self.listener = None
        self.controller = keyboard.Controller()
        self.cleanup_needed = self.requires_space_cleanup(self.normalized_combination)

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
        print(f"Using global hotkey: {self.normalized_combination}", flush=True)
        original_activate = self.hotkey._on_activate

        def activate_with_cleanup():
            original_activate()
            if self.cleanup_needed:
                threading.Thread(target=self._remove_trigger_character, daemon=True).start()

        self.hotkey._on_activate = activate_with_cleanup
        self.listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release,
        )
        self.listener.start()

    def _on_press(self, key):
        try:
            self.hotkey.press(self.listener.canonical(key))
        except Exception as exc:
            print(f"Hotkey press handling failed: {exc}", flush=True)

    def _on_release(self, key):
        try:
            self.hotkey.release(self.listener.canonical(key))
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
        self.pressed = 0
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
    def __init__(self, recorder, languages=None, max_time=None):
        super().__init__("whisper", "Whisper")
        self.languages = languages
        self.current_language = languages[0] if languages is not None and len(languages) == 1 else None

        menu = [
            'Start Recording',
            'Stop Recording',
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
        self.max_time = max_time
        self.stop_at = None
        self.elapsed_time = 0
        self.actions = queue.Queue()
        self.action_timer = rumps.Timer(self._drain_actions, 0.1)
        self.clock_timer = rumps.Timer(self.update_title, 1)
        self.action_timer.start()

    def change_language(self, sender):
        self.current_language = sender.title
        for lang in self.languages:
            self.menu[lang].set_callback(self.change_language if lang != self.current_language else None)

    @rumps.clicked('Start Recording')
    def start_app(self, _):
        if self.processing:
            print("Still transcribing previous recording.", flush=True)
            return

        if not self.recorder.start(self.current_language, self.languages):
            return

        print('Listening...', flush=True)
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
        self.title = "Whisper transcribing"
        self.started = False
        self.processing = True
        self.menu['Stop Recording'].set_callback(None)
        self.menu['Start Recording'].set_callback(None)
        self.recorder.stop()

    def _drain_actions(self, _):
        while True:
            try:
                action = self.actions.get_nowait()
            except queue.Empty:
                return

            if action == "toggle":
                self._toggle_now()
            elif isinstance(action, tuple) and action[0] == "recording_finished":
                self._recording_finished_now(action[1])

    def update_title(self, _):
        if self.started:
            if self.stop_at is not None and time.time() >= self.stop_at:
                self.stop_app(None)
                return

            self.elapsed_time = int(time.time() - self.start_time)
            minutes, seconds = divmod(self.elapsed_time, 60)
            self.title = f"Whisper {minutes:02d}:{seconds:02d}"

    def toggle(self):
        self.actions.put("toggle")

    def recording_finished(self, status):
        self.actions.put(("recording_finished", status))

    def _recording_finished_now(self, status):
        self.started = False
        self.processing = False
        self.stop_at = None
        self.clock_timer.stop()
        self.title = "Whisper"
        self.menu['Stop Recording'].set_callback(None)
        self.menu['Start Recording'].set_callback(self.start_app)
        if status != "finished":
            print(f"Recording ended with status: {status}", flush=True)

    def _toggle_now(self):
        if self.processing:
            print("Ignored shortcut while transcribing.", flush=True)
            return

        if self.started:
            self.stop_app(None)
        else:
            self.start_app(None)


def parse_args():
    models = available_models()
    parser = argparse.ArgumentParser(
        description='Dictation app using faster-whisper ASR. By default the keyboard shortcut hyper+space '
        'starts and stops dictation')
    parser.add_argument('-m', '--model_name', type=str,
                        choices=models,
                        default='base',
                        help='Specify the whisper ASR model to use. '
                        'Note that the models ending in .en are trained only on English speech and will perform better on English '
                        'language. Larger models improve accuracy but increase startup time, download size, and memory use. '
                        'Default: base.')
    parser.add_argument('-k', '--key_combination', type=str, default=DEFAULT_KEY_COMBINATION,
                        help='Specify the key combination to toggle the app. Examples: hyper+space, cmd_r+shift, ctrl+shift+space. '
                        'Default: hyper+space (macOS) or ctrl+alt (others).')
    parser.add_argument('--k_double_cmd', action='store_true',
                            help='If set, use double Right Command key press on macOS to toggle the app (double click to begin recording, single click to stop recording). '
                                 'Ignores the --key_combination argument.')
    parser.add_argument('-l', '--language', type=str, default=None,
                        help='Specify the two-letter language code (e.g., "en" for English) to improve recognition accuracy. '
                        'This can be especially helpful for smaller model sizes. You can pass a comma-separated allowlist.')
    parser.add_argument('-t', '--max_time', type=float, default=0,
                        help='Specify the maximum recording time in seconds. '
                        'Use 0 to disable the automatic recording timeout. Default: disabled.')
    parser.add_argument('--device', type=str, default='auto',
                        help='Device for faster-whisper inference: auto, cpu, or cuda. '
                        'Default: auto, which prefers CUDA and otherwise uses CPU.')
    parser.add_argument('--compute_type', type=str, default='auto',
                        help='CTranslate2 compute type. Default: auto, which uses float16 on CUDA and int8 on CPU.')

    args = parser.parse_args()
    warn_for_unreliable_hotkey(args.key_combination)

    args.language = parse_language_list(args.language)

    if args.max_time is not None and args.max_time <= 0:
        args.max_time = None

    if args.model_name.endswith('.en') and args.language is not None and any(lang != 'en' for lang in args.language):
        raise ValueError('If using a model ending in .en, you cannot specify a language other than English.')

    args.device = resolve_device(args.device)
    args.compute_type = resolve_compute_type(args.compute_type, args.device)

    return args


def main():
    args = parse_args()
    if not ensure_macos_accessibility_permission():
        return 2

    print(f"Loading faster-whisper model on {args.device} ({args.compute_type})...", flush=True)
    model_name = args.model_name
    model = WhisperModel(model_name, device=args.device, compute_type=args.compute_type)
    print(f"{model_name} faster-whisper model loaded", flush=True)
    
    transcriber = SpeechTranscriber(model)
    recorder = Recorder(transcriber)
    
    app = StatusBarApp(recorder, args.language, args.max_time)
    if args.k_double_cmd:
        key_listener = DoubleCommandKeyListener(app)
        listener = keyboard.Listener(on_press=key_listener.on_key_press, on_release=key_listener.on_key_release)
        listener.start()
    else:
        key_listener = GlobalKeyListener(app, args.key_combination)
        key_listener.start()

    print("Running... ", flush=True)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
