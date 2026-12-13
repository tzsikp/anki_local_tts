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

from .base import ProviderError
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
