from pathlib import Path

from local_tts.export import (
    field_map_for_notetype,
    fill_field,
    match_audio_field,
    store_and_reference,
    validate_field_map,
)

FIELD_MAP = {
    "sentence_jp1": "sentence_jp1_audio",
    "sentence_jp2": "sentence_jp2_audio",
}


def test_matches_unique_source_field():
    note_fields = {
        "sentence_jp1": "今日は晴れです。",
        "sentence_jp1_audio": "",
        "sentence_jp2": "明日は雨でしょう。",
        "sentence_jp2_audio": "",
    }
    assert match_audio_field(note_fields, "今日は晴れです。", FIELD_MAP) == "sentence_jp1_audio"
    assert match_audio_field(note_fields, "明日は雨でしょう。", FIELD_MAP) == "sentence_jp2_audio"


def test_jp2_text_never_resolves_to_jp1_audio():
    """The core safety guarantee: distinct sentence text must never land
    in another sentence's audio field, no matter the field order."""
    note_fields = {
        "sentence_jp1": "今日は晴れです。",
        "sentence_jp1_audio": "",
        "sentence_jp2": "明日は雨でしょう。",
        "sentence_jp2_audio": "",
    }
    result = match_audio_field(note_fields, "明日は雨でしょう。", FIELD_MAP)
    assert result != "sentence_jp1_audio"
    assert result == "sentence_jp2_audio"


def test_no_match_returns_none():
    note_fields = {"sentence_jp1": "今日は晴れです。", "sentence_jp1_audio": ""}
    assert match_audio_field(note_fields, "これはどこにもない文です。", FIELD_MAP) is None


def test_ambiguous_identical_text_skipped():
    """Two mapped fields holding the same text can't be told apart — skip
    rather than guess which one played."""
    note_fields = {
        "sentence_jp1": "同じ文です。",
        "sentence_jp1_audio": "",
        "sentence_jp2": "同じ文です。",
        "sentence_jp2_audio": "",
    }
    assert match_audio_field(note_fields, "同じ文です。", FIELD_MAP) is None


def test_empty_field_text_returns_none():
    note_fields = {"sentence_jp1": "", "sentence_jp1_audio": ""}
    assert match_audio_field(note_fields, "", FIELD_MAP) is None
    assert match_audio_field(note_fields, "   ", FIELD_MAP) is None


def test_source_field_missing_from_note():
    field_map = {"sentence_jp1": "sentence_jp1_audio", "extra_field": "extra_field_audio"}
    note_fields = {"sentence_jp1": "今日は晴れです。", "sentence_jp1_audio": ""}
    assert match_audio_field(note_fields, "今日は晴れです。", field_map) == "sentence_jp1_audio"


def test_audio_field_missing_from_note_returns_none():
    """A mapping can name an audio field the notetype doesn't have —
    don't crash, just skip."""
    note_fields = {"sentence_jp1": "今日は晴れです。"}
    assert match_audio_field(note_fields, "今日は晴れです。", FIELD_MAP) is None


def test_whitespace_normalized_before_matching():
    note_fields = {"sentence_jp1": "  今日は\n晴れです。  ", "sentence_jp1_audio": ""}
    assert match_audio_field(note_fields, "今日は 晴れです。", FIELD_MAP) == "sentence_jp1_audio"


def test_html_in_field_stripped_before_matching():
    """Anki strips HTML from a field's text before handing it to the TTS
    tag (e.g. a `<span class="c1">` highlight around the target word), so
    the note's raw HTML-bearing value must be stripped the same way or a
    highlighted sentence can never match — this was a real bug where
    auto-save silently never fired for any card using inline formatting."""
    note_fields = {
        "sentence_jp1": '<span class="c1">今日</span>は晴れです。',
        "sentence_jp1_audio": "",
    }
    assert match_audio_field(note_fields, "今日は晴れです。", FIELD_MAP) == "sentence_jp1_audio"


class _FakeMedia:
    def __init__(self):
        self.written: dict[str, bytes] = {}

    def write_data(self, desired_name: str, data: bytes) -> str:
        self.written[desired_name] = data
        return desired_name


class _FakeCol:
    def __init__(self):
        self.media = _FakeMedia()


def test_store_and_reference_builds_sound_tag(tmp_path: Path):
    cache_file = tmp_path / "deadbeef.opus"
    cache_file.write_bytes(b"fake-opus-bytes")
    col = _FakeCol()
    tag = store_and_reference(col, cache_file)
    assert tag == "[sound:deadbeef.opus]"
    assert col.media.written["deadbeef.opus"] == b"fake-opus-bytes"


def test_store_and_reference_falls_back_when_ffmpeg_missing_or_broken(tmp_path: Path):
    """No ffmpeg (None) or a broken/nonexistent one must fall back to
    storing the source bytes verbatim, not raise or drop the file."""
    cache_file = tmp_path / "deadbeef.opus"
    cache_file.write_bytes(b"fake-opus-bytes")
    col = _FakeCol()
    tag = store_and_reference(col, cache_file, "/nonexistent/ffmpeg-binary")
    assert tag == "[sound:deadbeef.opus]"
    assert col.media.written["deadbeef.opus"] == b"fake-opus-bytes"


def test_store_and_reference_transcodes_to_mp3_for_ios_compatibility(tmp_path: Path):
    """iOS cannot decode the Opus-in-Ogg container the live-playback cache
    uses at all (only Opus-in-.caf, which cache.py doesn't produce), so
    exported audio must be transcoded to MP3 -- the one format every Anki
    client (desktop, AnkiWeb, AnkiDroid, AnkiMobile) is guaranteed to
    play -- whenever ffmpeg is available."""
    import shutil
    import subprocess

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        import pytest
        pytest.skip("ffmpeg not installed")

    wav_path = tmp_path / "source.wav"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=0.2", "-ar", "24000", "-ac", "1",
         str(wav_path), "-y"],
        check=True,
    )
    cache_file = tmp_path / "deadbeef.wav"
    cache_file.write_bytes(wav_path.read_bytes())

    col = _FakeCol()
    tag = store_and_reference(col, cache_file, ffmpeg)
    assert tag == "[sound:deadbeef.mp3]"
    mp3_bytes = col.media.written["deadbeef.mp3"]
    assert mp3_bytes != cache_file.read_bytes()
    assert len(mp3_bytes) > 0


class _FakeNote(dict):
    def keys(self):  # noqa: A003 - mirrors anki.notes.Note's field-name keys()
        return super().keys()


def test_fill_field_writes_when_empty():
    note = _FakeNote({"sentence_jp1_audio": ""})
    assert fill_field(note, "sentence_jp1_audio", "[sound:x.opus]", overwrite=False) is True
    assert note["sentence_jp1_audio"] == "[sound:x.opus]"


def test_fill_field_skips_when_populated_and_not_overwriting():
    note = _FakeNote({"sentence_jp1_audio": "[sound:existing.opus]"})
    assert fill_field(note, "sentence_jp1_audio", "[sound:x.opus]", overwrite=False) is False
    assert note["sentence_jp1_audio"] == "[sound:existing.opus]"


def test_fill_field_overwrites_when_requested():
    note = _FakeNote({"sentence_jp1_audio": "[sound:existing.opus]"})
    assert fill_field(note, "sentence_jp1_audio", "[sound:x.opus]", overwrite=True) is True
    assert note["sentence_jp1_audio"] == "[sound:x.opus]"


def test_fill_field_missing_field_returns_false():
    note = _FakeNote({"other_field": ""})
    assert fill_field(note, "sentence_jp1_audio", "[sound:x.opus]", overwrite=True) is False


NESTED_FIELD_MAP = {
    "1707000000001": {"sentence_jp1": "sentence_jp1_audio"},
    "1707000000002": {"vocab_jp": "vocab_jp_audio"},
}


def test_field_map_for_notetype_returns_scoped_map():
    assert field_map_for_notetype(NESTED_FIELD_MAP, "1707000000001") == {
        "sentence_jp1": "sentence_jp1_audio"
    }
    assert field_map_for_notetype(NESTED_FIELD_MAP, "1707000000002") == {
        "vocab_jp": "vocab_jp_audio"
    }


def test_field_map_for_notetype_unmapped_returns_empty():
    assert field_map_for_notetype(NESTED_FIELD_MAP, "9999999999999") == {}


def test_field_map_for_notetype_accepts_int_id():
    """Anki notetype ids come back as ints from `note.note_type()['id']`;
    the map is keyed by str, so lookups must coerce."""
    assert field_map_for_notetype(NESTED_FIELD_MAP, 1707000000001) == {
        "sentence_jp1": "sentence_jp1_audio"
    }


def test_field_map_for_notetype_none_id_returns_empty():
    assert field_map_for_notetype(NESTED_FIELD_MAP, None) == {}


FIELD_MAP_SINGLE = {"sentence_jp1": "sentence_jp1_audio"}


def test_validate_field_map_no_problems():
    available = {"sentence_jp1", "sentence_jp1_audio", "sentence_en1"}
    assert validate_field_map(FIELD_MAP_SINGLE, available) == []


def test_validate_field_map_flags_missing_source_field():
    available = {"sentence_jp1_audio"}
    problems = validate_field_map(FIELD_MAP_SINGLE, available)
    assert len(problems) == 1
    assert "sentence_jp1" in problems[0]


def test_validate_field_map_flags_missing_audio_field():
    available = {"sentence_jp1"}
    problems = validate_field_map(FIELD_MAP_SINGLE, available)
    assert len(problems) == 1
    assert "sentence_jp1_audio" in problems[0]


def test_validate_field_map_flags_both_missing_independently():
    problems = validate_field_map(FIELD_MAP_SINGLE, set())
    assert len(problems) == 2


# ---- batch export ----

class _Note(dict):
    def __init__(self, nid, **fields):
        super().__init__(fields)
        self.id = nid


def _plan(notes, field_map={"S": "A"}, preset="p", lang="ja_JP"):
    from local_tts.export import plan_batch

    return plan_batch(notes, lambda n: field_map, lambda n, l: preset, lambda n, s: lang)


def test_plan_batch_queues_only_empty_audio_with_text():
    plan = _plan([_Note(1, S="x", A=""), _Note(2, S="x", A="<br>"),
                  _Note(3, S="x", A="[sound:a.mp3]"), _Note(4, S="<br>", A=""),
                  _Note(5, S="x", A='<img src="i.png">')])
    assert [j.note_id for j in plan.jobs] == [1, 2]
    assert plan.filled == 1 + 1
    assert plan.jobs[0].lang == "ja_JP"


def test_plan_batch_counts_unmapped_misconfigured_and_no_preset():
    assert _plan([_Note(1, S="x", A="")], field_map={}).unmapped_notes == 1
    assert _plan([_Note(1, S="x")]).misconfigured_notes == 1
    assert _plan([_Note(1, S="x", A="")], preset=None).no_preset == 1


def test_plan_batch_two_sources_for_one_audio_field_queue_once():
    plan = _plan([_Note(1, S="x", T="y", A="")], field_map={"S": "A", "T": "A"})
    assert len(plan.jobs) == 1


def _run(outcomes, cancel_after=None):
    from local_tts.export import BatchJob, run_batch

    jobs = [BatchJob(i, "S", "A", "x", "p", None) for i in range(len(outcomes))]
    calls = []

    def synth(job):
        calls.append(job.note_id)
        value = outcomes[job.note_id]
        if isinstance(value, Exception):
            raise value
        return value

    return run_batch(jobs, synth,
                     lambda: cancel_after is not None and len(calls) >= cancel_after,
                     lambda done, total: None)


def test_run_batch_stops_after_three_consecutive_failures():
    result = _run(["ok", RuntimeError("429"), RuntimeError("b"), RuntimeError("c"), "ok"])
    assert (len(result.done), result.failed, result.not_attempted) == (1, 3, 1)
    assert result.stopped == "failures"
    assert result.first_error == "429"


def test_run_batch_success_resets_failure_streak():
    err = RuntimeError("e")
    result = _run([err, err, "ok", err, err, None])
    assert (len(result.done), result.failed, result.empty, result.stopped) == (1, 4, 1, "")


def test_run_batch_cancel_keeps_finished_work():
    result = _run(["a", "b", "c"], cancel_after=2)
    assert (len(result.done), result.not_attempted, result.stopped) == (2, 1, "cancelled")


def test_tts_tag_langs():
    from local_tts.export import tts_tag_langs

    templates = [
        "{{^S_Audio}}{{tts ja_JP:S}}{{/S_Audio}}{{S_Audio}}",
        "{{tts en_US speed=0.9 voices=LocalTTS:kana:M}}",
        "{{tts en_US voices=LocalTTS:S}}",
        "{{S}}",
    ]
    assert tts_tag_langs(templates) == {"S": "ja_JP", "M": "en_US"}
