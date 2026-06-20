"""VOICEVOX Nemo adapter.

Same HTTP API as VOICEVOX, different default port (50121) and a
character-less voice catalogue aimed at neutral / professional use.
Runs as a separate engine binary, so users who want both Nemo voices
and the regular VOICEVOX character voices in the same Anki collection
boot two engines and let routing decide which preset plays.
"""

from __future__ import annotations

from .voicevox import VoicevoxProvider


class VoicevoxNemoProvider(VoicevoxProvider):
    name = "voicevox_nemo"
    display_name = "VOICEVOX Nemo"
    DEFAULT_ENDPOINT = "http://localhost:50121"
