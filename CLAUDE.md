# Local TTS for Anki — Project Guide

This file is the working brief for Claude. It captures what we're building, the design rules, the relevant Anki internals, and how to use the reference codebase in `awesometts/`.

---

## 1. What we're building

An Anki add-on that synthesizes audio **at review time** (no permanent media files), driven by **reusable named presets** that point at **local AI TTS engines** — primarily for Japanese decks.

User-facing spec: `README.md`. Read it once before writing code.

### Scope vs. AwesomeTTS
AwesomeTTS (the source under `awesometts/`) is **a reference, not a base**. We are not forking it. We will:
- borrow ideas from `text.py` (sanitization), `router.py` (provider dispatch), `service/*.py` (provider adapters), and `ttsplayer.py` (the `{{tts:...}}` hook into Anki's `TTSProcessPlayer`),
- **not** import its code, GUI, config schema, or service catalogue. Most of AwesomeTTS targets cloud providers (Google, Azure, AWS, ElevenLabs, etc.) we explicitly don't want.

If you find yourself copy-pasting from `awesometts/`, stop and re-derive the smaller, focused version we actually need.

---

## 2. Non-negotiable design rules

1. **Local-first.** VOICEVOX first; Piper, Style-Bert-VITS2, Coqui and other self-hosted engines after. **Cloud providers are allowed only as opt-in adapters** (Gemini TTS is the first), for languages local engines don't cover well (English). They are never the default, must subclass `providers/http_speech.py:HttpSpeechProvider`, and keep their API key in `provider_settings` (never on a preset, never logged). Cloud TTS handling Japanese poorly is still the thesis for Japanese decks. Provider churn is real (OpenAI's speech models are retired 2027-01-06), so keep each cloud adapter one small file.
2. **No pre-generated media.** Audio lives in a runtime cache keyed by `(preset config + processed text)`. The cache is disposable; it must never write into the Anki `collection.media` folder. **One sanctioned exception:** the Audio export feature (`export.py`) persists cache files into `collection.media` and a note field, because AnkiMobile/AnkiDroid cannot run a local engine at all and this is the only way to get audio there. It only acts on notetypes with a configured field mapping (empty by default, so nothing happens until the user sets one up); `cfg.auto_save_audio` (off by default) additionally gates automatic saving during review, while the manual paths (Tools menu, shortcut, editor button) are always available once a mapping exists.
3. **Presets are the unit of configuration.** Provider, voice, speed, regex rules all live on a named preset. Card templates do **not** name presets — a central routing table (per-deck → per-notetype → per-language → default) decides which preset plays. See §3.
4. **No provider-specific code outside `providers/`.** VOICEVOX is the first adapter, not the architecture. The rest of the addon must talk to providers exclusively through the abstract `Provider` interface (§6). If you find yourself importing `voicevox` from `player.py`, `cache.py`, `presets.py`, or the GUI, you've leaked the abstraction. Swapping to Piper or Style-Bert-VITS2 later must be: add a file under `providers/`, register it, done.
5. **Transparent text processing.** Built-in cleanup pipeline is fixed and documented (HTML strip → ruby → bracket readings → cloze braces). Anything language-specific beyond that must be expressed as user-visible regex rules on the preset. No hidden NLP, no auto-language detection, no silent "smart" rewrites.
6. **Japanese-first, not Japanese-only.** The cleanup pipeline and defaults target Japanese decks (furigana, ruby, `日々[ひび]` bracket readings, pitch notation), but nothing in the architecture should hardcode `ja`.
7. **Non-blocking review UI.** Synthesis runs off the Qt main thread. Cache hits play instantly; misses synthesize asynchronously without freezing the reviewer.
8. **Cache invalidation is automatic.** Changing any field of a preset (voice, speed, regex list, cleanup options) invalidates entries derived from it. Implement by hashing the canonical preset JSON + processed text into the cache key.

---

## 3. Template-tag syntax — decided: option A

We use Anki's built-in TTS tag and register a `TTSProcessPlayer`, the same hook AwesomeTTS uses (`awesometts/awesometts/ttsplayer.py`). Card templates contain a stock-looking tag like:

```
{{tts ja_JP voices=LocalTTS:FieldName}}
```

The voice name (`LocalTTS`) routes playback to our player. We do **not** invent a `{{tts:Preset:Field}}` syntax — that would clash with Anki's namespace and break the built-in playback queue / replay shortcut.

### Preset selection is NOT in the template

This is the biggest UX fix over AwesomeTTS. In AwesomeTTS, the voice/preset is encoded in the card template — changing engine or voice means editing every note type, re-saving, and dealing with the per-language voice mapping. **We don't do that.**

The template only declares "this field wants TTS". The actual preset is chosen by a **central routing table** in the addon config, evaluated at playback time. Resolution order (first match wins):

1. **Per-deck override** — `deck_id → preset_name`. Editable from the global settings dialog as a simple two-column table; no template edits required.
2. **Per-note-type override** — `notetype_id → preset_name`.
3. **Per-language fallback** — `lang_code → preset_name` (e.g. `ja → "Japanese VOICEVOX Tsumugi"`).
4. **Global default preset.**

Switching the entire collection from VOICEVOX-Tsumugi to Piper-Female is a single dropdown change in settings. Switching one deck is one row in the routing table. Templates are never touched.

Implementation notes:
- The Anki `TTSTag` carries a language code (`ja_JP`) but not a deck/note-type. Get the current card via `mw.reviewer.card` inside `_play` to resolve `deck_id` and `notetype_id`. Fall back gracefully if no reviewer context (e.g. preview).
- Register one synthetic `TTSVoice(name="LocalTTS", lang=...)` per language we care about so Anki's TTS tag accepts it for any deck without re-registration. AwesomeTTS does this in `ttsplayer.py:get_available_voices` — same pattern.
- The routing table lives in `config.json`, not in note templates. Changes take effect on next playback (no Anki restart, no template re-save).

---

## 4. Architecture

```
Anki reviewer
   ↓  TTSProcessPlayer.get_available_voices / _play   (player.py)
Tag resolver           → which preset?            (routing.py)
   ↓
Field text             ← already substituted by Anki
   ↓
Cleanup pipeline       (HTML, ruby, brackets, cloze, CJK spaces) — fixed order
   ↓
Regex transforms       (cfg.regex_rules or preset.regex_rules override, in order)
   ↓
Auto-mark digit pauses (text/auto_marker.py — `、` between digits → marker)
   ↓
Effective preset       Preset.with_defaults(cfg.voice_defaults) — merges
                       global voice defaults under preset.options.
                       Drives both fingerprint and provider call.
   ↓
Cache lookup           key = sha256(effective.fingerprint() ‖ processed
                                    ‖ optional synthesis-modifier extras)
   ↓ miss
Provider adapter       (voicevox, …) with split_marker/split_pause_length kwargs
   ↓
Cache write + playback (av_player / aqt.sound)
```

### Module layout

```
local_tts/
  __init__.py            # Anki entry point: register hooks, build singletons
  addon.py               # Addon class wiring config + providers + cache + player
  config.py              # Load/save settings via mw.addonManager.getConfig
  presets.py             # Preset / RegexRule / CleanupOptions + Preset.with_defaults + fingerprint
  routing.py             # deck → notetype → language → default lookup
  cache.py               # Disk cache (user_files/cache), LRU + Opus transcode
  audio.py               # concat_wavs(wavs, silence_seconds) — generic same-format WAV joiner
  text/
    cleanup.py           # HTML, ruby, brackets, cloze, CJK-inner spaces — pure functions
    regex_rules.py       # validate_pattern + apply
    auto_marker.py       # digit-、-digit → marker (toggle-driven)
  providers/
    base.py              # Provider protocol (incl. split_marker/split_pause_length kwargs)
    http_speech.py       # base class for "POST text, get audio" HTTP engines (key, errors, health)
    gemini_tts.py        # opt-in cloud adapter (Gemini TTS, Interactions API)
    voicevox.py
    piper.py             # later
    generic_http.py      # later
  player.py              # TTSProcessPlayer subclass; resolves effective preset, async dispatch
  export.py              # opt-in: match played text to a note field, save into collection.media
  gui/
    settings.py          # Global Settings dialog: General / Providers / Presets / Rules / Routing
    preset_editor.py     # CRUD preset; voice picker + test-play; per-option inherit checkboxes
```

Keep modules small and pure where possible. Everything under `text/` plus `audio.py`, `cache.py`, `presets.py`, `routing.py` must be trivially unit-testable without Anki.

---

## 5. Anki internals cheat-sheet

- Anki ≥ 2.1.50 uses Qt 6 / PyQt6. Target current stable (Anki 24.x at time of writing). Imports: `from aqt import mw`, `from aqt.sound import av_player`, `from aqt.tts import TTSProcessPlayer, TTSVoice`, `from anki.sound import AVTag, TTSTag`.
- Config persistence: `mw.addonManager.getConfig(__name__)` / `writeConfig`. JSON-only.
- Per-addon writable dir: `mw.addonManager.addonsFolder(__name__)/user_files/` — cache and exported presets go here.
- Reviewer hooks: `aqt.gui_hooks.card_will_show`, `reviewer_did_show_question/answer`. Field filters: `anki.hooks.field_filter`.
- Long work: never block the main thread. Use `mw.taskman.run_in_background(task, on_done)` — same pattern AwesomeTTS uses (`ttsplayer.py`).
- Logging: a single addon-scoped logger writing to `user_files/log/`. Don't print to stdout.

---

## 5b. Config schema (current)

```jsonc
{
  "enabled": true,
  "default_preset": "Japanese VOICEVOX Tsumugi",
  "routing": {
    "by_deck":     { "1707000000000": "Japanese VOICEVOX Zundamon" },
    "by_notetype": { "1707111111111": "Japanese Piper Female" },
    "by_language": { "ja": "Japanese VOICEVOX Tsumugi", "en": "English Piper" }
  },
  "provider_settings": {
    "voicevox": { "endpoint": "http://localhost:50021" },
    // Secrets live here, not on presets. api_key falls back to $GEMINI_API_KEY.
    "gemini": { "endpoint": "https://generativelanguage.googleapis.com/v1beta", "api_key": "", "timeout": 30 }
  },
  // Global cleanup pipeline flags — applied to every preset that doesn't
  // override. Always-on steps (HTML, cloze, whitespace) are not in here.
  "cleanup": { "ruby_mode": "base", "bracket_mode": "base",
               "brackets": ["[]", "()"], "collapse_cjk_spaces": true },
  // Global ordered regex substitutions, after cleanup. Apply to every
  // preset that doesn't override.
  "regex_rules": [
    { "enabled": true, "pattern": "20日", "replacement": "はつか" }
  ],
  // VOICEVOX split-marker control.
  "split_marker": "・",
  "split_pause_length": 0.03,
  "split_digits_auto": false,
  // Digit runs → classical kanji before synthesis (1990 → 千九百九十).
  // See text/digit_kanji.py. Applied only to tags whose language is ja
  // (or unknown); en_US etc. keep digits as written.
  "digits_to_kanji": true,
  // Opt-in export into collection.media — the sanctioned exception to
  // rule #2 in §2. Off by default. See §6c.
  "save_audio": {
    // Gates ONLY the automatic save-on-play during review. The manual
    // paths (Tools menu, shortcut, editor button) are NOT gated by this —
    // they're explicit one-shot actions and only need a field mapping to
    // exist for the note's notetype. See §6c.
    "auto_save": false,
    // Keyed by notetype id (str) so the same generic field name on two
    // different notetypes can't cross-wire. See §6c.
    "field_map": { "1707111111111": { "sentence_jp1": "sentence_jp1_audio" } },
    // Qt portable key-sequence text. Qt swaps Ctrl<->Cmd on macOS, so this
    // reads as Cmd+Shift+O there. Empty string disables the hotkey (the
    // Tools-menu item and editor button still work by click).
    "shortcut": "Ctrl+Shift+O"
  },
  // Cross-provider numeric voice defaults. A preset whose options omit
  // any of these keys inherits the global value. See §6a.
  "voice_defaults": { "speed": 1.0, "pitch": 0.0, "intonation": 1.0, "volume": 1.0 },
  "presets": [
    {
      "name": "Japanese VOICEVOX Tsumugi",
      "provider": "voicevox",
      // Sparse: keys absent from `options` (or set to null) inherit from
      // voice_defaults. `speaker_id` is voice-identifying so it must be
      // explicit — it's not in voice_defaults.
      "options": { "speaker_id": 8 },
      // Optional per-preset overrides. Omit (or set to None at load time)
      // to inherit the global. Empty list `[]` for regex_rules is treated
      // as inherit at the use site (player.py) — legacy data hygiene.
      "cleanup": { "ruby_mode": "base", "bracket_mode": "base",
                   "brackets": ["[]", "()"], "collapse_cjk_spaces": true },
      "regex_rules": [{ "enabled": true, "pattern": "20日", "replacement": "はつか" }]
    }
  ],
  "cache": { "max_mb": 1024, "dir": "user_files/cache" },
  "ffmpeg_path": null
}
```

Configuration scopes (cache-invalidation matters):

- **`provider_settings[name]`** — shared across every preset of that provider (endpoint). Not part of `preset.fingerprint`, so moving the server does **not** invalidate cached audio. Edited via Settings → Providers.
- **`presets[*].options`** — per-preset voice config (speaker_id, plus optional `speed`/`pitch`/`intonation`/`volume` overrides). Part of fingerprint via the *effective* options (after merging `voice_defaults`).
- **`voice_defaults`** — global baseline. Folded into every effective preset, so changing one default invalidates the cache for any preset that inherits that key. Presets that pin the value are unaffected.
- **`split_marker` / `split_pause_length` / `split_digits_auto`** — global VOICEVOX prosody control. Effects flow through the synthesized text and via `extra=` on the cache key, so cards that don't trigger the marker stay cached.

Routing resolution lives in one function (`routing.resolve(card, lang) -> Preset`) and is the only code that knows about decks/note-types. Provider adapters never see those — they receive `(text, effective_preset, provider_settings)`.

---

## 6. Provider contract

```python
class Provider:
    name: str                       # "voicevox"
    display_name: str               # "VOICEVOX"
    display_language: str           # "Japanese" or "" for multi-lang
    def provider_options_schema(self) -> dict: ...   # shared per-provider settings
    def options_schema(self) -> dict: ...            # per-preset voice options
    def synthesize(
        self, text: str, preset: Preset, provider_settings: dict,
        *,
        split_marker: str | None = None,
        split_pause_length: float = 0.0,
    ) -> bytes: ...
    def health_check(self, provider_settings: dict) -> tuple[bool, str]: ...
    def voices(self, provider_settings: dict) -> list[VoiceInfo]: ...  # optional live discovery
```

Adapters must be **stateless** apart from a `requests.Session` / config; instantiating one is cheap. Throw a typed `ProviderError` on failure; the player turns that into a user-visible message and a silent skip (no audio rather than a crash).

`split_marker` / `split_pause_length` are passed through verbatim by the player. The player resolves them from `cfg.split_marker` / `cfg.split_pause_length` and only sets `split_marker` when the marker is actually present in the processed text. Providers without chunk-pause control may ignore both kwargs and synthesize the text including the marker character.

### VOICEVOX
- Default endpoint `http://localhost:50021`.
- **Single-utterance path** (no marker, or marker absent from text): `POST /audio_query?speaker={id}&text=...` → mutate `speedScale`, `pitchScale`, `intonationScale`, `volumeScale` → `POST /synthesis?speaker={id}` → WAV bytes.
- **Marker-chunked path** (marker present in text) — uses the engine's two-step prosody pipeline so digits parse independently per chunk AND prosody flows continuously across the join:
  1. For each chunk, `POST /accent_phrases?text={chunk}&speaker={id}&is_kana=false` → `AccentPhrase[]` (with `null` mora pitch/length).
  2. Concatenate the per-chunk arrays. On every inter-chunk boundary, set the previous phrase's `pause_mora` to either `None` (length=0) or a custom mora with our `vowel_length`. See `_pause_mora()` in `voicevox.py`.
  3. `POST /mora_data?speaker={id}` with the merged `AccentPhrase[]` → engine fills in `vowel_length` and `pitch` *across the whole sequence*, so the join doesn't get a sentence-final upturn / sentence-initial attack.
  4. Build an `AudioQuery` dict: `_AUDIO_QUERY_BASE` (engine defaults — sample rate 24000, pre/post-phoneme 0.1s, etc.) ∪ `{accent_phrases: <merged>, speedScale, pitchScale, intonationScale, volumeScale}`.
  5. `POST /synthesis?speaker={id}` → WAV. One synthesis pass over the merged sequence.
- **Why both paths exist:** the single-utterance path is the common case and cheaper (one /audio_query + one /synthesis). The chunked path costs N+2 HTTP calls but is necessary when the user explicitly marks a split (because of digit parsing — `三・四倍` would become "sanjuuyon-bai" if we synthesized `三四倍` as one utterance, and `concat_wavs` of separate /synthesis calls gives intonation artifacts at each chunk boundary).
- **Other VOICEVOX endpoints you might reach for:** `/connect_waves` (server-side WAV concat, base64), `/user_dict_word` (custom kana for a token — brittle compared to the marker approach), `/audio_query_from_preset` (server-side presets, distinct from ours).
- Speaker list: `GET /speakers` — populate the preset editor dropdown lazily; cache for the session.

### 6a. Voice-defaults inheritance

`Preset.with_defaults(voice_defaults)` builds the **effective preset** by overlaying `voice_defaults` under `preset.options`. Keys missing (or `None`) on `preset.options` inherit; explicit values override. The result is what flows into both `cache.key()` and `provider.synthesize()`.

Cache consequence: changing a global `voice_defaults` value invalidates audio for every preset that inherits that key, leaves overriding presets untouched. This is the desired behavior (the audio actually differs).

GUI implementation: per inheritable schema key, the preset editor wraps the widget with an "Use global (X)" `QCheckBox`. Checked = key dropped from `preset.options` on save. The voice picker auto-unchecks inherit for any key it sets.

### 6b. Cache key extras

`AudioCache.key(preset, processed_text, extra: str = "")` — when a synthesis modifier affects audio but doesn't fit in `preset.fingerprint()`, fold it into the key via `extra`. Empty string is bit-identical to the legacy 2-arg key, so unrelated cards keep their cache.

Current uses: `extra="split=<marker>|<length>"` when the marker is present in `processed`. Avoid abusing this for anything that *could* live on the preset — it's an escape hatch for true synthesis-time modifiers.

### 6c. Audio export (`export.py`)

Opt-in via field mapping (empty by default — nothing happens for a notetype until one is configured). `cfg.auto_save_audio` (off by default) gates *only* the automatic save-on-play during review; the manual paths (Tools menu, shortcut, editor button) are deliberately not gated by it — they're explicit, one-shot actions that only need a mapping to exist, since a separate "enable the whole feature" toggle would be redundant with them. `player.py:synthesize_to_cache` factors the cleanup→cache→provider pipeline out of `_play` so both live playback and this feature synthesize identically.

- **The problem it solves:** `TTSTag` only carries the rendered `field_text`, not the source field name (Anki consumes that during template rendering). So the source field must be recovered by matching played text back to the note. `export.match_audio_field(note_fields, field_text, field_map)` requires an **exact, unique** match among the configured `save_audio_field_map` source fields — zero or multiple matches return `None` and nothing is written. This is what prevents one example-sentence field's audio from ever landing in another's audio field.
- **Matching gotcha (fixed 2026-07-01):** Anki hands the TTS tag already-HTML-stripped `field_text`, but the note's raw field value can still carry markup (e.g. a `<span class="c1">` highlight around the target word in sentence-mining note types like Migaku/Dekiru-style decks). `export._norm()` therefore strips HTML from the note field before comparing — and then discards whitespace entirely (not just collapses it), because Anki's own stripper doesn't necessarily insert a space at every inline-tag boundary the way `BeautifulSoup.get_text(" ")` does, so incidental spacing can differ between the two sides even after both are HTML-stripped. Since Japanese has no meaningful inter-word spacing, ignoring whitespace for matching is safe. Symptom when this was broken: the manual shortcut/editor-button save always worked (it writes straight to the known mapped field, no text matching involved) while auto-fill during normal review silently never fired for any field containing inline HTML — diagnosed via `user_files/log/local_tts.log`'s repeated "no unique field-map match" entries.
- **Auto-fill** (`player._maybe_auto_save_audio`, called from `_on_done` on the main thread after every successful play): matches, then writes only if the target audio field is currently empty (`export.fill_field(..., overwrite=False)`). Never overwrites a manual edit. Every branch — disabled, no field map, no reviewer card, no unique match, already filled, success — logs at DEBUG/INFO so a silent no-op is diagnosable from `user_files/log/local_tts.log` instead of just "nothing happened".
- **Manual save** — `addon._save_audio_for_note(note, card, on_success=None)` is the shared core: resolves a preset (`router.resolve_for_card` if `card` is given, else `router.resolve(deck_id=None, notetype_id=<from note>, lang=None)` — the Add-dialog case has no card yet), synthesizes every mapped field present via `player.synthesize_to_cache` in the background, then writes with `overwrite=True`. Three entry points share it:
  - `addon.save_audio_for_current_card` — Tools menu, uses `mw.reviewer.card`.
  - A `QShortcut` (not a `QAction` shortcut — see below) bound in `addon._rebind_save_audio_shortcut`, key sequence from `cfg.save_audio_shortcut`.
  - `addon._add_editor_button` / `_save_audio_from_editor` via `gui_hooks.editor_did_init_buttons` — a 🔊 button that works in the Browser, Add dialog, and the Reviewer's answer-side editor, calling `editor.loadNoteKeepingFocus()` on completion to refresh the webview.
- **Shortcut binding pitfall:** a `QAction`'s `.setShortcut()` only registers a `WindowShortcut`, which Anki's review webview (a separate native widget with its own keyboard focus) swallows before Qt's action dispatch ever sees the key — the action never fires while reviewing. Fix: bind a plain `QShortcut(seq, mw)` with `Qt.ShortcutContext.ApplicationShortcut` instead; that still fires regardless of which child widget has focus. The Tools-menu `QAction` is deliberately left without a shortcut (click-only); `_rebind_save_audio_shortcut` owns the actual keybinding and is called from both `install()` and `apply_config()` so editing the shortcut in Settings takes effect immediately.
- **Media write & format (fixed 2026-07-01):** `export.store_and_reference(col, cache_path, ffmpeg)` no longer reuses the cache's format as-is — it transcodes to MP3 via `ffmpeg` first (falls back to the raw cache bytes if `ffmpeg` is `None` or the transcode fails). This exists because iOS cannot decode Opus-in-Ogg at all — the live-playback cache's Opus files (`cache.py:_encode_opus`, `-f ogg`) use exactly that container, and only Opus-in-`.caf` (which nothing here produces) actually decodes on AnkiMobile. A synced Ogg-Opus file therefore played on desktop but silently failed on iPhone with no error anywhere. MP3 was chosen over CAF because it's unambiguously supported by every Anki client (desktop, AnkiWeb's browser `<audio>`, AnkiDroid, AnkiMobile) with no container/version caveats, at a negligible size cost for TTS speech (measured: ~64kbps MP3 vs. the cache's 32kbps Opus is roughly +6KB per ~4.5s clip, i.e. ~6MB extra per 1000 exported cards — trivial against AnkiWeb's media quota). Both callers (`player._maybe_auto_save_audio`, `addon._save_audio_for_note`) pass `self._addon.cache.ffmpeg` / `self.cache.ffmpeg` through. Reuses the cache's own content-hash stem as the desired media name (new `.mp3` extension on success, so re-saving identical source audio still dedups) and returns a `[sound:...]` tag.
- **Batch export** (Browser → Notes menu, `addon._batch_save_audio`): pure `export.plan_batch` / `run_batch` queue only blank audio fields and stop after 3 consecutive failures; synthesis and MP3 transcode run in the background, then one `CollectionOp` writes (single undo step). Export takes each field's language from the note type's `{{tts}}` tags (`export.tts_tag_langs`), for single-note save too.
- `export.py` has no hard `anki` import — `col`/`note` are used structurally so `match_audio_field`/`fill_field`/`store_and_reference` stay unit-testable with plain fakes (see `tests/test_export.py`).

---

## 7. Cleanup pipeline — exact spec

Fixed order, applied before regex rules:

1. **Strip HTML** — `BeautifulSoup(text, "html.parser").get_text(" ")` then collapse whitespace. Mirrors `awesometts/awesometts/text.py:STRIP_HTML`.
2. **Ruby tags** — `<ruby>本<rt>ほん</rt></ruby>` → either the base char or the reading, per preset flag `ruby_mode: base|reading`.
3. **Bracket readings** — `日々[ひび]` → either `日々` or `ひび`, per preset flag `bracket_mode: base|reading|strip_brackets_only`. Configurable bracket chars (`[]`, `()`, `{}`).
4. **Anki cloze braces** — `{{c1::日本語}}` → `日本語`; on the question side, the rendered `<span class="cloze">[...]</span>` form must also collapse to "blank" or be skipped. See `RE_CLOZE_BRACED` / `RE_CLOZE_RENDERED` in `awesometts/awesometts/text.py` for the regexes — reuse the patterns, not the module.
5. **Whitespace normalize** — collapse runs of whitespace to a single space, trim.

All five steps are pure functions; each takes `str` and returns `str`. Test them independently.

---

## 8. README improvements to fold in

When we touch `local_tts_for_anki_readme.md`, address these gaps (in rough priority):

1. **Resolve the tag-syntax ambiguity** (section 3 above). The README's `{{tts:Preset:Field}}` looks like Anki's built-in tag but isn't — clarify.
2. **State the Anki / Qt / Python version target** explicitly.
3. **Define "local AI provider"** — list concretely: VOICEVOX, Piper, Style-Bert-VITS2, Coqui XTTS, generic HTTP. Note that cloud providers are an explicit non-goal, not a "later".
4. **Cache** section should specify: location (`user_files/cache/`), key derivation (canonical-JSON-hash of preset + processed text), eviction policy (LRU + max size MB), and that it never touches `collection.media`.
5. **Failure behaviour** — what happens if the local engine is down? (Silent skip + log + one-time toast.) Spell this out.
6. **Threading model** — one sentence saying synthesis is async and the reviewer never blocks.
7. ~~**License** — pick one (AwesomeTTS is GPLv3; we're not derivative but if we lift any regex verbatim we should stay GPL-compatible).~~ **Done: MIT.** See `LICENSE`. Acknowledges AwesomeTTS as a design reference; no code lifted.
8. **MVP acceptance checklist** — turn the "MVP scope" bullets into testable criteria ("VOICEVOX preset plays a JA sentence within 2s on cache miss, <100ms on hit").
9. **Drop the cloud providers** from "Planned future providers" — they contradict the project thesis. Replace with local-friendly options (Style-Bert-VITS2, Bark, XTTS).
10. **Add a "Limitations"** section — e.g. AnkiMobile/AnkiWeb cannot run local engines, so this is desktop-only.

Don't rewrite the README unprompted — surface these as a diff when the user asks.

---

## 9. Working conventions

- **Use the AwesomeTTS source as a lookup, not a template.** When you need to know how Anki exposes a hook, grep `awesometts/awesometts/` first; then write our own minimal version.
- **No new files unless needed.** Prefer extending an existing module.
- **Tests:** pure modules (`text/`, `cache.py`, `presets.py`) get unit tests with `pytest`; Anki-integrated modules are smoke-tested manually until we have an Anki test harness.
- **No emojis in code or UI** unless the user explicitly asks.
- **No comments explaining what the code does** — only why, when non-obvious.
- **Docs follow features automatically.** Any user-visible change (new toggle, new setting, new behaviour, renamed control) must update `README.md` *and* `ANKIWEB.md` in the same commit as the code. Do not wait for the user to ask. The Settings guide section in both files is the canonical reference users read — if it doesn't mention a feature, the feature effectively doesn't exist. Internal refactors and pure bug fixes are exempt.

---

## 9b. Release & distribution

GitHub remote: `tzsikp/anki_local_tts` (over SSH alias `github.tzsikp`).

### CI

- `.github/workflows/ci.yml` — runs `uv run pytest -q` on every push to `main` and on PRs.
- `.github/workflows/release.yml` — fires on tags matching `v*`. Runs the test suite, then `scripts/build_addon.py`, then attaches `dist/local_tts.ankiaddon` to an auto-generated GitHub Release.

### Cutting a release

1. Bump `human_version` in `local_tts/manifest.json`.
2. Update `ANKIWEB.md` if the listing copy needs to change (e.g. "Current state" section, new requirements).
3. Commit, push.
4. `git tag -a vX.Y.Z -m "..."` and `git push origin vX.Y.Z`.
5. Wait for the Release workflow to attach the `.ankiaddon` to the release page.
6. **AnkiWeb is manual.** No API. Download the artifact from the GitHub release, log in to ankiweb.net, open **`https://ankiweb.net/shared/upload?id=1279936795`** (the listing page shows no edit button even when logged in; this direct link is the way in; `/shared/upload` without `id` is for a first publish), paste the contents of `ANKIWEB.md`'s description block, attach the file, submit. AnkiWeb assigns an immutable numeric ID on first upload; future uploads update the same listing.

### Versioning convention

- `human_version` in `manifest.json` is the source of truth users see in Tools → Add-ons.
- `ANKIWEB.md` does not embed the version inside its body — it's just the current listing copy. Version history lives in git.
- The `v*` git tag is what triggers CI. Always tag *after* committing the manifest bump.

---

## 10. Status

**End-to-end working in Anki against VOICEVOX, shipped on AnkiWeb (listing `1279936795`).** Last touched 2026-07-01.

What's done:
- Full package per §4 — `addon.py`, `config.py`, `presets.py`, `routing.py`, `cache.py`, `audio.py`, `player.py`, `export.py`, `_log.py`, `text/{cleanup,regex_rules,auto_marker,digit_kanji}.py`, `providers/{base,voicevox,voicevox_nemo}.py`, `gui/{settings,preset_editor}.py`.
- **Tabbed Settings dialog** (General / Providers / Presets / Rules / Routing / Audio export). Each tab is wrapped in a `QScrollArea` and the dialog is resizable down to `420×320`; initial size clamps to ~85% of available screen so the Save button never falls off small displays.
- **Digit → kanji conversion** (`text/digit_kanji.py`, `cfg.digits_to_kanji`, on by default). Rewrites ASCII/full-width digit runs to classical kanji before synthesis so VOICEVOX reads numbers as numbers, not digit-by-digit. Pure and idempotent, so it doesn't perturb cache keys for digit-free text; re-collapses CJK spaces afterward since a converted digit can newly neighbour one.
- **VOICEVOX Nemo** (`providers/voicevox_nemo.py`) registered as a sibling provider — a thin `VoicevoxProvider` subclass overriding `DEFAULT_ENDPOINT` to `:50121`. Same options schema, same synthesis pipeline; picked per-preset like any other provider.
- **Audio export** (`export.py`, §6c) — opt-in-via-field-mapping (empty by default) persistence of generated audio into `collection.media` + a note field, for AnkiMobile/AnkiDroid playback. Source-field text is matched to a *unique* configured field before any write, so cross-field leakage (e.g. one example-sentence's audio landing in another's audio field) can't happen. `cfg.auto_save_audio` (off by default) additionally gates auto-fill of empty fields during normal review; manual force-backfill is always reachable from the Tools menu, a configurable `ApplicationShortcut`-context `QShortcut` (`cfg.save_audio_shortcut`, default `Ctrl+Shift+O`), or a 🔊 editor-toolbar button (Browser/Add/review answer side) — regardless of the auto-save setting. Every branch of both paths logs to `user_files/log/local_tts.log`. Exported audio is transcoded to MP3 via `ffmpeg` since iOS can't decode the live-playback cache's Opus-in-Ogg files.
- **Cloud provider (opt-in): Gemini TTS** (`providers/gemini_tts.py` on `providers/http_speech.py`). Voices come from `GET /v1beta/voices` (paged, ~2150 voices; `display_name` is NOT unique across languages, so synthesis uses the unique `id`, e.g. `ja-jp-advisor-1`) with a static 30-voice fallback; free-tier quota measured at 10 requests/day for `gemini-3.8-flash-tts` (per model; sized for ~10 new cards/day, cache replays are free); the voice picker has a filter box and description tooltips. Digit-to-kanji now runs only for `ja`/unknown tag languages (`digit_kanji.applies_to_lang`); export paths pass the language read from the card templates. README/ANKIWEB have a free-tier quickstart. OpenAI was rejected: its speech models shut down 2027-01-06.
- **Cleanup + regex are global** on `Config`, edited under Settings → Rules. Presets may opt-in to override either via "Override global …" checkboxes. Per-preset `regex_rules == []` is treated as inherit at use site so legacy data doesn't silently suppress globals.
- **VOICEVOX merged-prosody pipeline** for marker-chunked text (`/accent_phrases` → set inter-chunk `pause_mora` → `/mora_data` → `/synthesis`). See §6 for why — fixes both digit parsing (`三・四 → 三四 → 三十四`) and intonation glitches at chunk joins that simple WAV concat caused.
- **`split_marker` + `split_pause_length` + `split_digits_auto`** on `Config`. Auto-mark uses `text/auto_marker.py` with `(?<=digit)、(?=digit)` (digits = half-width + full-width + 一二三四五六七八九十百千万) → marker, so users don't need to type the marker in cards for digit-comma-digit cases. Off by default.
- **Voice-defaults inheritance** (§6a). `Config.voice_defaults` (`speed`/`pitch`/`intonation`/`volume`) supplies global baselines; preset editor renders "Use global (X)" checkbox per inheritable option; `Preset.with_defaults()` resolves at synth time; effective options drive both fingerprint and provider call. `volume` is wired through as `volumeScale`.
- **Cache key extras**: `AudioCache.key(preset, text, extra="")` (§6b). Player folds `"split=<marker>|<length>"` in when the marker is present; everything else passes empty so legacy keys survive.
- **Narrow fingerprint:** `Preset.fingerprint()` covers only `provider + options` (effective). Cleanup, regex, name, and endpoint are out — editing them doesn't invalidate cached audio for unaffected text.
- **Opus cache** via ffmpeg subprocess; WAV fallback. macOS Homebrew probing because Anki's PATH excludes `/opt/homebrew/bin`.
- **Playback fix:** `_on_done` explicitly calls `av_player.insert_file(audio_file_path)` then `cb()`. Anki's default `TTSProcessPlayer._on_done` does not auto-enqueue.
- **Diagnostics:** rotating file logger at `user_files/log/local_tts.log`; throttled tooltips (once per session per error type) on provider failure.
- **130 passing tests** under `uv run pytest`. Pure modules only; GUI / Anki-integrated code smoke-tested manually.
- `scripts/dev_link.py` (symlink into `addons21/`), `scripts/build_addon.py` (produces `dist/local_tts-{version}.ankiaddon`).

Open follow-ups, in rough priority:
- **More providers.** Piper, Style-Bert-VITS2, generic HTTP. Add a file under `providers/`, register it in `ProviderRegistry.default()`. The two new `synthesize` kwargs (`split_marker`, `split_pause_length`) can be ignored if the engine has no chunk-pause control.
- **Preset-editor "Test synthesis" button** outside the new-preset flow (the voice picker already has one).
- **More "common rule" recipes** in the GUI (e.g. an "Add common rule…" button next to the regex table) — the digit-auto toggle is one such recipe baked-in; others may be worth promoting.