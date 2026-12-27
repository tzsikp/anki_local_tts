"""Top-level wiring for the Local TTS Anki add-on.

`LocalTTSAddon` is the composition root: it loads config, builds the
provider registry and cache, and registers our `TTSProcessPlayer` with
Anki's `av_player`. One instance is created at addon load time (see
`__init__.py`); everything else hangs off it.
"""

from __future__ import annotations

from ._log import configure as _configure_log, log
from .cache import AudioCache
from .config import Config
from .player import LocalTTSPlayer
from .providers import ProviderRegistry
from .routing import Router

MENU_ENTRY = "Local TTS settings…"


class LocalTTSAddon:
    """Owns the addon's singletons and wires them to Anki at install time."""

    def __init__(self) -> None:
        self.config = Config.load()
        _configure_log(self.config.addon_dir)
        log.info("addon init; addon_dir=%s cache_dir=%s presets=%d default=%r",
                 self.config.addon_dir, self.config.cache_dir,
                 len(self.config.presets), self.config.default_preset)
        self.providers = ProviderRegistry.default()
        self.cache = AudioCache(self.config.cache_dir, self.config.cache_max_mb,
                                ffmpeg_override=self.config.ffmpeg_path)
        self.router = Router(self.config)
        self.player: LocalTTSPlayer | None = None
        self._save_audio_shortcut = None

    def install(self) -> None:
        """Register our TTS player with Anki. Safe to call once per session."""
        from aqt import gui_hooks, mw
        from aqt.sound import av_player
        from aqt.utils import showWarning

        for msg in self.config.validation_errors():
            log.warning("config validation: %s", msg)
            showWarning(f"Local TTS: {msg}", title="Local TTS")

        self.player = LocalTTSPlayer(mw.taskman, self)
        av_player.players.append(self.player)
        log.info("registered TTSProcessPlayer with av_player")

        self._install_menu()
        self._rebind_save_audio_shortcut()
        gui_hooks.editor_did_init_buttons.append(self._add_editor_button)
        gui_hooks.browser_menus_did_init.append(self._add_browser_action)

    def _install_menu(self) -> None:
        from aqt import mw
        from aqt.qt import QAction, QMenu

        action = QAction(MENU_ENTRY, mw)
        action.triggered.connect(self.open_settings)
        mw.form.menuTools.addAction(action)

        self._routes_menu = QMenu("Local TTS · Routes", mw)
        self._routes_menu.aboutToShow.connect(self._rebuild_routes_menu)
        mw.form.menuTools.addMenu(self._routes_menu)

        # No key sequence set here — a QAction's shortcut only fires as a
        # WindowShortcut, which Anki's review webview (a separate native
        # widget) swallows before Qt's action dispatch ever sees the key.
        # The real keybinding is the ApplicationShortcut QShortcut set up
        # in `_rebind_save_audio_shortcut`; this action is click-only.
        save_audio_action = QAction("Local TTS: save audio for this card", mw)
        save_audio_action.triggered.connect(self.save_audio_for_current_card)
        mw.form.menuTools.addAction(save_audio_action)

    def _rebind_save_audio_shortcut(self) -> None:
        """(Re)bind the configurable save-audio hotkey. Uses an
        ApplicationShortcut-context QShortcut rather than a QAction
        shortcut so it still fires while the Reviewer's webview has
        keyboard focus. Called at install and whenever Settings saves a
        new key sequence."""
        from aqt import mw
        from aqt.qt import QKeySequence, QShortcut, Qt

        if self._save_audio_shortcut is not None:
            self._save_audio_shortcut.setEnabled(False)
            self._save_audio_shortcut.deleteLater()
            self._save_audio_shortcut = None

        seq = getattr(self.config, "save_audio_shortcut", "") or ""
        if not seq:
            log.info("save-audio shortcut disabled (empty)")
            return
        shortcut = QShortcut(QKeySequence(seq), mw)
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(self.save_audio_for_current_card)
        self._save_audio_shortcut = shortcut
        log.info("save-audio shortcut bound to %r", seq)

    def _add_editor_button(self, buttons: list, editor) -> None:
        """Editor toolbar button — works in the Browser, Add dialog, and
        the Reviewer's answer-side editor alike, unlike the Tools-menu
        entry which only knows about `mw.reviewer.card`."""
        button = editor.addButton(
            icon=None,
            cmd="local_tts_save_audio",
            func=self._save_audio_from_editor,
            tip="Local TTS: save audio for this note",
            label="🔊",
        )
        buttons.append(button)

    def _save_audio_from_editor(self, editor) -> None:
        from aqt import mw
        from aqt.utils import tooltip

        note = editor.note
        if note is None:
            tooltip("Local TTS: no note is open.", period=3000)
            return
        card = getattr(editor, "card", None)

        def on_success() -> None:
            mw.taskman.run_on_main(editor.loadNoteKeepingFocus)

        self._save_audio_for_note(note, card, on_success=on_success)

    def _rebuild_routes_menu(self) -> None:
        from aqt.qt import QAction

        menu = self._routes_menu
        menu.clear()

        cfg = self.config
        preset_names = [p.name for p in cfg.presets]
        if not preset_names:
            placeholder = QAction("(no presets — create one in Settings)", menu)
            placeholder.setEnabled(False)
            menu.addAction(placeholder)
            return

        default_sub = menu.addMenu("Default")
        self._fill_preset_choices(default_sub, preset_names, cfg.default_preset, self._set_default)

        deck_names = self._deck_id_to_name()
        notetype_names = self._notetype_id_to_name()

        def _section(title: str, entries: list[tuple[str, str]], setter):
            sub = menu.addMenu(title)
            if not entries:
                empty = sub.addAction("(none configured)")
                empty.setEnabled(False)
                return
            for key, current in entries:
                row = sub.addMenu(key)
                self._fill_preset_choices(row, preset_names, current,
                                          lambda name, k=key: setter(k, name))

        by_lang = sorted(cfg.routing.by_language.items())
        _section("By Language", by_lang,
                 lambda key, name: self._set_routing("by_language", key, name))

        by_nt = sorted(
            ((notetype_names.get(k, f"(id {k})"), v) for k, v in cfg.routing.by_notetype.items()),
            key=lambda kv: kv[0].lower(),
        )
        # Note: by_notetype dict keys are IDs, but submenu labels show names; map back on click.
        nt_name_to_id = {notetype_names.get(k, f"(id {k})"): k for k in cfg.routing.by_notetype}
        _section("By Note Type", by_nt,
                 lambda key, name: self._set_routing("by_notetype", nt_name_to_id[key], name))

        by_deck = sorted(
            ((deck_names.get(k, f"(id {k})"), v) for k, v in cfg.routing.by_deck.items()),
            key=lambda kv: kv[0].lower(),
        )
        deck_name_to_id = {deck_names.get(k, f"(id {k})"): k for k in cfg.routing.by_deck}
        _section("By Deck", by_deck,
                 lambda key, name: self._set_routing("by_deck", deck_name_to_id[key], name))

    def _fill_preset_choices(self, submenu, names: list[str], current: str, handler) -> None:
        from aqt.qt import QActionGroup
        group = QActionGroup(submenu)
        group.setExclusive(True)
        for name in names:
            action = submenu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == current)
            group.addAction(action)
            action.triggered.connect(lambda _checked=False, n=name: handler(n))

    def _deck_id_to_name(self) -> dict[str, str]:
        try:
            from aqt import mw
            return {str(d.id): d.name for d in mw.col.decks.all_names_and_ids()}
        except Exception:
            return {}

    def _notetype_id_to_name(self) -> dict[str, str]:
        try:
            from aqt import mw
            return {str(n.id): n.name for n in mw.col.models.all_names_and_ids()}
        except Exception:
            return {}

    def _set_default(self, name: str) -> None:
        self.config.default_preset = name
        self._persist_quick_switch(f"default → {name}")

    def _set_routing(self, table: str, key: str, name: str) -> None:
        getattr(self.config.routing, table)[key] = name
        self._persist_quick_switch(f"routing.{table}[{key}] → {name}")

    def _persist_quick_switch(self, summary: str) -> None:
        self.config.save()
        self.router = Router(self.config)
        if self.player is not None:
            self.player.reset_notifications()
        log.info("quick switch: %s", summary)
        try:
            from aqt import mw
            from aqt.utils import tooltip
            mw.taskman.run_on_main(lambda: tooltip(f"Local TTS: {summary}", period=3000))
        except Exception:
            pass

    def open_settings(self) -> None:
        from .gui import open_settings
        open_settings(self)

    def save_audio_for_current_card(self) -> None:
        """Manual export path (Tools menu / configurable shortcut). Resolves
        the current review card and delegates to `_save_audio_for_note`."""
        from aqt import mw
        from aqt.utils import tooltip

        if mw.state != "review" or not mw.reviewer or not mw.reviewer.card:
            log.info("save audio: not in review or no current card (state=%r)", mw.state)
            tooltip("Local TTS: open a card in Review to save its audio.", period=3000)
            return
        card = mw.reviewer.card
        self._save_audio_for_note(card.note(), card)

    def _save_audio_for_note(self, note, card, *, on_success=None) -> None:
        """Synthesizes and stores audio for every `save_audio_field_map`
        source field present on `note`, overwriting its mapped audio
        field. Shared by the Tools-menu/shortcut path (has a `card`, so
        deck/notetype routing applies) and the editor-button path (`card`
        may be None, e.g. in the Add dialog — falls back to notetype-only
        routing). One call preps the whole note for mobile, unlike the
        auto-fill in `player._maybe_auto_save_audio` which only fills
        empty fields as you review. Runs synthesis off the main thread."""
        from aqt import mw
        from aqt.utils import tooltip

        from .export import validate_field_map

        notetype = note.note_type()
        notetype_id = notetype["id"] if notetype else None
        notetype_name = notetype["name"] if notetype else str(notetype_id)
        field_map = (getattr(self.config, "save_audio_field_map", {}) or {}).get(
            str(notetype_id), {})
        if not field_map:
            log.info("save audio: no field mapping configured for notetype %r", notetype_name)
            tooltip(f"Local TTS: no audio field mapping configured for note type "
                    f"\"{notetype_name}\" (Settings → Audio export).", period=4000)
            return
        if self.player is None:
            log.warning("save audio: player not initialized")
            return

        note_keys = set(note.keys())
        problems = validate_field_map(field_map, note_keys)
        if problems:
            log.warning("save audio: field-map problems for notetype %r: %s",
                        notetype_name, problems)
            tooltip(f"Local TTS: audio-export mapping for \"{notetype_name}\" has a "
                    f"misconfigured field — {'; '.join(problems)}. "
                    "Check Settings → Audio export.", period=6000)
            return

        targeted = [(src, dst) for src, dst in field_map.items() if note[src].strip()]
        if not targeted:
            log.info("save audio: no mapped fields with text on this note "
                      "(notetype=%r, map=%s)", notetype_name, field_map)
            tooltip("Local TTS: no mapped fields with text on this card.", period=3000)
            return

        langs = self._tag_langs(notetype)
        jobs = []
        for src, dst in targeted:
            lang = langs.get(src)
            preset = self._preset_for_export(card, notetype_id, lang)
            if preset is not None:
                jobs.append((src, dst, preset, lang))
        if not jobs:
            log.warning("save audio: no preset resolved (card=%s)", card is not None)
            tooltip("Local TTS: no preset resolved — check routing/default preset.", period=4000)
            return
        log.info("save audio: synthesizing %d field(s): %s", len(jobs),
                 [(dst, p.name) for _src, dst, p, _lang in jobs])
        player = self.player

        def task() -> list[tuple[str, object]]:
            return [(dst, player.synthesize_to_cache(note[src], preset, lang))
                    for src, dst, preset, lang in jobs]

        def on_done(fut) -> None:
            from .export import fill_field, store_and_reference

            try:
                results = fut.result()
            except Exception as exc:
                log.error("save audio for note failed: %s", exc)
                tooltip(f"Local TTS: save failed — {exc}", period=5000)
                return
            wrote = 0
            for dst, cached in results:
                if cached is None:
                    continue
                sound_tag = store_and_reference(mw.col, cached, self.cache.ffmpeg)
                if fill_field(note, dst, sound_tag, overwrite=True):
                    wrote += 1
            if wrote:
                mw.col.update_note(note)
            log.info("save audio: wrote %d field(s)", wrote)
            tooltip(f"Local TTS: saved audio for {wrote} field(s).", period=3000)
            if on_success is not None:
                on_success()

        mw.taskman.run_in_background(task, on_done)

    @staticmethod
    def _tag_langs(notetype) -> dict[str, str]:
        from .export import tts_tag_langs

        return tts_tag_langs(
            t.get(side, "")
            for t in ((notetype or {}).get("tmpls") or [])
            for side in ("qfmt", "afmt"))

    def _preset_for_export(self, card, notetype_id, lang):
        if card is not None:
            return self.router.resolve_for_card(card, lang)
        return self.router.resolve(deck_id=None, notetype_id=notetype_id, lang=lang)

    def _add_browser_action(self, browser) -> None:
        from aqt.qt import QAction

        action = QAction("Local TTS: save audio for selected notes", browser)
        # The open editor may hold unsaved text; flush it first so the batch
        # reads it and doesn't get overwritten by it afterwards.
        action.triggered.connect(
            lambda _=False: browser.editor.call_after_note_saved(
                lambda: self._batch_save_audio(browser)))
        browser.form.menu_Notes.addAction(action)

    def _batch_save_audio(self, browser) -> None:
        from aqt import mw
        from aqt.utils import askUser, showInfo, tooltip

        from .export import field_map_for_notetype, plan_batch, prepare_media, run_batch

        if self.player is None:
            log.warning("batch save: player not initialized")
            return
        note_ids = browser.selected_notes()
        if not note_ids:
            tooltip("Local TTS: no notes selected.", period=3000, parent=browser)
            return

        mappings = getattr(self.config, "save_audio_field_map", {}) or {}
        langs_by_notetype: dict[object, dict[str, str]] = {}

        def lang_for(note, src):
            if note.mid not in langs_by_notetype:
                langs_by_notetype[note.mid] = self._tag_langs(note.note_type())
            return langs_by_notetype[note.mid].get(src)

        def preset_for(note, lang):
            cards = note.cards()
            return self._preset_for_export(cards[0] if cards else None, note.mid, lang)

        plan = plan_batch(
            (mw.col.get_note(nid) for nid in note_ids),
            lambda note: field_map_for_notetype(mappings, note.mid),
            preset_for, lang_for)

        summary = [f"{len(note_ids)} note(s) selected.",
                   f"Audio to generate: {len(plan.jobs)} field(s)."]
        for count, label in (
                (plan.filled, "audio field(s) already filled, skipped"),
                (plan.unmapped_notes, "note(s) without a field mapping (Settings → Audio export)"),
                (plan.misconfigured_notes, "note(s) with a mapping to a missing field"),
                (plan.no_preset, "field(s) with no preset (check routing)")):
            if count:
                summary.append(f"{count} {label}.")
        if not plan.jobs:
            showInfo("\n".join(summary), parent=browser, title="Local TTS")
            return
        presets = sorted({job.preset.name for job in plan.jobs})
        summary.append(f"\nPreset(s): {', '.join(presets)}")
        summary.append("Cloud presets send the text to the provider and use your quota.")
        if not askUser("\n".join(summary) + "\n\nContinue?", parent=browser,
                       title="Local TTS"):
            return

        player = self.player
        ffmpeg = self.cache.ffmpeg
        total = len(plan.jobs)
        mw.progress.start(max=total, label=f"Local TTS: 0 / {total}",
                          parent=browser, immediate=True)

        def on_progress(done: int, count: int) -> None:
            mw.taskman.run_on_main(lambda: mw.progress.update(
                label=f"Local TTS: {done} / {count}", value=done, max=count))

        def synth(job):
            cached = player.synthesize_to_cache(
                job.text, job.preset, job.lang, raise_errors=True)
            return None if cached is None else prepare_media(cached, ffmpeg)

        def task():
            return run_batch(plan.jobs, synth, mw.progress.want_cancel, on_progress)

        def on_done(fut) -> None:
            mw.progress.finish()
            try:
                result = fut.result()
            except Exception as exc:
                log.error("batch save failed: %s", exc)
                showInfo(f"Local TTS: batch export failed — {exc}", parent=browser)
                return
            self._write_batch(browser, result)

        mw.taskman.run_in_background(task, on_done)

    def _write_batch(self, browser, result) -> None:
        from aqt.operations import CollectionOp
        from aqt.utils import showInfo

        from .export import fill_field, is_blank_field, write_media

        written: list[int] = []

        def op(col):
            notes = {}
            for job, (name, data) in result.done:
                note = notes.get(job.note_id) or col.get_note(job.note_id)
                if not is_blank_field(note[job.audio_field]):
                    continue
                fill_field(note, job.audio_field, write_media(col, name, data), overwrite=True)
                notes[job.note_id] = note
                written.append(job.note_id)
            return col.update_notes(list(notes.values()))

        def report(_changes) -> None:
            lines = [f"Saved audio for {len(written)} field(s)."]
            if result.empty:
                lines.append(f"{result.empty} field(s) had no speakable text.")
            if result.failed:
                lines.append(f"{result.failed} failed. First error: {result.first_error}")
            if result.stopped == "failures":
                lines.append("Stopped after repeated failures.")
            elif result.stopped == "cancelled":
                lines.append("Cancelled.")
            if result.not_attempted:
                lines.append(f"{result.not_attempted} not attempted. "
                             "Run again to continue; filled fields are skipped.")
            log.info("batch save: %s", " ".join(lines))
            showInfo("\n".join(lines), parent=browser, title="Local TTS")

        CollectionOp(parent=browser, op=op).success(report).run_in_background()

    def apply_config(self, new_cfg: Config) -> None:
        """Replace the running config and rebuild dependent state.

        Called by the settings dialog after Save. Writes config.json,
        rebuilds the cache (which re-checks ffmpeg) and the router, so
        the next playback uses the new config without an Anki restart.
        """
        new_cfg.save()
        self.config = new_cfg
        self.cache = AudioCache(new_cfg.cache_dir, new_cfg.cache_max_mb,
                                ffmpeg_override=new_cfg.ffmpeg_path)
        self.router = Router(new_cfg)
        if self.player is not None:
            self.player.reset_notifications()
        self._rebind_save_audio_shortcut()
        log.info("config reloaded; presets=%d default=%r",
                 len(new_cfg.presets), new_cfg.default_preset)
