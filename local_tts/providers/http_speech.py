"""Shared base for "POST text, get audio back" HTTP speech engines.

Cloud engines (and OpenAI-compatible local servers) all look alike: an
endpoint, a bearer key, a JSON body, audio bytes in the response. This
class owns that plumbing so a new engine is a small subclass supplying
`build_request` and a voice list, then one registration line.

API keys live in `provider_settings`, never on a preset, so they are not
part of the cache fingerprint and never appear in logs or error text.
"""

from __future__ import annotations

import os
from typing import Any

from ..presets import Preset
from .base import ProviderError, VoiceInfo


class HttpSpeechProvider:
    name = ""
    display_name = ""
    display_language = ""

    DEFAULT_ENDPOINT = ""
    API_KEY_ENV = ""          # env var consulted when no key is saved
    HEALTH_PATH = ""          # GET path for the Test button; "" skips the request
    VOICES: tuple[str, ...] = ()
    DEFAULT_TIMEOUT = 30

    # ---- subclass hooks ----

    def options_schema(self) -> dict[str, Any]:
        raise NotImplementedError

    def build_request(
        self, text: str, options: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """Return `(path, json_body)` for the synthesis POST."""
        raise NotImplementedError

    def auth_headers(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def parse_audio(self, response: Any) -> bytes:
        return response.content

    # ---- shared plumbing ----

    def provider_options_schema(self) -> dict[str, Any]:
        return {
            "endpoint": {"type": "string", "default": self.DEFAULT_ENDPOINT},
            "api_key": {"type": "string", "default": "", "secret": True},
            "timeout": {"type": "integer", "default": self.DEFAULT_TIMEOUT, "min": 1, "max": 300},
        }

    def _endpoint(self, settings: dict[str, Any]) -> str:
        return (settings.get("endpoint") or self.DEFAULT_ENDPOINT).rstrip("/")

    def _timeout(self, settings: dict[str, Any]) -> int:
        return int(settings.get("timeout") or self.DEFAULT_TIMEOUT)

    def _api_key(self, settings: dict[str, Any]) -> str:
        key = (settings.get("api_key") or "").strip()
        if not key and self.API_KEY_ENV:
            key = os.environ.get(self.API_KEY_ENV, "").strip()
        return key

    def _require_key(self, settings: dict[str, Any]) -> str:
        key = self._api_key(settings)
        # A custom endpoint may be a keyless local server; only insist on a
        # key for the provider's own default endpoint.
        if not key and self._endpoint(settings) == self.DEFAULT_ENDPOINT.rstrip("/"):
            hint = f" (or set {self.API_KEY_ENV})" if self.API_KEY_ENV else ""
            raise ProviderError(
                f"{self.display_name}: API key not set; add it in "
                f"Settings > Providers{hint}")
        return key

    @staticmethod
    def _server_message(response: Any) -> str:
        """Provider's own explanation (e.g. the quota and when it resets),
        which is far more useful than a bare 429."""
        try:
            msg = str(response.json()["error"]["message"]).strip().replace("\n", " ")
        except (ValueError, KeyError, TypeError, AttributeError):
            return ""
        return f": {msg[:200]}" if msg else ""

    def _raise_for_status(self, response: Any) -> None:
        code = response.status_code
        if code < 400:
            return
        if code in (401, 403):
            raise ProviderError(f"{self.display_name}: API key rejected (HTTP {code})")
        if code == 429:
            raise ProviderError(
                f"{self.display_name}: rate limit or quota exceeded (HTTP 429)"
                + self._server_message(response))
        body = (getattr(response, "text", "") or "").strip().replace("\n", " ")[:160]
        raise ProviderError(f"{self.display_name}: HTTP {code} {body}".rstrip())

    def _get_json(self, path: str, settings: dict[str, Any], params: dict[str, Any] | None = None) -> Any:
        import requests

        key = self._require_key(settings)
        try:
            r = requests.get(
                self._endpoint(settings) + path,
                params=params,
                headers=self.auth_headers(key),
                timeout=min(self._timeout(settings), 15),
            )
        except requests.RequestException as exc:
            raise ProviderError(
                f"{self.display_name}: cannot reach "
                f"{self._endpoint(settings)} ({type(exc).__name__})") from None
        self._raise_for_status(r)
        try:
            return r.json()
        except ValueError:
            raise ProviderError(f"{self.display_name}: invalid JSON in response") from None

    def synthesize(
        self,
        text: str,
        preset: Preset,
        provider_settings: dict[str, Any],
        *,
        split_marker: str | None = None,
        split_pause_length: float = 0.0,
    ) -> bytes:
        import requests

        if split_marker:
            text = text.replace(split_marker, " ")
        key = self._require_key(provider_settings)
        path, body = self.build_request(text, preset.options)
        try:
            r = requests.post(
                self._endpoint(provider_settings) + path,
                json=body,
                headers=self.auth_headers(key),
                timeout=self._timeout(provider_settings),
            )
        except requests.RequestException as exc:
            raise ProviderError(
                f"{self.display_name}: cannot reach "
                f"{self._endpoint(provider_settings)} ({type(exc).__name__})") from None
        self._raise_for_status(r)
        data = self.parse_audio(r)
        if not data:
            raise ProviderError(f"{self.display_name}: empty audio response")
        return data

    def health_check(self, provider_settings: dict[str, Any]) -> tuple[bool, str]:
        import requests

        try:
            key = self._require_key(provider_settings)
        except ProviderError as exc:
            return False, str(exc)
        if not self.HEALTH_PATH:
            return True, "API key present (no connectivity check for this provider)"
        try:
            r = requests.get(
                self._endpoint(provider_settings) + self.HEALTH_PATH,
                headers=self.auth_headers(key),
                timeout=min(self._timeout(provider_settings), 10),
            )
        except requests.RequestException as exc:
            return False, f"cannot reach {self._endpoint(provider_settings)} ({type(exc).__name__})"
        try:
            self._raise_for_status(r)
        except ProviderError as exc:
            return False, str(exc)
        return True, f"{self.display_name} reachable"

    def voices(self, provider_settings: dict[str, Any]) -> list[VoiceInfo]:
        return [VoiceInfo(label=v, options={"voice": v}) for v in self.VOICES]
