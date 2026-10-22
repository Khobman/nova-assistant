"""Settings: one window, a list of sections on the left, plain-language controls on the right.

Every change here is something YOU chose inside Nova, so it applies straight away. (Security-relevant settings -
accounts, AI address, safety limits - still go through the same approval record as before.)
"""
from __future__ import annotations
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .. import chrome_profiles
from ..voice import models as voice_models
from ..voice.tts import VOICES
from . import theme as T
from .widgets import Toggle

SECTIONS = ["Voice", "Listening", "Screen", "AI brain", "Reminders", "Memory", "Accounts", "Weather",
            "Nova's browser", "Startup", "Updates"]
VISION_MODELS = [("qwen3-vl:4b-instruct", "Quick", "3.3 GB, good for errors, pages and text"),
                 ("qwen3-vl:8b-instruct", "Sharper", "6.1 GB, better with small text and charts, a bit slower")]
AI_MODELS = [("qwen2.5:3b", "8 GB RAM", "Fastest, simplest"),
             ("qwen2.5:7b", "16 GB RAM or a gaming GPU", "Recommended"),
             ("qwen2.5:14b", "32 GB RAM or a big GPU", "Smartest, slower")]


def v_auto(brain) -> bool:
    return brain.cfg["voice"].get("microphone", "auto") == "auto"


class SettingsWindow(ctk.CTkToplevel):
    def __init__(self, app, section: str = "Voice"):
        super().__init__(app)
        self.app, self.brain = app, app.brain
        self.title("Nova settings")
        self.geometry("940x660")
        self.minsize(760, 520)
        self.configure(fg_color=T.NIGHT)
        self.transient(app)
        self._pages: dict[str, ctk.CTkScrollableFrame] = {}
        self._nav: dict[str, ctk.CTkButton] = {}
        self._jobs: list[threading.Event] = []

        nav = ctk.CTkFrame(self, fg_color=T.PANEL, corner_radius=0, width=200)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        ctk.CTkLabel(nav, text="Settings", font=(T.DISPLAY, 20, "bold"), text_color=T.TEXT, anchor="w"
                     ).pack(fill="x", padx=20, pady=(20, 14))
        for name in SECTIONS:
            b = ctk.CTkButton(nav, text=name, anchor="w", height=36, corner_radius=10, fg_color="transparent",
                              hover_color=T.CARD, text_color=T.MUTED, font=(T.FONT, 13),
                              command=lambda n=name: self.show(n))
            b.pack(fill="x", padx=10, pady=1)
            self._nav[name] = b
        self.body = ctk.CTkFrame(self, fg_color=T.NIGHT, corner_radius=0)
        self.body.pack(side="left", fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.show(section if section in SECTIONS else "Voice")
        self.after(120, self.lift)

    def close(self):
        for ev in self._jobs:
            ev.set()
        self._stop_meter()
        self.destroy()

    # ------------------------------------------------------------ navigation
    def show(self, name: str):
        for n, b in self._nav.items():
            b.configure(fg_color=T.CARD if n == name else "transparent", text_color=T.TEXT if n == name else T.MUTED)
        for p in self._pages.values():
            p.pack_forget()
        if name != "Listening":
            self._stop_meter()
        if name not in self._pages or name in ("Reminders", "Memory", "Updates", "Listening"):
            if name in self._pages:
                self._pages[name].destroy()
            page = ctk.CTkScrollableFrame(self.body, fg_color=T.NIGHT, scrollbar_button_color=T.CARD)
            getattr(self, "_page_" + name.lower().replace(" ", "_").replace("'", ""))(page)
            self._pages[name] = page
        self._pages[name].pack(fill="both", expand=True, padx=8, pady=8)

    # ------------------------------------------------------------ building blocks
    def _title(self, f, text, sub=None):
        ctk.CTkLabel(f, text=text, font=(T.DISPLAY, 22, "bold"), text_color=T.TEXT, anchor="w"
                     ).pack(fill="x", padx=18, pady=(12, 0))
        if sub:
            ctk.CTkLabel(f, text=sub, font=(T.FONT, 13), text_color=T.MUTED, anchor="w", justify="left",
                         wraplength=640).pack(fill="x", padx=18, pady=(4, 6))

    def _group(self, f, heading=None):
        if heading:
            ctk.CTkLabel(f, text=heading, font=(T.FONT, 14, "bold"), text_color=T.TEXT, anchor="w"
                         ).pack(fill="x", padx=18, pady=(16, 6))
        box = ctk.CTkFrame(f, fg_color=T.PANEL, corner_radius=14)
        box.pack(fill="x", padx=14, pady=(0, 4))
        return box

    def _status(self, parent, text="", ok=None):
        lbl = ctk.CTkLabel(parent, text=text, anchor="w", justify="left", wraplength=600, font=(T.FONT, 13),
                           text_color=T.OK if ok else T.WARN if ok is False else T.MUTED)
        lbl.pack(fill="x", padx=16, pady=(12, 4))
        return lbl

    @staticmethod
    def _set_status(lbl, text, ok=None):
        try:
            lbl.configure(text=text, text_color=T.OK if ok else T.WARN if ok is False else T.MUTED)
        except tk.TclError:
            pass

    def _button(self, parent, text, command, primary=True, width=150):
        b = ctk.CTkButton(parent, text=text, width=width, height=34, corner_radius=17, command=command,
                          fg_color=T.GOLD if primary else "transparent", hover_color=T.GOLD_HOVER if primary else T.CARD,
                          text_color=T.GOLD_INK if primary else T.TEXT, border_width=0 if primary else 1,
                          border_color=T.LINE, font=(T.FONT, 13, "bold" if primary else "normal"))
        return b

    def _pref(self, section, key, value):
        try:
            self.brain.save_pref(section, key, value)
        except Exception as e:
            messagebox.showerror("Nova", f"Couldn't save that ({e}).", parent=self)

    def _ui(self, fn):
        """Run fn on the window thread, if this window still exists."""
        def go():
            try:
                if self.winfo_exists():
                    fn()
            except tk.TclError:
                pass
        self.app.after(0, go)

    # ================================================================ Voice
    def _page_voice(self, f):
        v = self.brain.cfg["voice"]
        self._title(f, "Voice", "How Nova sounds. The natural voice runs on your PC - no internet needed once it's "
                    "downloaded.")
        box = self._group(f)
        self.tts_status = self._status(box)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))
        self.tts_bar = ctk.CTkProgressBar(box, progress_color=T.GOLD, fg_color=T.CARD)
        self.tts_btn = self._button(row, f"Download natural voice ({voice_models.KOKORO_MB} MB)", self._download_tts,
                                    width=250)
        self.tts_btn.pack(side="left")
        self.engine = ctk.CTkSegmentedButton(row, values=["Natural", "Windows"], command=self._set_engine,
                                             selected_color=T.CARD_HOVER, selected_hover_color=T.CARD_HOVER,
                                             unselected_color=T.PANEL, fg_color=T.PANEL, font=(T.FONT, 12))
        self.engine.set("Natural" if v.get("engine", "natural") == "natural" else "Windows")
        self.engine.pack(side="right")
        self._refresh_tts()

        ctk.CTkLabel(f, text="Pick a voice", font=(T.FONT, 14, "bold"), text_color=T.TEXT, anchor="w"
                     ).pack(fill="x", padx=18, pady=(16, 6))
        grid = ctk.CTkFrame(f, fg_color="transparent")
        grid.pack(fill="x", padx=12)
        self.voice_cards = {}
        for i, (key, (_vid, name, desc)) in enumerate(VOICES.items()):
            card = ctk.CTkFrame(grid, fg_color=T.PANEL, corner_radius=14, border_width=1, border_color=T.PANEL)
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=4, pady=4)
            grid.grid_columnconfigure(i % 2, weight=1)
            ctk.CTkLabel(card, text=name, font=(T.DISPLAY, 16, "bold"), text_color=T.TEXT, anchor="w"
                         ).pack(fill="x", padx=14, pady=(10, 0))
            ctk.CTkLabel(card, text=desc, font=(T.FONT, 12), text_color=T.MUTED, anchor="w").pack(fill="x", padx=14)
            r = ctk.CTkFrame(card, fg_color="transparent")
            r.pack(fill="x", padx=10, pady=(6, 10))
            ctk.CTkButton(r, text="▶  Listen", width=86, height=28, corner_radius=14, fg_color="transparent",
                          border_width=1, border_color=T.LINE, hover_color=T.CARD, text_color=T.TEXT,
                          font=(T.FONT, 12), command=lambda k=key: self._preview(k)).pack(side="left")
            use = ctk.CTkButton(r, text="Use", width=64, height=28, corner_radius=14, fg_color=T.CARD,
                                hover_color=T.CARD_HOVER, text_color=T.TEXT, font=(T.FONT, 12),
                                command=lambda k=key: self._pick_voice(k))
            use.pack(side="right")
            self.voice_cards[key] = (card, use)
        self._mark_voice(v.get("voice", "george"))

        box2 = self._group(f, "Speed")
        r = ctk.CTkFrame(box2, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=12)
        self.speed_lbl = ctk.CTkLabel(r, text=f"{v.get('speed', 100)}%", width=52, font=(T.NUM, 14), text_color=T.GOLD)
        self.speed_lbl.pack(side="right")
        sl = ctk.CTkSlider(r, from_=70, to=140, number_of_steps=14, progress_color=T.GOLD, button_color=T.GOLD,
                           button_hover_color=T.GOLD_HOVER, command=lambda x: self.speed_lbl.configure(text=f"{int(x)}%"))
        sl.set(v.get("speed", 100))
        sl.pack(side="left", fill="x", expand=True)
        sl.bind("<ButtonRelease-1>", lambda e: self._set_speed(int(sl.get())))
        box3 = self._group(f)
        Toggle(box3, "Speak replies", "Nova reads its answers aloud. You can also flip this at the top of the window.",
               self.app.voice_on.get(), self._set_speak).pack(fill="x", padx=16, pady=12)

    def _refresh_tts(self):
        data = self.brain.data_path
        if voice_models.kokoro_installed(data):
            sp = self.app.speaker
            using = getattr(sp, "neural", False)
            err = getattr(sp, "error", None)
            text = "Natural voice installed" + (" and in use." if using else
                                                 (f" - {err}" if err else " (choose Natural to use it)."))
            self._set_status(self.tts_status, text, True if using or not err else False)
            self.tts_btn.pack_forget()
        else:
            self._set_status(self.tts_status, "Using the built-in Windows voice. Download the natural voice for a "
                             "much more human sound.", None)

    def _download_tts(self):
        self.tts_btn.configure(state="disabled", text="Downloading…")
        self.tts_bar.pack(fill="x", padx=16, pady=(0, 12))
        self.tts_bar.set(0)
        cancel = threading.Event()
        self._jobs.append(cancel)

        def work():
            try:
                voice_models.download_kokoro(self.brain.data_path,
                                             lambda fr: self._ui(lambda: (self.tts_bar.set(fr), self.tts_btn.configure(
                                                 text=f"Downloading… {int(fr * 100)}%"))), cancel)
                err = None
            except RuntimeError as e:
                err = str(e)
            self._ui(lambda: self._tts_done(err))
        threading.Thread(target=work, daemon=True).start()

    def _tts_done(self, err):
        self.tts_bar.pack_forget()
        if err:
            self._set_status(self.tts_status, err, False)
            self.tts_btn.configure(state="normal", text="Try again")
            return
        self._pref("voice", "engine", "natural")
        self.engine.set("Natural")
        self.app.rebuild_speaker(announce=True)
        self.after(1500, self._refresh_tts)

    def _set_engine(self, value):
        self._pref("voice", "engine", "natural" if value == "Natural" else "windows")
        self.app.rebuild_speaker()
        self.after(800, self._refresh_tts)

    def _mark_voice(self, key):
        for k, (card, use) in self.voice_cards.items():
            on = k == key
            card.configure(border_color=T.GOLD if on else T.PANEL, fg_color=T.GOLD_SOFT if on else T.PANEL)
            use.configure(text="In use" if on else "Use", fg_color=T.GOLD if on else T.CARD,
                          text_color=T.GOLD_INK if on else T.TEXT, hover_color=T.GOLD_HOVER if on else T.CARD_HOVER)

    def _preview(self, key):
        sp = self.app.speaker
        if not getattr(sp, "neural", False):
            self._set_status(self.tts_status, "Previews need the natural voice - download it above.", False)
            return
        sp.preview(key, self.app.name)

    def _pick_voice(self, key):
        self._pref("voice", "voice", key)
        self._mark_voice(key)
        sp = self.app.speaker
        if getattr(sp, "neural", False):
            sp.voice = key
            sp.preview(key, self.app.name)

    def _set_speed(self, val):
        self._pref("voice", "speed", int(val))
        sp = self.app.speaker
        if getattr(sp, "neural", False):
            sp.speed = int(val) / 100
            sp.preview(sp.voice, self.app.name)

    def _set_speak(self, on):
        self.app.voice_on.set(on)
        self._pref("voice", "speak_replies", bool(on))

    # ================================================================ Listening
    def _page_listening(self, f):
        v = self.brain.cfg["voice"]
        self._title(f, "Listening", "How Nova hears you. All speech recognition happens on your PC.")
        self._mic_section(f)
        box = self._group(f, "Speech recognition")
        self.voice_status = self._status(box)
        self.model_var = ctk.StringVar(value=self.app.speech_model)
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", padx=16)
        for key, label in voice_models.SPEECH_MODES.items():
            ctk.CTkRadioButton(r, text=label, variable=self.model_var, value=key, fg_color=T.GOLD,
                               hover_color=T.GOLD_HOVER, text_color=T.TEXT, font=(T.FONT, 12),
                               command=self._refresh_voice).pack(anchor="w", pady=3)
        self.voice_bar = ctk.CTkProgressBar(box, progress_color=T.GOLD, fg_color=T.CARD)
        self.voice_btn = self._button(box, "Download", self._download_voice)
        self.voice_btn.pack(anchor="w", padx=16, pady=(8, 14))
        self._refresh_voice()

        box2 = self._group(f, "Conversation")
        Toggle(box2, "Hands-free when Nova starts", "Listen for “Nova, …” as soon as Nova opens.",
               v.get("hands_free", False), lambda on: self._pref("voice", "hands_free", bool(on)), T.CYAN
               ).pack(fill="x", padx=16, pady=(12, 6))
        Toggle(box2, "Keep listening after answers", "After Nova answers something you said, keep talking for a "
               "few seconds without saying “Nova” first.", v.get("follow_up", True),
               lambda on: self._pref("voice", "follow_up", bool(on)), T.CYAN).pack(fill="x", padx=16, pady=6)
        Toggle(box2, "Interrupt while Nova talks", "Say “Nova, stop” or “Nova, …” to cut in. With speakers turned up "
               "loud, a headset works best.", v.get("barge_in", True), self._set_barge, T.CYAN
               ).pack(fill="x", padx=16, pady=(6, 12))

        box3 = self._group(f, "Talk shortcut")
        from ..hotkey import LABELS
        r3 = ctk.CTkFrame(box3, fg_color="transparent")
        r3.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(r3, text="Press this in any app and Nova listens.", font=(T.FONT, 13), text_color=T.TEXT
                     ).pack(side="left")
        by_label = {lab: key for key, lab in LABELS.items()}
        var = ctk.StringVar(value=LABELS.get(v.get("hotkey", "ctrl+alt+space"), "Ctrl+Alt+Space"))
        ctk.CTkOptionMenu(r3, variable=var, values=list(LABELS.values()), width=170, fg_color=T.CARD,
                          button_color=T.CARD_HOVER, button_hover_color=T.LINE,
                          command=lambda lab: self._set_hotkey(by_label[lab])).pack(side="right")
        self.hotkey_status = ctk.CTkLabel(box3, text=self.app.hotkey_message(), anchor="w", text_color=T.MUTED,
                                          font=(T.FONT, 12))
        self.hotkey_status.pack(fill="x", padx=16, pady=(0, 12))

    # ---------------------------------------------------------------- microphone
    def _mic_section(self, f):
        from ..voice import mic as M
        box = self._group(f, "Microphone")
        mics = M.list_mics()
        chosen = self.app.mic()
        auto_label = "Automatic" + (f" ({chosen.name})" if chosen and v_auto(self.brain) else "")
        names = [auto_label] + [m.name + ("  (virtual)" if m.virtual else "") for m in mics]
        current = self.brain.cfg["voice"].get("microphone", "auto")
        sel = auto_label if current == "auto" else next((n for n in names[1:] if M.same_device(n, current)), auto_label)
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=(12, 4))
        self._mic_names = {n: (m.name if i else "auto") for i, (n, m) in enumerate(zip(names, [None] + mics))}
        ctk.CTkOptionMenu(r, values=names, variable=ctk.StringVar(value=sel), width=420, fg_color=T.CARD,
                          button_color=T.CARD_HOVER, button_hover_color=T.LINE, dynamic_resizing=False,
                          command=self._pick_mic).pack(side="left")
        self.mic_meter = ctk.CTkProgressBar(box, progress_color=T.CYAN, fg_color=T.CARD, height=10)
        self.mic_meter.set(0)
        self.mic_meter.pack(fill="x", padx=16, pady=(8, 2))
        self.mic_note = ctk.CTkLabel(box, text="Talk and watch the bar move. Virtual mics (like SteelSeries Sonar) "
                                     "often send Nova silence - pick your real headset or mic.", font=(T.FONT, 12),
                                     text_color=T.MUTED, anchor="w", justify="left", wraplength=620)
        self.mic_note.pack(fill="x", padx=16)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(8, 14))
        self.test_btn = self._button(row, "Test my voice", self._test_voice, width=150)
        self.test_btn.pack(side="left")
        self.test_result = ctk.CTkLabel(row, text="Say “Nova, what's the weather?”", font=(T.FONT, 12),
                                        text_color=T.MUTED, anchor="w", justify="left", wraplength=440)
        self.test_result.pack(side="left", padx=12)
        self._start_meter()

    def _pick_mic(self, label):
        self._pref("voice", "microphone", self._mic_names.get(label, "auto"))
        self.app.mic_changed()
        self._stop_meter()
        self.after(300, self._start_meter)

    def _start_meter(self):
        import numpy as np
        self._stop_meter()
        m = self.app.mic()
        state = {"level": 0.0, "peak": 0.0}
        self._meter_state = state
        try:
            import sounddevice as sd

            def cb(indata, frames, t, status):
                x = indata[:, 0].astype(np.float32)
                state["level"] = 0.8 * state["level"] + 0.2 * min(1.0, float(np.sqrt(np.mean(x * x))) / 3000)
                state["peak"] = max(state["peak"], float(np.abs(x).max()))
            self._meter = sd.InputStream(samplerate=16000, channels=1, dtype="int16", callback=cb,
                                         device=m.index if m else None, blocksize=800)
            self._meter.start()
        except Exception as e:
            self._meter = None
            self.mic_note.configure(text=f"I couldn't open that microphone ({type(e).__name__}).", text_color=T.WARN)
            return
        started = __import__("time").monotonic()

        def tick():
            if getattr(self, "_meter", None) is None or not self.winfo_exists():
                return
            self.mic_meter.set(state["level"] ** 0.5)
            if __import__("time").monotonic() - started > 4 and state["peak"] <= 2:
                self.mic_note.configure(text="This mic is sending complete silence - it's muted, or a virtual mic "
                                        "with nothing behind it. Pick another one above.", text_color=T.WARN)
            self.after(80, tick)
        tick()

    def _stop_meter(self):
        m = getattr(self, "_meter", None)
        self._meter = None
        if m is not None:
            try:
                m.stop()
                m.close()
            except Exception:
                pass

    def _test_voice(self):
        if not self.app.voice_ready:
            self.test_result.configure(text="Download the speech models below first.", text_color=T.WARN)
            return
        self.test_btn.configure(state="disabled", text="Listening…")
        self.test_result.configure(text="Go ahead - say “Nova, what's the weather?”", text_color=T.CYAN)

        def work():
            from ..voice import record_once
            from ..voice.wake import find_wake
            m = self.app.mic()
            try:
                pcm = record_once(8, device=m.index if m else None)
                if not pcm:
                    msg, ok = "I didn't hear any speech. Check the bar moves when you talk.", False
                else:
                    self._ui(lambda: self.test_btn.configure(text="Understanding…"))
                    t0 = __import__("time").monotonic()
                    text = self.app.transcriber().transcribe(pcm, self.app.speech_prompt())
                    secs = __import__("time").monotonic() - t0
                    wake, rest = find_wake(text)
                    msg = (f"Heard: “{text}”  ({secs:.1f} s)\n" + ("“Nova” heard ✓" if wake else
                           "“Nova” not heard - try saying it a little clearer at the start") if text
                           else "I couldn't make out words. Try a little closer to the mic.")
                    ok = bool(text) and wake
            except Exception as e:
                msg, ok = f"The test failed ({type(e).__name__}).", False
            self._ui(lambda: (self.test_result.configure(text=msg, text_color=T.OK if ok else T.WARN),
                              self.test_btn.configure(state="normal", text="Test again")))
        self._stop_meter()
        threading.Thread(target=lambda: (work(), self._ui(self._start_meter)), daemon=True).start()

    def _set_barge(self, on):
        self._pref("voice", "barge_in", bool(on))
        if self.app.handsfree:
            self.app.handsfree.barge_in = bool(on)

    def _set_hotkey(self, combo):
        self._pref("voice", "hotkey", combo)
        self.app.apply_hotkey()
        self.hotkey_status.configure(text=self.app.hotkey_message())

    def _refresh_voice(self):
        data, name = self.brain.data_path, self.model_var.get()
        missing = voice_models.missing_models(data, name)
        names = {"base.en": "fast model (150 MB)", "small.en": "accurate model (490 MB)"}
        if not missing:
            self._set_status(self.voice_status, "Speech recognition is ready.", True)
            self.voice_btn.configure(state="disabled", text="Installed")
        else:
            ready = voice_models.voice_ready(data, name)
            self._set_status(self.voice_status, ("Works now. Optional: " if ready else "Still needed: ")
                             + ", ".join(names.get(m, m) for m in missing) + ".", True if ready else False)
            self.voice_btn.configure(state="normal", text="Download")
        if name != self.brain.cfg["voice"].get("speech_model"):
            self._pref("voice", "speech_model", name)

    def _download_voice(self):
        self.voice_btn.configure(state="disabled", text="Downloading…")
        self.voice_bar.pack(fill="x", padx=16, pady=(0, 6), before=self.voice_btn)
        self.voice_bar.set(0)
        name = self.model_var.get()
        cancel = threading.Event()
        self._jobs.append(cancel)

        def progress(frac, label):
            self._ui(lambda: (self.voice_bar.set(frac), self.voice_btn.configure(text=f"{label}… {int(frac * 100)}%")))

        def work():
            try:
                voice_models.download_all(self.brain.data_path, name, progress, cancel)
                err = None
            except RuntimeError as e:
                err = str(e)
            self._ui(lambda: self._voice_done(err))
        threading.Thread(target=work, daemon=True).start()

    def _voice_done(self, err):
        self.voice_bar.pack_forget()
        if err:
            self._set_status(self.voice_status, err, False)
            self.voice_btn.configure(state="normal", text="Try again")
        else:
            self._refresh_voice()
            self.app.set_ai_status(self.app.ai_ready, self.app.ai_message)
            self.app._preload_speech()

    # ================================================================ Screen
    def _page_screen(self, f):
        ai = self.brain.cfg["ai"]
        self._title(f, "Screen", "Ask “what's on my screen?”, “what does this error mean?” or “summarize this page”. "
                    "Nova takes a screenshot of the window you're using and a vision model on your PC looks at it. "
                    "Nothing is saved or uploaded. Password managers and sign-in windows are never captured.")
        box = self._group(f)
        self.vis_status = self._status(box, "Checking…")
        self.vis_var = ctk.StringVar(value=ai.get("vision_model", "qwen3-vl:4b-instruct"))
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", padx=16)
        for name, label, desc in VISION_MODELS:
            ctk.CTkRadioButton(r, text=f"{label}  ({desc})", variable=self.vis_var, value=name, fg_color=T.GOLD,
                               hover_color=T.GOLD_HOVER, text_color=T.TEXT, font=(T.FONT, 12),
                               command=self._pick_vision).pack(anchor="w", pady=3)
        self.vis_bar = ctk.CTkProgressBar(box, progress_color=T.GOLD, fg_color=T.CARD)
        self.vis_btn = self._button(box, "Install", lambda: self._pull(self.vis_var.get(), "vis"))
        self.vis_btn.pack(anchor="w", padx=16, pady=(8, 14))
        self._check_vision()

    def _pick_vision(self):
        self._pref("ai", "vision_model", self.vis_var.get())
        self._check_vision()

    def _check_vision(self):
        from ..agent.vision import OllamaVision
        model = self.vis_var.get()

        def work():
            try:
                have = OllamaVision(self.brain.cfg["ai"]["ollama_url"], model).installed()
            except Exception:
                have = None
            self._ui(lambda: self._vision_state(have, model))
        threading.Thread(target=work, daemon=True).start()

    def _vision_state(self, have, model):
        if have is None:
            self._set_status(self.vis_status, "Ollama isn't running, so I can't check. Open Ollama (it's in your Start "
                             "menu) - or set up the AI brain first.", False)
            self.vis_btn.configure(state="normal", text="Install")
        elif have:
            self._set_status(self.vis_status, f"{model} is installed. Try: “what's on my screen?”", True)
            self.vis_btn.configure(state="disabled", text="Installed")
        else:
            self._set_status(self.vis_status, f"{model} isn't installed yet. Install downloads it into Ollama (one time).",
                             None)
            self.vis_btn.configure(state="normal", text="Install")

    def _pull(self, model, which):
        from ..agent.llm import LLMError
        from ..agent.vision import pull_model
        btn, bar, status = (self.vis_btn, self.vis_bar, self.vis_status) if which == "vis" else \
            (self.ai_btn, self.ai_bar, self.ai_status)
        btn.configure(state="disabled", text="Starting…")
        bar.pack(fill="x", padx=16, pady=(0, 6), before=btn)
        bar.set(0)
        cancel = threading.Event()
        self._jobs.append(cancel)

        def progress(frac, st):
            label = "Downloading" if "pulling" in st or frac else st.capitalize()[:24] or "Working"
            self._ui(lambda: (bar.set(frac), btn.configure(text=f"{label}… {int(frac * 100)}%")))

        def work():
            try:
                pull_model(self.brain.cfg["ai"]["ollama_url"], model, progress, cancel)
                err = None
            except LLMError as e:
                err = str(e)
            self._ui(lambda: done(err))

        def done(err):
            bar.pack_forget()
            if err:
                self._set_status(status, err, False)
                btn.configure(state="normal", text="Try again")
            elif which == "vis":
                self._check_vision()
            else:
                self._check_ai()
                self.app.check_ai()
        threading.Thread(target=work, daemon=True).start()

    # ================================================================ AI brain
    def _page_ai_brain(self, f):
        ai = self.brain.cfg["ai"]
        self._title(f, "AI brain", "Lets Nova handle anything you say, do multi-step tasks and summarize research. "
                    "It runs in Ollama on your PC: free, private, works offline.")
        box = self._group(f)
        self.ai_status = self._status(box, "Checking…")
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=(4, 0))
        for name, ram, note in AI_MODELS:
            ctk.CTkLabel(r, text=f"{name}", font=(T.FONT, 12, "bold"), text_color=T.TEXT, width=110, anchor="w"
                         ).grid(row=AI_MODELS.index((name, ram, note)), column=0, sticky="w")
            ctk.CTkLabel(r, text=f"{ram}  -  {note}", font=(T.FONT, 12), text_color=T.MUTED, anchor="w"
                         ).grid(row=AI_MODELS.index((name, ram, note)), column=1, sticky="w")
        ctk.CTkLabel(box, text=f"In use: {ai.get('model')}. To change it, edit “model” under “ai” in the settings file "
                     "(⋯ menu) and approve the change.", font=(T.FONT, 12), text_color=T.MUTED, anchor="w",
                     justify="left", wraplength=600).pack(fill="x", padx=16, pady=(8, 0))
        self.ai_bar = ctk.CTkProgressBar(box, progress_color=T.GOLD, fg_color=T.CARD)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(10, 14))
        self.ai_btn = self._button(row, "Install model", lambda: self._pull(ai.get("model"), "ai"))
        self.ai_btn.pack(side="left")
        self._button(row, "Check again", self._check_ai, primary=False, width=120).pack(side="left", padx=8)
        self._button(row, "Get Ollama", lambda: self.app.open_link("https://ollama.com/download"), primary=False,
                     width=120).pack(side="left")
        self._check_ai()

    def _check_ai(self):
        self._set_status(self.ai_status, "Checking…")

        def work():
            ok, msg = self.brain.ai_status()
            self._ui(lambda: (self._set_status(self.ai_status, msg, ok), self.app.set_ai_status(ok, msg),
                              self.ai_btn.configure(state="disabled" if ok else "normal",
                                                    text="Installed" if ok else "Install model")))
        threading.Thread(target=work, daemon=True).start()

    # ================================================================ Reminders
    def _page_reminders(self, f):
        import datetime as dt
        from .. import reminders as R
        self._title(f, "Reminders", "Timers, reminders and alarms you've set. They only go off while Nova is running "
                    "(it keeps running in the tray when you close the window).")
        items = self.brain.reminders.active()
        if not items:
            box = self._group(f)
            ctk.CTkLabel(box, text="Nothing set. Try “remind me to stretch in 30 minutes” or “wake me up at 7”.",
                         font=(T.FONT, 13), text_color=T.MUTED, anchor="w").pack(fill="x", padx=16, pady=16)
            return
        box = self._group(f)
        for r in items:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=6)
            icon = {"timer": "⏱", "alarm": "⏰"}.get(r.kind, "🔔")
            when = R.friendly_time(dt.datetime.fromtimestamp(r.due))
            rep = {"daily": ", every day", "weekdays": ", weekdays"}.get(r.repeat or "", "")
            ctk.CTkLabel(row, text=f"{icon}  {r.label}", font=(T.FONT, 13), text_color=T.TEXT, anchor="w"
                         ).pack(side="left")
            ctk.CTkLabel(row, text=f"{when}{rep}", font=(T.NUM, 13), text_color=T.MUTED).pack(side="left", padx=12)
            ctk.CTkButton(row, text="Cancel", width=74, height=28, corner_radius=14, fg_color="transparent",
                          border_width=1, border_color=T.LINE, hover_color=T.DANGER_BG, text_color=T.TEXT,
                          font=(T.FONT, 12), command=lambda i=r.id: self._cancel_reminder(i)).pack(side="right")

    def _cancel_reminder(self, rid):
        self.brain.reminders.cancel(rid)
        self.app.refresh_pills()
        self.show("Reminders")

    # ================================================================ Memory
    def _page_memory(self, f):
        mem = self.brain.memory
        self._title(f, "Memory", "Things you asked Nova to remember. Stored only on this PC. Nova never remembers "
                    "passwords or codes, and only remembers what you tell it directly.")
        items = mem.all()
        if not items:
            box = self._group(f)
            ctk.CTkLabel(box, text="Nothing yet. Try “remember that my math test is on Friday” or “call me Sam”.",
                         font=(T.FONT, 13), text_color=T.MUTED, anchor="w").pack(fill="x", padx=16, pady=16)
            return
        box = self._group(f)
        for m in items:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=5)
            text = f"Your name: {m.text}" if m.kind == "name" else m.text
            ctk.CTkLabel(row, text=text, font=(T.FONT, 13), text_color=T.TEXT, anchor="w", justify="left",
                         wraplength=470).pack(side="left")
            ctk.CTkButton(row, text="Forget", width=70, height=28, corner_radius=14, fg_color="transparent",
                          border_width=1, border_color=T.LINE, hover_color=T.DANGER_BG, text_color=T.TEXT,
                          font=(T.FONT, 12), command=lambda i=m.id: self._forget(i)).pack(side="right")
            ctk.CTkLabel(row, text=m.when(), font=(T.FONT, 12), text_color=T.FAINT).pack(side="right", padx=10)
        self._button(f, "Forget everything", self._forget_all, primary=False, width=170).pack(anchor="w", padx=18,
                                                                                              pady=12)

    def _forget(self, mid):
        self.brain.memory.remove(mid)
        self.show("Memory")

    def _forget_all(self):
        if messagebox.askyesno("Nova", "Forget everything you've told Nova?", parent=self):
            self.brain.memory.clear()
            self.show("Memory")

    # ================================================================ Accounts
    def _page_accounts(self, f):
        self._title(f, "Accounts", "Which Chrome profile is which account. Websites like YouTube or Classroom open in "
                    "the account set for them, and searches use your personal account.")
        box = self._group(f)
        accounts = list(self.brain.raw_cfg.get("accounts", {}))
        profiles = chrome_profiles.list_profiles()
        if not profiles:
            ctk.CTkLabel(box, text="I couldn't read Chrome's profile list (is Chrome installed?).", text_color=T.WARN,
                         anchor="w", font=(T.FONT, 13)).pack(fill="x", padx=16, pady=16)
            return
        labels = {p.label: p.folder for p in profiles}
        by_folder = {p.folder.lower(): p.label for p in profiles}
        self._acct_vars = {}
        for acct in accounts:
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=16, pady=(12, 0))
            ctk.CTkLabel(row, text=acct.capitalize(), width=100, anchor="w", text_color=T.TEXT,
                         font=(T.FONT, 13, "bold")).pack(side="left")
            current = self.brain.raw_cfg["accounts"][acct].get("chrome_profile", "")
            var = ctk.StringVar(value=by_folder.get(current.lower(), f"'{current}' not found - pick one"))
            ctk.CTkOptionMenu(row, variable=var, values=list(labels), width=440, fg_color=T.CARD,
                              button_color=T.CARD_HOVER, button_hover_color=T.LINE).pack(side="left")
            self._acct_vars[acct] = var
        self._acct_labels = labels
        self.acct_status = ctk.CTkLabel(box, text="", anchor="w", font=(T.FONT, 12))
        self._button(box, "Save accounts", self._save_accounts).pack(anchor="w", padx=16, pady=(14, 4))
        self.acct_status.pack(fill="x", padx=16, pady=(0, 12))

    def _save_accounts(self):
        mapping = {}
        for acct, var in self._acct_vars.items():
            folder = self._acct_labels.get(var.get())
            if not folder:
                return self._set_status(self.acct_status, f"Pick a profile for {acct}.", False)
            mapping[acct] = folder
        if self.app.busy:
            return self._set_status(self.acct_status, "Wait until I finish the current task.", False)
        try:
            msg = self.brain.set_account_profiles(mapping)
        except ValueError as e:
            return self._set_status(self.acct_status, str(e), False)
        self._set_status(self.acct_status, msg, True)
        self.app.after_settings_change("Accounts updated. " + msg)

    # ================================================================ Weather
    def _page_weather(self, f):
        w = self.brain.cfg.get("weather", {})
        self._title(f, "Weather", "“What's the weather?”, “will it rain tomorrow?”, “do I need a jacket?”. Free "
                    "forecasts from Open-Meteo - no account, and only your city name is sent.")
        box = self._group(f)
        r = ctk.CTkFrame(box, fg_color="transparent")
        r.pack(fill="x", padx=16, pady=14)
        ctk.CTkLabel(r, text="Your city", font=(T.FONT, 13), text_color=T.TEXT).pack(side="left")
        city = ctk.CTkEntry(r, width=260, fg_color=T.CARD, border_color=T.LINE, text_color=T.TEXT, font=(T.FONT, 13))
        city.insert(0, w.get("city", ""))
        city.pack(side="left", padx=12)
        units = ctk.CTkSegmentedButton(r, values=["°C", "°F"], selected_color=T.CARD_HOVER, unselected_color=T.PANEL,
                                       fg_color=T.PANEL, font=(T.FONT, 12))
        units.set("°F" if w.get("units") == "fahrenheit" else "°C")
        units.pack(side="left")
        status = ctk.CTkLabel(box, text="", anchor="w", font=(T.FONT, 12), text_color=T.MUTED)

        def save():
            import re
            c = city.get().strip()
            if c and not re.fullmatch(r"[\w .,'-]{2,60}", c):
                return status.configure(text="That doesn't look like a city name.", text_color=T.WARN)
            self._pref("weather", "city", c)
            self._pref("weather", "units", "fahrenheit" if units.get() == "°F" else "celsius")
            status.configure(text="Saved.", text_color=T.OK)
        self._button(box, "Save", save, width=100).pack(anchor="w", padx=16)
        status.pack(fill="x", padx=16, pady=(4, 12))

    # ================================================================ Browser
    def _page_novas_browser(self, f):
        self._title(f, "Nova's browser", "YouTube, Netflix, Disney+, Prime Video and website tasks use Nova's own "
                    "browser profile, so it can pick and play things for you. Sign in to each site once below - a "
                    "normal Chrome window opens, you sign in, then close it. Nova never types passwords, and your "
                    "everyday Chrome isn't touched.")
        box = self._group(f)
        grid = ctk.CTkFrame(box, fg_color="transparent")
        grid.pack(fill="x", padx=16, pady=14)
        sites = [("Google & YouTube", "https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com"),
                 ("Netflix", "https://www.netflix.com/login"), ("Disney+", "https://www.disneyplus.com/login"),
                 ("Prime Video", "https://www.primevideo.com/"), ("Spotify (web)", "https://accounts.spotify.com/login"),
                 ("Other site…", None)]
        for i, (label, url) in enumerate(sites):
            b = self._button(grid, f"Sign in: {label}" if url else label,
                             (lambda u=url: self._sign_in(u)) if url else self._sign_in_other, primary=False, width=210)
            b.grid(row=i // 3, column=i % 3, padx=(0, 8), pady=4, sticky="w")
        self.signin_status = ctk.CTkLabel(box, text="", anchor="w", justify="left", wraplength=620, font=(T.FONT, 12),
                                          text_color=T.MUTED)
        self.signin_status.pack(fill="x", padx=16, pady=(0, 12))

    def _sign_in(self, url):
        self._set_status(self.signin_status, "Opening a Chrome window…")
        self.app.sign_in(url, lambda msg, ok: self._ui(lambda: self._set_status(self.signin_status, msg, ok)))

    def _sign_in_other(self):
        d = ctk.CTkInputDialog(text="Which site? (e.g. classroom.google.com)", title="Sign in")
        site = (d.get_input() or "").strip()
        if site:
            self._sign_in(site if "://" in site else "https://" + site)

    # ================================================================ Startup
    def _page_startup(self, f):
        from . import tray
        ui = self.brain.cfg.get("ui", {})
        self._title(f, "Startup", "Keep Nova around so timers, reminders and the talk shortcut always work.")
        box = self._group(f)
        Toggle(box, "Close to the tray", "The X button tucks Nova next to the clock instead of quitting. Quit from the "
               "tray icon's menu.", ui.get("close_to_tray", True),
               lambda on: self._pref("ui", "close_to_tray", bool(on))).pack(fill="x", padx=16, pady=(12, 6))
        status = ctk.CTkLabel(box, text="", anchor="w", font=(T.FONT, 12), text_color=T.MUTED)

        def startup(on):
            err = tray.set_start_with_windows(bool(on))
            if err:
                status.configure(text=err, text_color=T.WARN)
            else:
                self._pref("ui", "start_with_windows", bool(on))
                status.configure(text="Nova will start in the tray when you sign in." if on else "Turned off.",
                                 text_color=T.OK)
        Toggle(box, "Start with Windows", "Nova starts quietly in the tray when you sign in.",
               tray.start_with_windows_enabled(), startup).pack(fill="x", padx=16, pady=6)
        status.pack(fill="x", padx=16, pady=(0, 12))

    # ================================================================ Updates
    def _page_updates(self, f):
        from .. import updater
        from ..version import __version__
        self._title(f, "Updates", f"You have Nova {__version__}. New versions are signed - Nova only installs an update "
                    "that carries its own signature, downloaded from GitHub. Installing always needs your click.")
        box = self._group(f)
        self.up_status = self._status(box, "")
        self.up_notes = ctk.CTkLabel(box, text="", font=(T.FONT, 12), text_color=T.MUTED, anchor="w", justify="left",
                                     wraplength=620)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(6, 14), side="bottom")
        self.up_install = self._button(row, "Install", self.app.install_update, width=120)
        self.up_check = self._button(row, "Check now", self._check_updates, primary=False, width=120)
        self.up_check.pack(side="left")
        self._button(row, "All versions", lambda: self.app.open_link(
            f"https://github.com/{updater.RELEASES_REPO}/releases"), primary=False, width=120).pack(side="left", padx=8)
        if self.app.pending_update is not None:
            self._show_update(self.app.pending_update, None)
        else:
            self._set_status(self.up_status, "Press Check now to look for a new version.")
        box2 = self._group(f)
        Toggle(box2, "Check for updates automatically", "Once a day, quietly. You'll see a banner when one is ready.",
               self.brain.cfg.get("ui", {}).get("check_updates", True),
               lambda on: self._pref("ui", "check_updates", bool(on))).pack(fill="x", padx=16, pady=12)
        if not updater.installed_copy():
            ctk.CTkLabel(f, text="This copy of Nova runs from a build folder. Installing an update installs Nova "
                         "properly (Start menu, uninstaller) - after that you can delete the build folder.",
                         font=(T.FONT, 12), text_color=T.MUTED, anchor="w", justify="left", wraplength=640
                         ).pack(fill="x", padx=18, pady=(10, 0))

    def _check_updates(self):
        self.up_check.configure(state="disabled", text="Checking…")
        self._set_status(self.up_status, "Checking GitHub for a newer version…")
        self.app.check_updates(lambda up, err: self._ui(lambda: self._show_update(up, err)))

    def _show_update(self, up, err):
        from ..version import __version__
        self.up_check.configure(state="normal", text="Check now")
        if err:
            self._set_status(self.up_status, err, False)
        elif up is None:
            self._set_status(self.up_status, f"You're up to date (Nova {__version__}).", True)
        else:
            self._set_status(self.up_status, f"Nova {up.version} is ready to install.", True)
            self.up_notes.configure(text=up.notes or "")
            self.up_notes.pack(fill="x", padx=16, pady=(0, 6))
            self.up_install.pack(side="left", padx=(0, 8), before=self.up_check)
