"""Loaded by Orca at its start. Writes what it says to a file instead of a speaker."""

import os

from orca import speech

_file = open(os.environ["SPEECH_LOG"], "a", buffering=1)


def _write(text, *args, **kwargs):
    text = " ".join(str(text).split())
    if text:
        _file.write(text + "\n")


speech._speak = _write
speech.speak_character = _write
# Names of the pressed keys.
speech.speak_key_event = lambda *args, **kwargs: None
