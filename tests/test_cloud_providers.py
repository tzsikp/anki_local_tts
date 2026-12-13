"""HttpSpeechProvider plumbing, Gemini adapter, and language-gated digits."""
from __future__ import annotations

import base64

import pytest

from local_tts.presets import Preset
from local_tts.providers import ProviderRegistry
from local_tts.providers.base import ProviderError
from local_tts.providers.gemini_tts import GeminiTTSProvider
from local_tts.text import digit_kanji

import requests


class Resp:
    def __init__(self, status=200, payload=None, content=b"", text=""):
        self.status_code = status
        self._payload = payload
        self.content = content
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def _audio_payload(raw: bytes) -> dict:
    return {"steps": [
        {"type": "thought", "content": []},
        {"type": "model_output",
         "content": [{"type": "audio", "data": base64.b64encode(raw).decode()}]},
    ]}


def _preset(**opts) -> Preset:
    return Preset(name="g", provider="gemini", options=opts)


@pytest.fixture
def captured(monkeypatch):
    calls = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.update(url=url, json=json, headers=headers, timeout=timeout)
        return calls.get("resp", Resp(payload=_audio_payload(b"RIFFxxxx")))

    monkeypatch.setattr(requests, "post", fake_post)
    return calls


def test_registered_by_default():
    assert ProviderRegistry.default().get("gemini") is not None


def test_synthesize_request_shape_and_decode(captured):
    out = GeminiTTSProvider().synthesize(
        "hello", _preset(voice="Puck", style="slowly"), {"api_key": "SECRET"})
    assert out == b"RIFFxxxx"
    assert captured["url"].endswith("/v1beta/interactions")
    assert captured["headers"] == {"x-goog-api-key": "SECRET"}
    body = captured["json"]
    assert body["generation_config"]["speech_config"] == [{"voice": "Puck"}]
    block = body["input"][0]["content"][0]
    assert block["text"] == "hello"
    assert block["annotations"][0]["style"] == "slowly"


def test_style_omitted_when_empty(captured):
    GeminiTTSProvider().synthesize("hi", _preset(style=""), {"api_key": "k"})
    assert "annotations" not in captured["json"]["input"][0]["content"][0]


def test_split_marker_is_stripped(captured):
    GeminiTTSProvider().synthesize("三・四", _preset(), {"api_key": "k"}, split_marker="・")
    assert captured["json"]["input"][0]["content"][0]["text"] == "三 四"


def test_env_var_fallback(captured, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "ENVKEY")
    GeminiTTSProvider().synthesize("hi", _preset(), {})
    assert captured["headers"] == {"x-goog-api-key": "ENVKEY"}


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="API key not set"):
        GeminiTTSProvider().synthesize("hi", _preset(), {})


@pytest.mark.parametrize("status,needle", [(401, "rejected"), (403, "rejected"),
                                           (429, "rate limit"), (500, "HTTP 500")])
def test_http_errors_map_to_provider_error(captured, status, needle):
    captured["resp"] = Resp(status=status, text="boom")
    with pytest.raises(ProviderError, match=needle) as ei:
        GeminiTTSProvider().synthesize("hi", _preset(), {"api_key": "SECRET"})
    assert "SECRET" not in str(ei.value)


def test_connection_error_hides_key(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("https://x?key=SECRET")
    monkeypatch.setattr(requests, "post", boom)
    with pytest.raises(ProviderError, match="cannot reach") as ei:
        GeminiTTSProvider().synthesize("hi", _preset(), {"api_key": "SECRET"})
    assert "SECRET" not in str(ei.value)


def test_response_without_audio_raises(captured):
    captured["resp"] = Resp(payload={"steps": []})
    with pytest.raises(ProviderError, match="no audio"):
        GeminiTTSProvider().synthesize("hi", _preset(), {"api_key": "k"})


def test_health_check(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp(200))
    assert GeminiTTSProvider().health_check({"api_key": "k"})[0] is True
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp(401))
    ok, msg = GeminiTTSProvider().health_check({"api_key": "k"})
    assert not ok and "rejected" in msg
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert GeminiTTSProvider().health_check({})[0] is False


def test_custom_endpoint_needs_no_key(captured):
    GeminiTTSProvider().synthesize("hi", _preset(), {"endpoint": "http://localhost:9/v1beta"})
    assert captured["url"].startswith("http://localhost:9/v1beta")
    assert captured["headers"] == {}


def _voice_page(names, token=None):
    return {"voices": [{"id": f"en-us-{n.lower()}", "display_name": n, "language_code": "en-US",
                        "accent": "General American", "persona": "Tutor", "context": "Edu",
                        "gender": "female", "pitch": "high", "description": f"{n} desc"}
                       for n in names],
            **({"next_page_token": token} if token else {})}


def test_static_fallback_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    p = GeminiTTSProvider()
    voices = p.voices({})
    assert len(voices) == len(p.VOICES)
    assert {v.label for v in voices if v.options["voice"] == "Kore"} == {"Kore - Firm"}


def test_live_voices_paged_and_deduped(monkeypatch):
    pages = {None: _voice_page(["Bodi", "Kore"], token="t2"), "t2": _voice_page(["Lumi"])}
    seen = []

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.append((url, params, headers))
        return Resp(payload=pages[(params or {}).get("pageToken")])

    monkeypatch.setattr(requests, "get", fake_get)
    p = GeminiTTSProvider()
    voices = p.voices({"api_key": "SECRET"})
    names = [v.options["voice"] for v in voices]
    assert names[:3] == ["en-us-bodi", "en-us-kore", "en-us-lumi"]
    assert len(names) == len(p.VOICES) + 3
    assert voices[0].label == "Bodi - female, high pitch, en-US General American | Tutor | Edu"
    assert voices[0].description == "Bodi desc"
    assert seen[0][0].endswith("/v1beta/voices") and seen[0][2] == {"x-goog-api-key": "SECRET"}
    assert seen[1][1]["pageToken"] == "t2"


def test_duplicate_display_names_stay_distinct():
    e = lambda i: {"id": f"{i}-tutor-1", "display_name": "Tutor 1", "language_code": i}
    voices = GeminiTTSProvider()._voice_from_entry(e("ja-jp")), GeminiTTSProvider()._voice_from_entry(e("ko-kr"))
    assert voices[0].options["voice"] != voices[1].options["voice"]


def test_429_includes_server_message(captured):
    captured["resp"] = Resp(status=429, payload={"error": {"message": "limit: 10 requests per day"}})
    with pytest.raises(ProviderError, match="10 requests per day"):
        GeminiTTSProvider().synthesize("hi", _preset(), {"api_key": "k"})


@pytest.mark.parametrize("resp", [Resp(401), Resp(200, payload={"voices": []}),
                                  Resp(200, payload=["not", "a", "dict"])])
def test_live_voices_failures_fall_back(monkeypatch, resp):
    monkeypatch.setattr(requests, "get", lambda *a, **k: resp)
    p = GeminiTTSProvider()
    assert len(p.voices({"api_key": "k"})) == len(p.VOICES)


def test_live_voices_connection_error_falls_back(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    p = GeminiTTSProvider()
    assert len(p.voices({"api_key": "k"})) == len(p.VOICES)


def test_provider_schema_marks_key_secret():
    assert GeminiTTSProvider().provider_options_schema()["api_key"]["secret"] is True


@pytest.mark.parametrize("lang,expected", [
    (None, True), ("ja", True), ("ja_JP", True), ("JA-jp", True),
    ("en_US", False), ("en_GB", False), ("de", False),
])
def test_digit_kanji_language_gate(lang, expected):
    assert digit_kanji.applies_to_lang(lang) is expected
