import sys

from setuptools import setup

from version import APP_VERSION

sys.setrecursionlimit(10000)

APP_NAME = 'Whisper Dictation Local'
APP = ['whisper-dictation.py']

OPTIONS = {
    'argv_emulation': False,
    'plist': {
        'CFBundleName': APP_NAME,
        'CFBundleDisplayName': APP_NAME,
        'CFBundleIdentifier': 'com.markus.whisper-dictation-local',
        'CFBundleShortVersionString': APP_VERSION,
        'CFBundleVersion': APP_VERSION,
        'LSMinimumSystemVersion': '11.0',
        'LSUIElement': True,
        'NSMicrophoneUsageDescription':
            'Whisper Dictation Local records your voice to transcribe it locally.',
        'NSAppleEventsUsageDescription':
            'Whisper Dictation Local can pause and resume Music or Spotify while you dictate.',
    },
    'packages': [
        'whisper',
        'torch',
        'rumps',
        'pynput',
        'pyaudio',
        'numpy',
        'tiktoken',
        'AppKit',
        'ApplicationServices',
        'AVFoundation',
        'objc',
        'Foundation',
    ],
    'includes': [
        'unicodedata',
        'tiktoken_ext.openai_public',
    ],
}

setup(
    name=APP_NAME,
    app=APP,
    options={'py2app': OPTIONS},
    setup_requires=['py2app'],
)
