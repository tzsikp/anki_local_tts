"""Google Gemini TTS adapter (cloud, opt-in).

Uses the Interactions API: a single POST returns base64 WAV (24 kHz mono
16-bit), so the audio feeds the shared cache with no conversion. The model
detects the input language itself (Japanese and English both supported);
there is no speed parameter, so pacing/tone goes through the optional
`style` prompt instead.
"""

from __future__ import annotations

import base64
from typing import Any

from .base import ProviderError, VoiceInfo
from .http_speech import HttpSpeechProvider


class GeminiTTSProvider(HttpSpeechProvider):
    name = "gemini"
    display_name = "Gemini TTS (cloud)"
    display_language = ""

    DEFAULT_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta"
    API_KEY_ENV = "GEMINI_API_KEY"
    HEALTH_PATH = "/models"
    VOICES = (
        "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
        "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
        "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
        "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
        "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
    )

    # Style words from Google's speech-generation page for a few voices;
    # the offline fallback lists the rest by name only.
    _DOC_STYLES = {"Zephyr": "Bright", "Puck": "Upbeat", "Charon": "Informative",
                   "Kore": "Firm", "Sulafat": "Warm"}
    MAX_VOICE_PAGES = 60

    def options_schema(self) -> dict[str, Any]:
        return {
            "model": {"type": "string", "default": "gemini-3.8-flash-tts"},
            "voice": {"type": "string", "default": "Kore"},
            "style": {"type": "string", "default": ""},
        }

    def auth_headers(self, api_key: str) -> dict[str, str]:
        return {"x-goog-api-key": api_key} if api_key else {}

    def build_request(self, text: str, options: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        block: dict[str, Any] = {"type": "text", "text": text}
        style = (options.get("style") or "").strip()
        if style:
            block["annotations"] = [{"type": "speech_metadata", "style": style}]
        body = {
            "model": options.get("model") or "gemini-3.8-flash-tts",
            "input": [{"type": "user_input", "content": [block]}],
            "response_format": {"type": "audio", "mime_type": "audio/wav"},
            "generation_config": {
                "speech_config": [{"voice": options.get("voice") or "Kore"}],
            },
        }
        return "/interactions", body

    def parse_audio(self, response: Any) -> bytes:
        try:
            payload = response.json()
            clips = [
                c["data"]
                for step in payload.get("steps", [])
                if step.get("type") == "model_output"
                for c in step.get("content", [])
                if c.get("type") == "audio" and c.get("data")
            ]
            return base64.b64decode(clips[-1])
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError(f"{self.display_name}: response contained no audio") from None

    def _static_voices(self) -> list[VoiceInfo]:
        return [
            VoiceInfo(
                label=f"{v} - {self._DOC_STYLES[v]}" if v in self._DOC_STYLES else v,
                options={"voice": v},
                description=self._DOC_STYLES.get(v),
            )
            for v in self.VOICES
        ]

    @staticmethod
    def _voice_from_entry(e: dict[str, Any]) -> VoiceInfo | None:
        # `display_name` repeats across languages ("Tutor 1"), so the unique
        # `id` is what synthesis is addressed by.
        voice_id = e.get("id")
        name = e.get("display_name") or voice_id
        if not voice_id:
            return None
        traits = ", ".join(x for x in (
            e.get("gender"), f"{e['pitch']} pitch" if e.get("pitch") else None,
            " ".join(x for x in (e.get("language_code"), e.get("accent")) if x) or None,
        ) if x)
        tail = " | ".join(x for x in (e.get("persona"), e.get("context")) if x)
        label = " - ".join(x for x in (name, traits) if x)
        if tail:
            label += f" | {tail}"
        return VoiceInfo(label=label, options={"voice": voice_id}, description=e.get("description"))

    def voices(self, provider_settings: dict[str, Any]) -> list[VoiceInfo]:
        """Live catalog from `GET /voices` (paged); falls back to the
        documented 30 when offline, keyless, or the call fails."""
        static = self._static_voices()
        live: list[VoiceInfo] = []
        token: str | None = None
        try:
            for _ in range(self.MAX_VOICE_PAGES):
                params: dict[str, Any] = {"pageSize": 100}
                if token:
                    params["pageToken"] = token
                data = self._get_json("/voices", provider_settings, params)
                for entry in data.get("voices", []):
                    v = self._voice_from_entry(entry)
                    if v is not None:
                        live.append(v)
                token = data.get("next_page_token")
                if not token:
                    break
        except (ProviderError, AttributeError, TypeError):
            return static
        if not live:
            return static
        seen = {v.options["voice"].lower() for v in live}
        return live + [v for v in static if v.options["voice"].lower() not in seen]
