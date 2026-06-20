"""VOICEVOX Nemo adapter — registered as its own provider, runs against
:50121 by default, reuses the VOICEVOX synthesis logic."""

from __future__ import annotations

from local_tts.providers import ProviderRegistry
from local_tts.providers.voicevox import VoicevoxProvider
from local_tts.providers.voicevox_nemo import VoicevoxNemoProvider


def test_nemo_is_voicevox_subclass():
    assert issubclass(VoicevoxNemoProvider, VoicevoxProvider)


def test_nemo_has_distinct_name_and_default_endpoint():
    p = VoicevoxNemoProvider()
    assert p.name == "voicevox_nemo"
    assert p.display_name == "VOICEVOX Nemo"
    assert p.DEFAULT_ENDPOINT == "http://localhost:50121"


def test_nemo_endpoint_uses_its_own_default():
    p = VoicevoxNemoProvider()
    assert p._endpoint({}) == "http://localhost:50121"
    assert p._endpoint({"endpoint": "http://example:9000/"}) == "http://example:9000"


def test_regular_voicevox_endpoint_unaffected():
    p = VoicevoxProvider()
    assert p._endpoint({}) == "http://localhost:50021"


def test_nemo_schema_default_advertises_50121():
    schema = VoicevoxNemoProvider().provider_options_schema()
    assert schema["endpoint"]["default"] == "http://localhost:50121"


def test_default_registry_registers_both_engines():
    reg = ProviderRegistry.default()
    assert "voicevox" in reg.names()
    assert "voicevox_nemo" in reg.names()
    assert isinstance(reg.get("voicevox_nemo"), VoicevoxNemoProvider)


def test_nemo_inherits_options_schema():
    # Speaker/scale params should be identical to regular VOICEVOX so
    # the preset editor renders the same controls.
    assert VoicevoxNemoProvider().options_schema() == VoicevoxProvider().options_schema()
