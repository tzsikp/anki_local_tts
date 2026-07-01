"""Opt-in export of synthesized audio into note fields, for playback on
AnkiMobile / AnkiDroid (neither can run a local engine, so the runtime
cache in `cache.py` is invisible to them).

Anki's `TTSTag` only carries the rendered field text — not which field it
came from (see `player.py`). `match_audio_field` recovers the source field
by comparing the played text against the note's own field values, and
only acts on a *unique* match. This is the guarantee that keeps a mapping
like `sentence_jp2 -> sentence_jp2_audio` from ever writing into
`sentence_jp1_audio`: if two mapped fields hold identical text, the match
is ambiguous and nothing is written.

Mappings are scoped per notetype (`field_map_for_notetype`) rather than
global, so the same generic field name on two unrelated notetypes can't
cross-wire, and `validate_field_map` flags a mapping that references a
field the notetype doesn't actually have (e.g. after a rename).

Anki objects (`col`, `note`) are used structurally (duck-typed) so this
module has no hard `anki` import and stays unit-testable with plain fakes.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .text.cleanup import strip_html

MP3_BITRATE = "64k"


def _norm(text: str) -> str:
    """Normalize a raw note-field value for comparison against
    `TTSTag.field_text`. Anki strips HTML from the field before handing it
    to the TTS tag (e.g. a `<span class="c1">` highlight around the target
    word), so this side of the comparison must strip HTML too, or any
    field with inline formatting never matches.

    Whitespace is dropped entirely rather than just collapsed: Anki's own
    HTML-to-text stripper doesn't necessarily insert a space at every
    inline-tag boundary the way BeautifulSoup's `get_text(" ")` does, so
    the two sides can gain or lose incidental spaces at tag boundaries
    even after stripping. Japanese carries no meaningful inter-word
    spacing, so ignoring whitespace entirely for matching purposes is
    safe and avoids false negatives from that mismatch."""
    return "".join(strip_html(text or "").split())


def field_map_for_notetype(
    save_audio_field_map: dict[str, dict[str, str]],
    notetype_id: object,
) -> dict[str, str]:
    """Look up the source->audio field mapping scoped to one notetype.

    Mappings are keyed by notetype so the same generic field name (e.g.
    `sentence_jp1`) on two unrelated notetypes never cross-wires. Returns
    an empty dict — meaning "nothing configured for this notetype" — for
    `None`/unmapped ids rather than raising, since most notes reviewed
    won't have a mapping at all."""
    if notetype_id is None:
        return {}
    return dict(save_audio_field_map.get(str(notetype_id), {}))


def validate_field_map(field_map: dict[str, str], available_fields: Any) -> list[str]:
    """Return one human-readable problem per field name (source or audio)
    referenced in `field_map` that doesn't exist among `available_fields`.

    The Settings UI constrains these to dropdowns of real field names, so
    this is mainly a safety net for a field renamed/deleted after the
    mapping was saved — misconfiguration should surface as a warning, not
    a silent no-op."""
    available = set(available_fields)
    problems: list[str] = []
    for source_field, audio_field in field_map.items():
        if source_field not in available:
            problems.append(f"source field {source_field!r} not found on this note type")
        if audio_field not in available:
            problems.append(f"audio field {audio_field!r} not found on this note type")
    return problems


def match_audio_field(
    note_fields: dict[str, str],
    field_text: str,
    field_map: dict[str, str],
) -> str | None:
    """Return the audio field to write to, or None if no safe match exists.

    A match requires exactly one mapped source field on the note whose
    (whitespace-normalized) value equals `field_text`, and its mapped
    audio field must itself be a field on the note. Zero or multiple
    matches return None — ambiguous text is never guessed at.
    """
    target = _norm(field_text)
    if not target:
        return None
    matched_audio_fields = {
        audio_field
        for source_field, audio_field in field_map.items()
        if source_field in note_fields and _norm(note_fields[source_field]) == target
    }
    if len(matched_audio_fields) != 1:
        return None
    audio_field = next(iter(matched_audio_fields))
    return audio_field if audio_field in note_fields else None


def _transcode_to_mp3(data: bytes, ffmpeg: str) -> bytes | None:
    """Transcode cached audio (Opus/Ogg or WAV — whichever `cache.py`
    produced) to MP3. Returns None on any failure so the caller can fall
    back to storing the source bytes as-is."""
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error",
             "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", MP3_BITRATE, "-f", "mp3", "pipe:1"],
            input=data, capture_output=True, timeout=15, check=True,
        )
        return proc.stdout or None
    except (subprocess.SubprocessError, OSError):
        return None


def store_and_reference(col: Any, cache_path: Path, ffmpeg: str | None = None) -> str:
    """Copy a cached audio file into `collection.media` and return its
    `[sound:...]` tag.

    The live-playback cache is Opus-in-Ogg (small, fine for desktop's
    `mpv`-based player) or WAV as a no-ffmpeg fallback — but iOS cannot
    decode Opus-in-Ogg at all (it only understands Opus wrapped in `.caf`,
    which `cache.py` doesn't produce), so a synced Ogg-Opus file silently
    fails to play on AnkiMobile. MP3 is the one lossy format guaranteed to
    decode on every Anki client (desktop, AnkiWeb's browser `<audio>`,
    AnkiDroid, and AnkiMobile), so exported audio is transcoded to MP3
    when `ffmpeg` is available. Falls back to storing the source bytes
    verbatim (extension unchanged) if `ffmpeg` is None or the transcode
    fails — WAV already plays everywhere, so this only degrades an Opus
    source, and only when ffmpeg is missing or errors.

    Reuses the cache's own content-hash stem as the desired media name
    (with the actual extension written), so re-saving identical audio
    dedups for free."""
    data = cache_path.read_bytes()
    name = cache_path.name
    if ffmpeg is not None:
        mp3 = _transcode_to_mp3(data, ffmpeg)
        if mp3 is not None:
            data = mp3
            name = f"{cache_path.stem}.mp3"
    stored_name = col.media.write_data(name, data)
    return f"[sound:{stored_name}]"


def fill_field(note: Any, audio_field: str, sound_tag: str, *, overwrite: bool) -> bool:
    """Write `sound_tag` into `note[audio_field]`. Returns whether a write
    happened. Does not call `col.update_note` — callers batch that so
    several fields on one note cost a single flush."""
    if audio_field not in note.keys():
        return False
    if not overwrite and note[audio_field].strip():
        return False
    note[audio_field] = sound_tag
    return True
