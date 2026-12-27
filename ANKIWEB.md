# AnkiWeb listing

Live listing: https://ankiweb.net/shared/info/1279936795

The text below is the source-of-truth for the AnkiWeb shared-addons listing.
Update it whenever the listing should change, commit, and paste into the
AnkiWeb "Upload new version" form alongside the matching `.ankiaddon`.

The `human_version` field in `manifest.json` should match the version
referenced here (or be one ahead while preparing the next release).

---

## Title

> Local TTS for Japanese (VOICEVOX)

## Tags

> tts japanese voicevox local audio

## Support page

> https://github.com/tzsikp/anki_local_tts/issues

## Supported Anki versions

Tested against Anki 25.09.x (Qt 6 / PyQt 6). At upload time AnkiWeb
uses a single "branch" with a min/max version range, displayed on the
listing as `MIN-MAX+` (the `+` auto-appears when max has no hard cap).

- **Min ("Supports from"):** `2.1.66` — Qt6 era, the first Anki release
  series with PyQt6 and Python 3.13. Anything before that is missing
  APIs we rely on.
- **Max ("Supports to"):** the latest Anki version verified working
  (e.g. `25.09.4`). Enter **without** a `-` prefix so AnkiWeb keeps
  serving the addon on newer Ankis — the `+` indicator is added in the
  display automatically.
- **Only add the `-` prefix to max** when a specific future Anki release
  breaks us and we want to stop installs on that version and beyond.

Bump the max number whenever we test on a newer Anki release. The min
should only move up when we actually start relying on a newer aqt API.

## Description

```markdown
Synthesize Japanese TTS audio **at review time** through a **local VOICEVOX server** — no per-character fees, no pre-generated media files. An optional, opt-in cloud voice (Gemini TTS) covers English decks.

## Why
Cloud TTS handles Japanese poorly, and the good engines (ElevenLabs, OpenAI, Azure...) charge per character. Existing Anki TTS add-ons also bake the voice choice into card templates, which makes switching presets painful. Local TTS lets you:

- Run [VOICEVOX](https://voicevox.hiroshiba.jp/) (free, local, dramatically better Japanese quality)
- Pick voices via a live "Pick voice from server" dialog with a built-in test play
- Route presets centrally: per-deck, per-note-type, or per-language, edited from one dialog — no template re-saves
- Global cleanup + regex rules in a dedicated Rules tab, with optional per-preset overrides
- Cache synthesized audio (Opus, ~12× smaller than WAV) keyed only by provider+options+processed text, so tweaking rules doesn't reinvalidate everything; never touches `collection.media`
- Use Anki's built-in `{{tts ja_JP voices=LocalTTS:Field}}` tag — no custom template syntax

## Requirements
- Anki 24.x or newer (desktop only — local engines can't run on AnkiMobile / AnkiWeb)
- A running VOICEVOX server. Quickest setup:
  ```
  docker run --rm -p 50021:50021 voicevox/voicevox_engine:cpu-latest
  ```
  See [voicevox.hiroshiba.jp](https://voicevox.hiroshiba.jp/) for native Mac / Windows installers.
- Optional: ffmpeg on PATH for Opus cache compression (falls back to WAV).

## Quick start
1. Start VOICEVOX.
2. Install this addon, restart Anki.
3. Tools → Local TTS settings… → confirm the endpoint matches your VOICEVOX URL.
4. In your card template, add `{{tts ja_JP voices=LocalTTS:Expression}}` (replace `Expression` with the actual field name holding Japanese text).
5. Review a card — cache miss ~1–2s, cache hit instant.

**No local engine? Try the Gemini free tier instead:** get a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (Google account, *Create API key*), paste it under Tools → Local TTS settings → Providers → Gemini TTS, make a preset with provider *Gemini TTS (cloud)* (pick a voice and press Play to hear it), and set it as the default preset or route a language to it. Notes: the 3.8 TTS models are free of charge with a daily quota of 10 requests per model (measured for `gemini-3.8-flash-tts`) — enough for about 10 new cards a day, since each new sentence/field costs one request and cached replays and reviews cost nothing (cards with several spoken fields use one request each; a new device or cleared cache regenerates); switch the preset model to `gemini-3.8-flash-lite-tts` or enable billing for more; **card text is sent to Google, and on the free tier it may be used to improve their products and read by reviewers** (paid usage is excluded); free-tier availability depends on region — see Google's [Gemini API terms](https://ai.google.dev/gemini-api/terms); the key is stored unencrypted in the local add-on config.

## Settings guide

All settings live under **Tools → Local TTS settings…**. Save applies on next playback — no restart.

**General**
- *Enable Local TTS* — master switch.
- *Default preset* — used when no per-deck / per-notetype / per-language rule matches.
- *ffmpeg path* — leave blank to auto-detect on PATH and common install locations. Without ffmpeg the cache falls back to WAV (~12× larger).
- *Cache size limit* — disk budget for synthesized audio; LRU-evicted when full.
- *Clear cache now* — delete every cached file.

**Providers**
- *VOICEVOX* endpoint (default `http://localhost:50021`) — shared across every preset that uses regular VOICEVOX. Change once when you move the server.
- *VOICEVOX Nemo* endpoint (default `http://localhost:50121`) — the [Nemo engine](https://github.com/VOICEVOX/voicevox_nemo_engine) is a sibling project with character-less, neutral voices aimed at business / educational TTS. Same HTTP API, runs as its own binary on a different port. Boot both engines if you want regular voices on some cards and Nemo voices on others; routing decides which preset plays where.
- *Gemini TTS (cloud, optional)* — API key (masked; or set `GEMINI_API_KEY`), endpoint, timeout. For English cards. **Card text is sent to Google**, billed per token (free tier available); the key is stored in plain text in the local add-on config. Preset options: model, voice (the picker loads Google's live catalog of ~2,000 voices with gender / pitch / persona and a filter box, e.g. `ja-JP`; falls back to 30 documented voices offline), and a free-text *style* prompt (there is no speed setting). Language is auto-detected; route English decks with *Routing → By language → en*.

**Presets**
A preset is provider + voice ID + per-voice options.
- *Pick voice from server…* (new-preset only) — live-queries VOICEVOX with a built-in test play.
- Speed / pitch / intonation / volume — each has a "Use global" checkbox; tick off to pin a preset-specific value, leave on to inherit from Voice defaults.
- Optional checkboxes to override the global cleanup or regex rules with a per-preset block.

**Rules** (global, every preset inherits unless overridden)
- *Cleanup* — ruby mode (base / reading), bracket-reading mode (base / reading / keep both), bracket pairs, and a toggle for collapsing furigana-add-on space artifacts. Always-on: HTML strip, Anki cloze braces, whitespace normalize.
- *Numbers* — *Read numbers as words* (on by default). Rewrites ASCII / full-width digit runs to classical kanji before synthesis (`1990` → `千九百九十`, `7月` → `七月`), so VOICEVOX reads numbers as numbers instead of digit-by-digit ("nana tsuki" → "shichi-gatsu"). Off → digits are sent verbatim. Applies only to Japanese (`ja_JP`) tags, so English tags keep their digits.
- *Regex rules* — ordered pattern → replacement substitutions applied after cleanup. Validate button compiles every pattern and reports errors. Broken patterns are skipped at runtime, never crash playback.
- *Split marker* — insert this character (default `・`) in card text where you want a short pause instead of VOICEVOX's default ~0.15s comma pause. Pause length is configurable (0 = no audible gap). VOICEVOX renders digits on either side as separate numbers (e.g. `三・四倍` reads "san, yon-bai", not "sanjuuyon-bai") and prosody flows continuously across the join. Optional *Auto-mark digit-、-digit pauses* checkbox rewrites every `、` between two digits (half-width / full-width / CJK) to the marker, so you don't have to type it in cards. Commas in non-digit contexts (`三月、四月`, `日本、英語`) are untouched.
- *Voice defaults* — global baseline for speed / pitch / intonation / volume. Each preset inherits unless it pins its own value.

**Routing**
Decides which preset plays when a TTS tag fires. First match wins:
1. By deck → preset
2. By note type → preset
3. By language → preset (uses the language root, e.g. `ja` for `ja_JP`)
4. Default preset (set under General)

A quick switcher at **Tools → Local TTS · Routes** lets you change the default / per-language / per-deck preset without opening Settings.

**Audio export** (opt-in via field mapping)
Persists generated audio into a note field so it plays on AnkiMobile / AnkiDroid, which can't run a local engine — the one sanctioned exception to "never touches `collection.media`". Exported audio is transcoded to MP3 (needs `ffmpeg`) rather than reused from the cache as-is, because iOS cannot decode the cache's Opus-in-Ogg files at all — MP3 is guaranteed to play on every Anki client. Configure a *source field → audio field* mapping — that's all "Save audio for this card" (Tools menu, a configurable shortcut, default `Ctrl+Shift+O`/Cmd+Shift+O on macOS, or a 🔊 editor-toolbar button) needs to synthesize every mapped field on the current note and overwrite, for backfilling cards already reviewed. To fill a whole deck at once, select the notes in the Browser and run *Notes → Local TTS: save audio for selected notes*: it fills only empty audio fields, shows progress with cancel, stops after 3 failures in a row, and one Undo reverts the run. A separate "automatically save while reviewing" checkbox (off by default) additionally matches the just-played field's text against exactly one source field and writes to it only if still empty, so e.g. a second example-sentence field's audio can never land in the first one's audio field and existing edits are never clobbered. To avoid double playback on desktop, wrap the live tag in a conditional: `{{^Field_audio}}{{tts ja_JP voices=LocalTTS:Field}}{{/Field_audio}}{{Field_audio}}`. Every step logs to `user_files/log/local_tts.log` for troubleshooting.

## Current state
**VOICEVOX and VOICEVOX Nemo are the local engines, plus an optional cloud adapter (Gemini TTS) for English.** The architecture is provider-agnostic (Piper / Style-Bert-VITS2 / generic HTTP designed to slot in). Heavily vibe-coded.

**No maintenance guarantees.** I built this for myself. PRs welcome — see the GitHub repo.

## Source / contributing
https://github.com/tzsikp/anki_local_tts

MIT licensed.
```
