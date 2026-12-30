"""The card that a right-click on the bar opens: the model that thinks, the one that writes down speech, and the other settings."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import font as tkfont

from pathlib import Path
import sys

from . import cache, models, natural, updater, voice
from .look import BACK, INFO, KEY, NEXT, TICK, font, on_canvas
from .models import CONFIG, EARS, PC_EARS, PROVIDERS, SPEECH, TITLES, ModelError, Offer, provider_of
from .system import MAC, PC, desktop

BG, PLATE, OVER, INK, DIM, FAINT = "#585858", "#484848", "#6b6b6b", "#ffffff", "#d2d2d2", "#b0b0b0"
BLUE, DARK, BAD = "#92c7f9", "#13202c", "#ffb4b4"
NAMES = {"none": "Off", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High", "xhigh": "X-high", "max": "Max"}
SHORT = {**NAMES, "minimal": "Min", "medium": "Med"}
LOCAL = ("ollama", "lmstudio", "pc")


class Panel:
    def __init__(self, app):
        self.app, self.shown, self.page = app, False, ""
        self.high = 0                       # what the page needs, for the card around it
        self.note, self.bad = "", False     # the line under the thinking efforts
        self.trying = ""                    # the model that is being tried out
        self.ears_note, self.ears_bad = "", False      # the line under the transcription model
        self.voice_note, self.voice_bad = "", False    # the line under the voices
        self.update_note, self.update_bad, self.updating, self.update_pct = "", False, False, 0.0
        self._tip_win = None
        self.ears = False                   # the pages are about the transcription model
        self.provider = ""                  # the one whose models are listed
        self.offers: dict[tuple, list[Offer]] = {}     # by what they are for and the provider
        self.focused = False                # the card has had the keyboard, so losing it means a click elsewhere
        self.turn = 0                       # answers for a page that is gone are ignored
        self.art: dict = {}
        self.keys = False                   # it was opened with the keyboard, and gives the keyboard back
        self.items: list[tuple] = []        # what can be chosen on this page: (canvas, tag, action, light, its words)
        self.at: dict[str, str] = {}        # which one the arrow keys are on, for each page
        self.fresh = False                  # a page that has not been read out yet
        self.heading = self.about = ""
        self.sought, self.counting = "", None
        px = self.px = lambda n: round(n * app.unit)
        self.wide = app.card_wide - 2 * px(7)
        self.frame = tk.Frame(app.card, bg=BG)
        look = dict(bg=BG, highlightthickness=0, bd=0, width=self.wide)
        self.head, self.body = tk.Canvas(self.frame, height=1, **look), tk.Canvas(self.frame, height=1, yscrollincrement=1, **look)
        self.head.pack(side="top", fill="x")
        self.body.pack(side="top", fill="both", expand=True)
        for _c in (self.head, self.body):
            _c.bind("<Button-1>", lambda _e: self.app._unpin_stats_pop(), add="+")
        self.field = tk.Entry(self.head, bg=PLATE, fg=INK, insertbackground=INK, relief="flat", bd=0, highlightthickness=0, font=font(px(14)))
        self.field.bind("<KeyRelease>", self._typed)
        for key, step in (("<Down>", 1), ("<Up>", -1), ("<Tab>", 1), ("<Shift-Tab>", -1)):
            app.card.bind(key, lambda _e, s=step: self._move(s))
        app.card.bind("<Return>", self._enter)
        app.card.bind("<space>", lambda e: None if e.widget is self.field else self._enter())
        app.card.bind("<Escape>", self._escaped)
        app.card.bind("<MouseWheel>", self._wheel)
        if MAC and tk.TkVersion >= 8.7:     # two fingers on a trackpad are an event of their own there
            app.card.bind("<TouchpadScroll>", self._two_fingers)
        self.fonts = {name: tkfont.Font(root=app.root, font=font(px(size), bold)) for name, size, bold in
                      (("text", 14, False), ("bold", 14, True), ("small", 12, False))}

    # --- open and close -------------------------------------------------------------------
    def resize(self, wide: int) -> None:
        """Reflow the settings card when the user drags its left or right edge."""
        if wide == self.wide:
            return
        self.wide = wide
        self.head.configure(width=wide)
        self.body.configure(width=wide)
        self.art.clear()
        if not self.shown:
            return
        typed = self.field.get() if self.page in ("models", "key", "custom_key") else ""
        if self.page == "main":
            self.main()
        elif self.page == "providers":
            self.providers(self.ears)
        elif self.page == "models":
            self.models(self.provider, self.ears)
            if typed:
                self.field.insert(0, typed)
                self._hint()
                self._list()
        elif self.page == "key":
            self.key(self.provider)
            if typed:
                self.field.insert(0, typed)
                self._hint()
        elif self.page == "custom_key":
            self.custom_key()
            if typed:
                self.field.insert(0, typed)
                self._hint()
        elif self.page == "custom_memory":
            self.custom_memory()
            if typed:
                self.field.insert(0, typed)
                self._hint()
        elif self.page == "custom_url":
            self.custom_url()
            if typed:
                self.field.insert(0, typed)
                self._hint()
        elif self.page == "advanced":
            self.advanced()
        elif self.page == "updates":
            self.updates()
        elif self.page == "voices":
            self.voices()
        elif self.page == "mic":
            self.mic()

    def toggle(self) -> None:
        self.close() if self.shown else self.open()

    def open(self, keys: bool = False) -> None:
        self.shown, self.focused, self.keys = True, False, keys       # from now on a running task waits
        self.at.clear()
        self.app._show_part()
        self.main()
        self.app._reachable()
        self.app._show_status()
        self.app.card.focus_force()
        if MAC or keys:
            desktop.take_keyboard(self.app.parts[1])
        model = self.app.model
        if model and model.levels is None and not self.trying:      # OpenRouter knows the efforts of each model
            self._load(model.provider, self._learned)

    def close(self) -> None:
        if not self.shown:
            return
        self.app._give_back()               # before the task goes on
        if self.keys:
            self.app._return_keyboard()     # while the card is still there; afterwards Windows picks a window itself
        self._hide_tip()
        self.shown, self.page = False, ""
        self.turn += 1
        self.field.delete(0, "end")
        self.app._show_part()
        self.app._reachable()
        self.app._settings_closed()

    # --- with the keyboard ------------------------------------------------------------------
    def _choices(self) -> list[tuple]:
        return sorted(self.items, key=lambda i: i[0] is self.head)       # Back and the key come last

    def _here(self) -> tuple | None:
        tag = self.at.get(self.page)
        return next((i for i in self.items if i[1] == tag), None)

    def _move(self, step: int) -> str | None:
        """The arrow keys and Tab light up one choice after the other."""
        if not (self.shown and self.app.screen_reader):
            return None
        found, here = self._choices(), self._here()
        if found:
            n = found.index(here) + step if here else 0 if step > 0 else -1
            if here:
                here[3](False)
            self.at[self.page] = found[n % len(found)][1]
            self._light()
            self.app._announce(f"{self._words()}, {n % len(found) + 1} of {len(found)}")
        return "break"

    def _light(self) -> None:
        """Show where the arrow keys are, and scroll there."""
        here = self._here()
        if not here:
            return
        here[3](True)
        if here[0] is self.body and self.length > self.view:
            _, top, _, end = self.body.bbox(here[1])
            seen = self.body.canvasy(0)
            if top < seen or end > seen + self.view:
                self.body.yview_moveto(max(0, top - self.view / 2) / self.length)
                self._thumb()

    def _words(self) -> str:
        here = self._here()
        return here[4] if here else ""

    def _enter(self, _event=None) -> str | None:
        """Enter or the space bar chooses what is lit up; otherwise Enter takes what was typed."""
        if not self.shown:
            return None
        here, page = self._here(), self.page
        if here:
            here[2]()
            if self.shown and self.page == page:       # a switch: say what it is now
                self.app._announce(self._words())
        elif page in ("models", "key", "custom_key", "custom_memory", "custom_url"):
            self._entered()
        return "break"

    def _escaped(self, _event) -> None:
        if self.app._stats_pinned or self.app._stats_open:
            self.app._unpin_stats_pop()
            return
        if self.shown:
            if self.app.agent:
                self.app.agent.hands.ignore_esc()      # it must not stop the task as well
            self.back()

    def back(self) -> None:
        if self.page == "main":
            self.close()
        elif self.page in ("providers", "voices", "mic", "advanced", "updates", "chat_history"):
            self.main()
        elif self.page in ("custom_key", "custom_memory", "custom_url", "prompt_settings", "local_models"):
            self.advanced()
        elif self.page == "key" and getattr(self, "return_to_voices", False):
            self.return_to_voices = False
            self.voices()
        else:
            self.providers(self.ears)

    def _learned(self, offers: list[Offer]) -> None:
        model = self.app.model
        offer = next((o for o in offers if model and o.id == model.name), None)
        if offer:
            model.levels, model.title, model.most = offer.levels or [], offer.title, offer.most
        if self.page == "main":
            self.main()

    # --- drawing ----------------------------------------------------------------------------
    def _plate(self, c: tk.Canvas, x, y, w, h, radius, colour, tag="") -> int:
        return c.create_image(x, y, anchor="nw", image=self._on(w, h, radius, colour, BG), tags=tag)

    def _short(self, text: str, room: int, font: str = "text") -> str:
        measure = self.fonts[font].measure
        if measure(text) <= room:
            return text
        while text and measure(text + "\u2026") > room:
            text = text[:-1]
        return text.rstrip() + "\u2026"

    def _press(self, c: tk.Canvas, tag: str, action, normal=None, words: str = "", tip: str = "") -> None:
        """Lights up under the mouse, and does something on a click. `normal` is what lights up: (item, its image, the bright one)."""
        def look(inside: bool):
            c.configure(cursor="hand2" if inside else "")
            if tip:
                self.app.hint = tip if inside else ""
                self.app._show_status()
            if normal:
                c.itemconfigure(normal[0], image=normal[2 if inside else 1], state="normal")
        def light(on: bool):
            if normal:
                c.itemconfigure(normal[0], image=normal[2 if on else 1], state="normal")
        self.items.append((c, tag, action, light, words))
        c.tag_bind(tag, "<Enter>", lambda _e: look(True))
        c.tag_bind(tag, "<Leave>", lambda _e: look(False))
        c.tag_bind(tag, "<ButtonRelease-1>", lambda _e: (c.configure(cursor=""), action()))

    @staticmethod
    def _parse_tip(text: str) -> tuple[str, list[tuple[str, str]]]:
        """Parse structured 'Title:\nKey: description' tooltips into (title, [(key, desc), ...])."""
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
        if not lines:
            return "", []
        title = ""
        if len(lines) > 1 and lines[0].endswith(":"):
            title, lines = lines[0], lines[1:]
        rows: list[tuple[str, str]] = []
        for ln in lines:
            if ": " in ln:
                k, v = ln.split(": ", 1)
                rows.append((k.strip() + ":", v.strip()))
            else:
                rows.append(("", ln))
        return title, rows

    def _show_tip(self, text: str, x: int, y: int) -> None:
        self._hide_tip()
        if not text:
            return
        bg, divider, muted = "#242426", "#36363a", "#d4d6dc"
        w = tk.Toplevel(self.app.root, bg=bg)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        frame = tk.Frame(w, bg=bg, bd=0, highlightthickness=0, padx=self.px(14), pady=self.px(11))
        frame.pack()
        title, rows = self._parse_tip(text)
        if title:
            tk.Label(frame, text=title, bg=bg, fg="#f3f4f6", font=self.fonts["bold"], anchor="w", justify="left").pack(fill="x", pady=(0, self.px(5)))
            tk.Frame(frame, bg=divider, height=1).pack(fill="x", pady=(0, self.px(6)))
        wrap = self.px(300)
        for idx, (k, v) in enumerate(rows):
            pad_b = self.px(5) if idx < len(rows) - 1 else 0
            if k:
                row_f = tk.Frame(frame, bg=bg)
                row_f.pack(fill="x", anchor="w", pady=(0, pad_b))
                tk.Label(row_f, text=f"{k} ", bg=bg, fg=BLUE, font=self.fonts["small"], anchor="nw", justify="left").pack(side="left", anchor="nw")
                tk.Label(row_f, text=v, bg=bg, fg=muted, font=self.fonts["small"], anchor="nw", justify="left", wraplength=wrap).pack(side="left", fill="x", expand=True)
            else:
                tk.Label(frame, text=v, bg=bg, fg=muted, font=self.fonts["small"], anchor="w", justify="left", wraplength=wrap).pack(fill="x", pady=(0, pad_b))
        w.update_idletasks()
        if not MAC and hasattr(desktop, "round_popup"):
            try:
                desktop.round_popup(desktop.handle(w), 0x404044, self.px(12))
            except Exception:
                pass
        tw, th = w.winfo_reqwidth(), w.winfo_reqheight()
        sx, sy, sr, sb = desktop.monitor_rect(x, y)
        px_x = min(max(x + self.px(12), sx + self.px(6)), max(sx + self.px(6), sr - tw - self.px(6)))
        px_y = y + self.px(16)
        if px_y + th > sb - self.px(6):
            px_y = max(sy + self.px(6), y - th - self.px(10))
        w.geometry(f"+{px_x}+{px_y}")
        self._tip_win = w

    def _hide_tip(self) -> None:
        if self._tip_win:
            try:
                self._tip_win.destroy()
            except Exception:
                pass
            self._tip_win = None

    def _row(self, c: tk.Canvas, y: int, tag: str, title: str, action, value: str = "", under: str = "", mark: str = "", on: str = BG, tip: str = "", info: str = "") -> int:
        """A line to click: what it is on the left, its value or a sign on the right, optional (i) hover tooltip, and maybe a smaller line under it."""
        px, h = self.px, self.px(46 if under else 34)
        look = lambda colour: self._on(self.wide - px(8), h, px(9), colour, on)
        plate = c.create_image(px(4), y, anchor="nw", image=look(on), tags=tag)
        right = self.wide - px(14)
        if mark:
            on_canvas(c, right, y + h / 2, mark, px(12), BLUE if mark == TICK else FAINT, anchor="e", tags=tag)
            right -= px(20)
        room = right - px(14)
        if value:
            shown = self._short(value, room - self.fonts["text"].measure(title) - px(28 if info else 14))
            c.create_text(right, y + h / 2, anchor="e", text=shown, fill=DIM, font=self.fonts["text"], tags=tag)
            room -= self.fonts["text"].measure(shown) + px(10)
        short_title = self._short(title, room - (px(20) if info else 0))
        c.create_text(px(14), y + (px(15) if under else h / 2), anchor="w", text=short_title, fill=INK, font=self.fonts["text"], tags=tag)
        if info:
            ix = px(14) + self.fonts["text"].measure(short_title) + px(10)
            iy = y + (px(15) if under else h / 2)
            itag = f"{tag}-info"
            on_canvas(c, ix, iy, INFO, px(12), FAINT, anchor="center", tags=(tag, itag))
            c.tag_bind(itag, "<Enter>", lambda e, t=info: self._show_tip(t, e.x_root, e.y_root))
            c.tag_bind(itag, "<Leave>", lambda _e: self._hide_tip())
        if under:
            c.create_text(px(14), y + px(32), anchor="w", text=self._short(under, room, "small"), fill=FAINT, font=self.fonts["small"], tags=tag)
        self._press(c, tag, action, (plate, look(on), look(OVER)), ", ".join(x for x in ("Transcription model" if tag == "ears-model" else title, value, under, "chosen" if mark == TICK else "") if x), tip=tip)
        return y + h

    def _on(self, w, h, radius, colour, ground):
        """A rounded shape on that background, drawn once and kept."""
        look = (w, h, radius, colour, ground)
        if look not in self.art:
            self.art[look] = self.app._plate(*look)
        return self.art[look]

    def _begin(self, page: str) -> None:
        self._hide_tip()
        if page != self.page or page in ("models", "key", "custom_key", "custom_memory", "custom_url"):
            self.fresh, self.heading, self.about = True, "", ""
            if page in ("models", "key", "custom_key", "custom_memory", "custom_url"):
                self.at.pop(page, None)
        self.page = page
        self.turn += 1
        self.items.clear()
        self.sought = ""
        if self.shown and self.app.root.focus_get() is self.field:
            self.app.card.focus_set()              # the arrow keys and Enter must not go to a field that is gone
        for c in (self.head, self.body):
            c.delete("all")
            c.configure(cursor="")
        self.field.delete(0, "end")
        self.field.configure(show="")

    def _end(self, head: int, body: int, most: int = 372) -> None:
        """Give both parts their height. A long list scrolls without overlapping the footer."""
        cap = self.px(most)
        try:
            scr = desktop.monitor_rect(self.app.x + self.app.wide // 2, self.app.y + self.app.high // 2)
            avail = (scr[3] - scr[1]) - self.app.high - (self.app.stats_high if self.app._stats_visible() else 0) - self.px(96)
            if avail >= self.px(260):
                cap = min(cap, avail)
        except Exception:
            pass
        self.length, self.view = body, min(body, max(self.px(120), cap - head))
        self.head.configure(height=max(1, head))
        self.body.configure(height=self.view, scrollregion=(0, 0, self.wide, max(body, self.view)))
        self.body.yview_moveto(0)
        self._thumb()
        self.high = head + self.view
        self.app._fit()
        self._light()
        if self.fresh and self.shown:
            self.fresh = False
            self.app._announce(". ".join(x.rstrip(".") for x in (self.heading or "Settings. Arrow keys to move, Enter to choose, Escape to go back", self.about, self._words()) if x))

    def _thumb(self) -> None:
        self.body.delete("thumb")
        if self.length > self.view:
            top, high = self.body.canvasy(0), max(self.px(24), self.view * self.view / self.length)
            y = top + (self.view - high) * top / (self.length - self.view)
            self.body.create_line(self.wide - self.px(2), y + self.px(3), self.wide - self.px(2), y + high - self.px(3), width=self.px(3), capstyle="round", fill="#8a8a8a", tags="thumb")

    def _wheel(self, event) -> None:
        if self.shown and self.length > self.view:
            notch = 1 if MAC and abs(event.delta) < 30 else 120        # what the older Tk of a Mac counts
            self.body.yview_scroll(round(-event.delta / notch * self.px(20 if notch == 1 else 60)), "units")
            self._thumb()

    def _two_fingers(self, event) -> None:
        down = event.delta & 0xFFFF
        if self.shown and self.length > self.view:
            self.body.yview_scroll(-(down - 0x10000 if down & 0x8000 else down), "units")
            self._thumb()

    def _title(self, text: str, key: bool = False) -> int:
        """The top of a page: back, where we are, and maybe the key."""
        c, px = self.head, self.px
        self.heading = text
        look = [self._on(px(28), px(28), px(14), colour, BG) for colour in (BG, OVER)]
        plate = c.create_image(px(4), px(3), anchor="nw", image=look[0], tags="back")
        on_canvas(c, px(18), px(17), BACK, px(12), INK, tags="back")
        self._press(c, "back", self.back, (plate, *look), "Back")
        c.create_text(px(40), px(17), anchor="w", text=self._short(text, self.wide - px(90), "bold"), fill=INK, font=self.fonts["bold"])
        if key:
            x = self.wide - px(32)
            plate = c.create_image(x, px(3), anchor="nw", image=look[0], tags="key")
            on_canvas(c, x + px(14), px(17), KEY, px(15), DIM, tags="key")
            self._press(c, "key", lambda: self.key(self.provider), (plate, *look), "Change the key")
        return px(38)

    def _input(self, y: int, hint: str) -> int:
        px = self.px
        self._plate(self.head, px(4), y, self.wide - px(8), px(34), px(9), PLATE)
        self.head.create_window(px(14), y + px(17), anchor="w", window=self.field, width=self.wide - px(28), height=px(22))
        self.hint = hint
        self._hint()
        self.field.focus_force()
        return y + px(34)

    def _hint(self) -> None:
        """What to type, shown in the empty field."""
        if not hasattr(self, "hint_label"):
            self.hint_label = tk.Label(self.field, bg=PLATE, fg=FAINT, font=self.fonts["text"], bd=0, padx=0, pady=0, cursor="xterm")
            self.hint_label.bind("<Button-1>", lambda _e: self.field.focus_force())
        self.hint_label.configure(text=self.hint)
        self.hint_label.place_forget() if self.field.get() else self.hint_label.place(x=2, rely=0.5, anchor="w")

    # --- the pages --------------------------------------------------------------------------
    def main(self) -> None:
        self._begin("main")
        self.ears = False
        app, c, px, model = self.app, self.body, self.px, self.app.model
        levels = (model.levels or []) if model else []
        waiting = bool(model and model.levels is None)
        note = self.note
        if not note and levels:
            if model and model.provider == "fireworks":
                note = "Fireworks reasoning_effort (Off disables thinking; ignored on non-reasoning models)."
            elif model and model.provider in ("groq", "ollama", "lmstudio", "custom"):
                note = f"Generic levels ({TITLES[model.provider]} does not list per-model efforts); ignored if unsupported."
            else:
                note = "Used for corrections, multi-step requests and retries."
        elif not note and waiting:
            note = "Looking up its thinking efforts\u2026"
        elif not note and model:
            note = "Claude sets this itself here. Through OpenRouter you can choose." if model.provider == "anthropic" else "This model has no thinking efforts to choose from."
        elif not note:
            note = "Choose a provider and add its key to begin."
        words = c.create_text(px(14), 0, anchor="nw", width=self.wide - px(28), text=note, font=self.fonts["small"], fill=BAD if self.bad else FAINT)
        tall = c.bbox(words)[3] - c.bbox(words)[1]
        group = px(4) + 2 * px(34) + px(30) + (px(34) if levels else 0) + tall + px(10)
        self._plate(c, 0, 0, self.wide, group, px(11), PLATE)
        y = px(4)
        y = self._row(c, y, "provider", "Provider", self.providers, TITLES[model.provider] if model else "Choose", mark=NEXT, on=PLATE)
        y = self._row(c, y, "model", "Model", lambda: self.models(model.provider) if model else self.providers(),
                      model.title if model else "None yet", mark=NEXT, on=PLATE, tip=model.title if model else "")
        c.create_text(px(14), y + px(16), anchor="w", text="Thinking effort", fill=INK, font=self.fonts["text"])
        y += px(30)
        if levels:
            now = models.nearest(model.effort or "none", levels)
            names, w, h = NAMES if len(levels) <= 5 else SHORT, (self.wide - px(20)) // len(levels), px(28)
            for n, level in enumerate(levels):
                x, tag, chosen = px(10) + n * w, f"level-{level}", level == now and not model.refused
                usual, bright = (self._on(w - px(3), h, px(8), colour, PLATE) for colour in ((BLUE, BLUE) if chosen else ("#5f5f5f", "#777777")))
                plate = c.create_image(x + px(1.5), y, anchor="nw", image=usual, tags=tag)
                c.create_text(x + w / 2, y + h / 2, text=names[level], fill=DARK if chosen else INK, font=self.fonts["small"], tags=tag)
                self._press(c, tag, lambda e=level: self.effort(e), (plate, usual, bright), f"Thinking effort {NAMES[level]}" + (", chosen" if chosen else ""))
            y += px(34)
        c.coords(words, px(14), y)
        c.tag_raise(words)
        y = self._hearing(group + px(6)) + px(6)

        def after(action):
            return lambda: (self.close(), action())
        y = self._row(c, y, "voice", "Voice", self.voices, voice.voice_title(app.voice), mark=NEXT)
        y = self._row(c, y, "mic", "Turn the mic off when quiet", self.mic, self._minutes(app.mic_minutes), mark=NEXT)
        y = self._row(c, y, "subtitles", "Subtitles when I ask something", lambda: (app.toggle_subtitles(), self.main()), "On" if app.subtitles else "Off")
        y = self._row(c, y, "reader", "Screen reader support", lambda: (app.toggle_screen_reader(), self.main()), "On" if app.screen_reader else "Off")
        y = self._row(c, y, "advanced", "Advanced & API settings", self.advanced, mark=NEXT)
        upd_val = f"Update {app.update_info.tag}" if app.update_info and updater.is_newer(app.update_info.tag) else updater.VERSION
        y = self._row(c, y, "updates", "Check for updates", self.updates, upd_val, mark=NEXT)
        if self.keys:                       # with the mouse, these are the buttons on the bar
            y = self._row(c, y, "listen", "Microphone", lambda: (app.toggle_mic(), self.main()), "On" if app.ear and app.ear.on else "Off")
            y = self._row(c, y, "speak", "Speak the answers", lambda: (app.toggle_speaker(), self.main()), "On" if app.speaker else "Off")
        y = self._row(c, y, "chat", "Hide the chat" if app.opened else "Show the chat", after(app.toggle_chat))
        y = self._row(c, y, "new", "New chat", after(app.new_chat))
        saved_n = len(models.list_chat_history())
        y = self._row(c, y, "history", "Chat history", self.chat_history, f"{saved_n} saved" if saved_n else "Empty", mark=NEXT)
        y = self._row(c, y, "home", "Move back to the top centre", after(app.move_home))
        y = self._row(c, y, "quit", "Close Sightline", app.quit)
        self._end(0, y + px(6), 680)

    def _hearing(self, top: int) -> int:
        """The second plate: who writes down speech."""
        c, px, spec = self.body, self.px, self.app.hearing()
        provider = spec.partition(":")[0]
        note = self.ears_note or ("Words appear while you speak." if models.listens_live(spec) else f"Free, and your voice stays on this {PC}." if spec == PC_EARS else "Only this service hears you.")
        words = c.create_text(px(14), 0, anchor="nw", width=self.wide - px(28), text=note, font=self.fonts["small"], fill=BAD if self.ears_bad else FAINT)
        tall = c.bbox(words)[3] - c.bbox(words)[1]
        high = px(4) + 2 * px(34) + tall + px(10)
        self._plate(c, 0, top, self.wide, high, px(11), PLATE)
        y = self._row(c, top + px(4), "ears-provider", "Transcription", lambda: self.providers(True), TITLES.get(provider, "Choose"), mark=NEXT, on=PLATE)
        y = self._row(c, y, "ears-model", "Model", lambda: self.models(provider, True) if provider in SPEECH and self._has_key(provider) else self.providers(True),
                      (EARS.get("title") if EARS.get("model") == spec else "") or models.speech_title(spec) or "None yet", mark=NEXT, on=PLATE)
        c.coords(words, px(14), y)
        c.tag_raise(words)
        return top + high

    @staticmethod
    def _minutes(n: int) -> str:
        return f"{n} min" if n else "Never"

    def _cycle_env(self, key: str, values: tuple[str, ...], default: str) -> None:
        now = CONFIG.get(key, default)
        nxt = values[(values.index(now) + 1) % len(values)] if now in values else values[0]
        if nxt == default:
            models.unset_env(key)
        else:
            models.save_env(key, nxt)
        if key == "SIGHTLINE_VISION" and self.app.model:
            p = provider_of(self.app.model.provider)
            self.app.model.vision = p.vision and nxt != "never"
        self.advanced()

    def _toggle_env(self, key: str) -> None:
        if CONFIG.get(key) == "1":
            models.unset_env(key)
        else:
            models.save_env(key, "1")
        self.advanced()

    def advanced(self) -> None:
        """All .env options editable in the GUI without touching files."""
        self._begin("advanced")
        self.ears = False
        head, c, px, y = self._title("Advanced & API settings"), self.body, self.px, 0
        vision_labels = {"auto": "When needed", "always": "Always", "never": "Never"}
        prompt_labels = {"auto": "Auto", "short": "Short", "full": "Full"}
        mem_labels = {"450000": "450k tokens", "200000": "200k tokens", "128000": "128k tokens", "64000": "64k tokens"}
        vis = CONFIG.get("SIGHTLINE_VISION", "auto")
        prm = CONFIG.get("SIGHTLINE_PROMPT", "auto")
        mem = (CONFIG.get("SIGHTLINE_MEMORY") or "auto").strip().lower()
        m_ctx = getattr(self.app.model, "context", 0) if self.app.model else 0
        disp_max, _, is_auto = cache.resolve_memory_limit(m_ctx, mem)
        mem_disp = f"Auto ({cache._fmt_tok(disp_max)})" if is_auto else mem_labels.get(mem, f"{int(mem)//1000}k tokens" if mem.isdigit() and int(mem) >= 1000 else f"{mem} tokens")
        y = self._row(c, y, "adv-vision", "Vision screenshots", lambda: self._cycle_env("SIGHTLINE_VISION", ("auto", "always", "never"), "auto"), vision_labels.get(vis, vis),
                      info="Vision screenshots:\nWhen needed: Only sends screenshots when Sightline cannot read a button or page (saves cost).\nAlways: Sends a screenshot on every step (higher accuracy, uses more tokens).\nNever: Reads screen text and buttons only, without sending screenshots.")
        has_custom = bool(models.load_custom_prompt() or models.load_system_override())
        prm_disp = prompt_labels.get(prm, prm) + (" + Custom" if has_custom else "")
        y = self._row(c, y, "adv-prompt", "Instruction prompt", self.prompt_settings, prm_disp, mark=NEXT,
                      info="Instruction prompt:\nAuto: Picks short or full instructions based on your model's size.\nShort / Full: Force compact or detailed instructions for every model.\nCustom rules: View the built-in prompt or add your own personal instructions.")
        y = self._row(c, y, "adv-memory", "Chat memory", self.custom_memory, mem_disp, mark=NEXT,
                      info="Chat memory:\nAuto: Automatically matches your chosen model's full context limit.\nPresets / Custom: Set a manual token limit (e.g. 64k, 128k, 200k) to control API cost.\nCompaction: Summarizes older turns automatically once memory reaches 80% full.")
        y = self._row(c, y, "adv-backups", "Free fallback models", lambda: self._toggle_env("SIGHTLINE_BACKUPS"), "On" if CONFIG.get("SIGHTLINE_BACKUPS") == "1" else "Off",
                      info="Free fallback models:\nOn: If a free OpenRouter model is busy, automatically switches to free Google Gemma backups.\nOff: Only uses the exact model you selected.")
        y = self._row(c, y, "adv-adaptive", "Adaptive vision FPS", lambda: self._toggle_env("SIGHTLINE_ADAPTIVE_FPS"), "On" if CONFIG.get("SIGHTLINE_ADAPTIVE_FPS") == "1" else "Off",
                      info="Adaptive vision FPS:\nOn: Sends live screen updates up to 3 times per second during fast tasks (uses more tokens).\nOff: Only checks the screen between steps (recommended for everyday use).")
        y = self._row(c, y, "adv-idle", "Idle screen sampling", lambda: self._toggle_env("SIGHTLINE_IDLE_FPS"), "On" if CONFIG.get("SIGHTLINE_IDLE_FPS") == "1" else "Off",
                      info="Idle screen sampling:\nOn: Watches the active window locally while idle so visual reactions start faster.\nOff: Saves CPU and RAM when you are not running a task (recommended).\nPrivacy: Idle frames stay in memory only and are never uploaded.")
        y = self._row(c, y, "adv-syskeys", f"Use {PC} system keys", lambda: self._toggle_env("SIGHTLINE_USE_SYSTEM_KEYS"), "On" if CONFIG.get("SIGHTLINE_USE_SYSTEM_KEYS") == "1" else "Off",
                      info=f"System environment keys:\nOn: Lets Sightline read API keys already saved in your {PC} environment variables.\nOff: Only uses keys you enter directly inside Sightline (recommended for privacy).")
        y = self._row(c, y, "adv-custom-url", "Custom endpoint URL", self.custom_url, "Saved" if CONFIG.get("SIGHTLINE_BASE_URL") else "Not set", mark=NEXT,
                      info="Custom endpoint URL:\nPurpose: Connect Sightline to any custom OpenAI-compatible server (e.g. https://host/v1).\nUsage: Click to set, edit, or clear your custom server address.")
        y = self._row(c, y, "adv-custom-key", "Custom endpoint API key", self.custom_key, "Saved" if CONFIG.get("SIGHTLINE_API_KEY") else "Not set", mark=NEXT,
                      info="Custom endpoint API key:\nPurpose: Key used to sign in to your custom server URL.\nSecurity: Stored encrypted on your PC, never in plain text.")
        cm_labels = {"clean": "Clean (OpenAI)", "auto": "Auto", "anthropic": "Anthropic", "fireworks": "Fireworks"}
        cm = cache.active_custom_cache_mode(CONFIG)
        y = self._row(c, y, "adv-custom-cache", "Custom cache mode", lambda: self._cycle_env("SIGHTLINE_CACHE_MODE", ("clean", "auto", "anthropic", "fireworks"), "clean"), cm_labels.get(cm, cm),
                      info="Custom cache mode:\nClean: Standard request with no extra headers (safest for Ollama, LM Studio, vLLM, and relays).\nAuto: Detects the provider automatically from the URL.\nAnthropic / Fireworks: Sends vendor-specific prompt caching hints for compatible relays.")
        st = self.app.local_model_status()
        tot_mb = (st["stt_disk"] + st["tts_disk"]) / (1024 * 1024)
        in_ram = sum([st["stt_loaded"], st["tts_loaded"]])
        loc_disp = f"{in_ram} in RAM" if in_ram else (f"{tot_mb:.0f} MB on disk" if tot_mb >= 1 else "Not downloaded")
        y = self._row(c, y, "adv-local", "Local models (STT & TTS)", self.local_models, loc_disp, mark=NEXT,
                      info="Local AI models:\nOverview: View memory and disk usage for offline speech-to-text and voice models.\nUnload: Free RAM right away without deleting downloaded files.\nDelete: Remove local model files from disk completely.")
        cur_labels = {"dual": "Dual cursor (Strict)", "keep": "Keep mine (UIA + PostMsg + snap)", "snap": "Snap-back only", "glide": "Normal (glide)"}
        cur = CONFIG.get("SIGHTLINE_CURSOR_MODE", "dual")
        y = self._row(c, y, "adv-cursor", "Mouse cursor", lambda: self._cycle_env("SIGHTLINE_CURSOR_MODE", ("dual", "keep", "snap", "glide"), "dual"), cur_labels.get(cur, cur),
                      info="Mouse cursor:\nDual cursor (Strict): Works 100% in the background with your 2nd virtual cursor and never steals your real mouse or focus.\nKeep mine: Tries background UIA and PostMessage first, and only snaps your mouse back as a last resort when idle.\nSnap-back only: Always clicks visually, then returns your mouse right away.\nNormal: Visibly moves your mouse cursor across the screen to click.")
        ghost_on = CONFIG.get("SIGHTLINE_GHOST_CURSOR", "1") != "0"
        y = self._row(c, y, "adv-ghost", "Show virtual cursor in UIA mode", lambda: (models.save_env("SIGHTLINE_GHOST_CURSOR", "0" if ghost_on else "1"), self.advanced()), "On" if ghost_on else "Off",
                      info="Virtual ghost cursor:\nOn: Glides a Mirage ghost pointer and ripple across targets where Sightline clicks or types without touching your mouse.\nOff: Runs silently in the background with no cursor animation.")
        ghost_lbl_on = CONFIG.get("SIGHTLINE_GHOST_LABEL", "1") != "0"
        y = self._row(c, y, "adv-ghost-label", "Ghost cursor name tag", lambda: (models.save_env("SIGHTLINE_GHOST_LABEL", "0" if ghost_lbl_on else "1"), self.advanced()), "On" if ghost_lbl_on else "Off",
                      info="Ghost cursor name tag:\nOn: Shows a small 'Sightline' badge next to the virtual ghost cursor so you can tell it apart from your real mouse.\nOff: Shows only the gliding Mirage ghost cursor without a text label.")
        glow_on = CONFIG.get("SIGHTLINE_WINDOW_GLOW", "1") != "0"
        y = self._row(c, y, "adv-glow", "Glow controlled window", lambda: (models.save_env("SIGHTLINE_WINDOW_GLOW", "0" if glow_on else "1"), self.advanced()), "On" if glow_on else "Off",
                      info="Glow controlled window:\nOn: Frames the app Sightline is currently controlling with a subtle pulsing cyan-to-violet glow border (click-through and invisible to screenshots).\nOff: Hides the active window border glow.")
        y = self._row(c, y, "adv-stats", "Show session stats", lambda: (self.app.toggle_show_stats(), self.advanced()), "On" if self.app.show_stats else "Off",
                      info="Session stats bar:\nOn: Shows turns, speed (tok/s), token usage, cache hit %, and context used at the bottom of the card.\nOff: Hides the bottom stats bar for a cleaner look.")
        y = self._row(c, y, "adv-folder", "Open data folder", lambda: desktop.open_path(str(models.ROOT)), under=str(models.ROOT),
                      info="Sightline data folder:\nSettings: Stores your preferences, window layout, and encrypted API key vault.\nHistory & Models: Stores saved chats, logs, and optional offline speech/voice models.")
        self._end(head, y, 600)

    def custom_memory(self, problem: str = "") -> None:
        """Choose Auto (follow model context), a preset, or enter a custom chat memory token limit."""
        self.wants = "SIGHTLINE_MEMORY"
        self._begin("custom_memory")
        y = self._title("Chat memory (tokens)")
        now = (CONFIG.get("SIGHTLINE_MEMORY") or "auto").strip().lower()
        m_ctx = getattr(self.app.model, "context", 0) if self.app.model else 0
        disp_max, _, is_auto = cache.resolve_memory_limit(m_ctx, now)
        cur_desc = f"Auto ({cache._fmt_tok(disp_max)})" if is_auto else f"{now} tokens"
        self.about = words = problem or f"Current: {cur_desc}. Pick Auto to follow each model's real context window, or enter a manual budget (8000–2000000)."
        self.heading += ". Type a token limit, then press Enter"
        y = self._input(y, "e.g. 128000")
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if problem else FAINT)
        y2 = self.body.bbox(item)[3] + self.px(10)
        w, h = self.wide - self.px(8), self.px(34)
        usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
        plate = self.body.create_image(self.px(4), y2, anchor="nw", image=usual, tags="save")
        self.body.create_text(self.wide / 2, y2 + h / 2, text="Save custom value", fill=DARK, font=self.fonts["bold"], tags="save")
        self._press(self.body, "save", self._entered, (plate, usual, bright), "Save custom value")
        y3 = y2 + h + self.px(8)
        def _pick_mem(v: str) -> None:
            if v == "auto":
                models.unset_env("SIGHTLINE_MEMORY")
            else:
                models.save_env("SIGHTLINE_MEMORY", v)
            if hasattr(self.app, "_refresh_ctx_max"):
                self.app._refresh_ctx_max()
            self.advanced()
        presets = (
            ("auto", f"Auto (Follow model context · {cache._fmt_tok(m_ctx or cache.DEFAULT_CONTEXT)})"),
            ("64000", "64k tokens (lightweight)"),
            ("128000", "128k tokens"),
            ("200000", "200k tokens"),
            ("450000", "450k tokens"),
        )
        for val, lbl in presets:
            active = is_auto if val == "auto" else (not is_auto and now == val)
            y3 = self._row(self.body, y3, f"mem-{val}", lbl, lambda v=val: _pick_mem(v), mark=TICK if active else "")
        self._end(y, y3 + self.px(4))


    def prompt_settings(self) -> None:
        """Choose prompt size, view the built-in system prompt, or edit custom instructions."""
        self._begin("prompt_settings")
        self.ears = False
        head, c, px, y = self._title("Instruction prompt"), self.body, self.px, 0
        now = CONFIG.get("SIGHTLINE_PROMPT", "auto")
        for val, lbl, sub in (
            ("auto", "Auto (default)", "Short for local/small models, full for large models"),
            ("short", "Short", "Compact prompt — saves input tokens"),
            ("full", "Full", "Complete instructions with all rules"),
        ):
            y = self._row(c, y, f"prm-{val}", lbl,
                          lambda v=val: (models.unset_env("SIGHTLINE_PROMPT") if v == "auto" else models.save_env("SIGHTLINE_PROMPT", v), self.prompt_settings()),
                          under=sub, mark=TICK if now == val else "")
        has_extra = bool(models.load_custom_prompt())
        has_over = bool(models.load_system_override())
        edit_sub = ("Custom instructions active" if has_extra else "No custom instructions yet") + (" · System override active" if has_over else "")
        y = self._row(c, y, "prm-edit", "View & edit instructions", self._open_prompt_editor, mark=NEXT, under=edit_sub,
                      info="Prompt editor:\nBuilt-in: Read the default instructions Sightline follows.\nCustom rules: Add extra rules that always apply to your tasks.\nOverride: Replace the full system prompt if you want complete control.")
        if has_extra or has_over:
            y = self._row(c, y, "prm-reset", "Reset custom instructions",
                          lambda: (models.save_custom_prompt(""), models.save_system_override(""), self.prompt_settings()),
                          under="Restores the built-in default prompt")
        self._end(head, y + px(4), 460)

    def _open_prompt_editor(self) -> None:
        from . import agent as _agent, brief as _brief
        if getattr(self, "_prompt_win", None) is not None:
            try:
                if self._prompt_win.winfo_exists():
                    self._prompt_win.lift()
                    self._prompt_win.focus_force()
                    return
            except tk.TclError:
                pass
        win = tk.Toplevel(self.app.root)
        win.title("Sightline — Instruction Prompt Editor")
        win.configure(bg="#202124")
        win.geometry("760x560")
        win.minsize(520, 380)
        win.attributes("-topmost", True)
        self._prompt_win = win

        mode = tk.StringVar(value="custom")
        top = tk.Frame(win, bg="#202124", padx=12, pady=10)
        top.pack(fill="x")
        tk.Label(top, text="Instruction Prompt Editor", bg="#202124", fg="#ffffff", font=self.fonts["bold"]).pack(side="left")

        tabs = tk.Frame(win, bg="#202124", padx=12)
        tabs.pack(fill="x")
        info_lbl = tk.Label(win, text="", bg="#202124", fg="#9aa0a6", font=self.fonts["small"], anchor="w", justify="left", wraplength=720)
        info_lbl.pack(fill="x", padx=12, pady=(4, 6))

        body = tk.Frame(win, bg="#202124", padx=12)
        body.pack(fill="both", expand=True)
        sb = tk.Scrollbar(body)
        sb.pack(side="right", fill="y")
        txt = tk.Text(body, bg="#2b2d30", fg="#e8eaed", insertbackground="#ffffff", relief="flat",
                      font=("Consolas", 10), wrap="word", undo=True, yscrollcommand=sb.set, padx=10, pady=8)
        txt.pack(side="left", fill="both", expand=True)
        sb.configure(command=txt.yview)

        status_lbl = tk.Label(win, text="", bg="#202124", fg="#81c995", font=self.fonts["small"], anchor="w")
        status_lbl.pack(fill="x", padx=12, pady=(4, 0))

        def load_tab(which: str) -> None:
            mode.set(which)
            b_cust.configure(bg=BLUE if which == "custom" else "#3c4043", fg=DARK if which == "custom" else "#e8eaed")
            b_sys.configure(bg=BLUE if which == "system" else "#3c4043", fg=DARK if which == "system" else "#e8eaed")
            txt.delete("1.0", "end")
            if which == "custom":
                info_lbl.configure(text="Custom instructions appended to the end of Sightline's built-in prompt (safe to edit, survives updates). Leave blank to disable.")
                txt.insert("1.0", models.load_custom_prompt())
            else:
                over = models.load_system_override()
                info_lbl.configure(text="Full built-in system prompt (keep {coords} placeholder intact). Saving here overrides the default prompt; click Reset to restore default.")
                default_txt = _brief.SYSTEM if CONFIG.get("SIGHTLINE_PROMPT") == "short" else _agent.SYSTEM
                txt.insert("1.0", over or default_txt)
            status_lbl.configure(text="")

        b_cust = tk.Button(tabs, text="Custom instructions (appended)", bd=0, padx=10, pady=5, cursor="hand2",
                           font=self.fonts["small"], command=lambda: load_tab("custom"))
        b_sys = tk.Button(tabs, text="Full system prompt (view / override)", bd=0, padx=10, pady=5, cursor="hand2",
                          font=self.fonts["small"], command=lambda: load_tab("system"))
        b_cust.pack(side="left", padx=(0, 8))
        b_sys.pack(side="left")

        btns = tk.Frame(win, bg="#202124", padx=12, pady=10)
        btns.pack(fill="x")

        def do_save():
            val = txt.get("1.0", "end").strip()
            if mode.get() == "custom":
                models.save_custom_prompt(val)
                status_lbl.configure(text="Saved custom instructions." if val else "Cleared custom instructions.", fg="#81c995")
            else:
                default_txt = (_brief.SYSTEM if CONFIG.get("SIGHTLINE_PROMPT") == "short" else _agent.SYSTEM).strip()
                if not val or val == default_txt:
                    models.save_system_override("")
                    status_lbl.configure(text="Using default built-in system prompt.", fg="#81c995")
                else:
                    models.save_system_override(val)
                    status_lbl.configure(text="Saved full system prompt override.", fg="#81c995")
            if self.shown and self.page == "prompt_settings":
                self.prompt_settings()

        def do_reset():
            if mode.get() == "custom":
                models.save_custom_prompt("")
                load_tab("custom")
                status_lbl.configure(text="Cleared custom instructions.", fg="#81c995")
            else:
                models.save_system_override("")
                load_tab("system")
                status_lbl.configure(text="Restored built-in default system prompt.", fg="#81c995")
            if self.shown and self.page == "prompt_settings":
                self.prompt_settings()

        tk.Button(btns, text="Save", bg=BLUE, fg=DARK, bd=0, padx=16, pady=6, cursor="hand2", font=self.fonts["bold"], command=do_save).pack(side="right")
        tk.Button(btns, text="Close", bg="#3c4043", fg="#e8eaed", bd=0, padx=14, pady=6, cursor="hand2", font=self.fonts["small"], command=win.destroy).pack(side="right", padx=(0, 8))
        tk.Button(btns, text="Reset to default", bg="#5a3636", fg="#ffd2d2", bd=0, padx=12, pady=6, cursor="hand2", font=self.fonts["small"], command=do_reset).pack(side="left")
        load_tab("custom")

    def local_models(self, note: str = "") -> None:
        """View RAM/disk usage of local Moonshine STT and Kokoro TTS, unload from RAM, or delete from disk."""
        self._begin("local_models")
        self.ears = False
        head, c, px, y = self._title("Local models (STT & TTS)"), self.body, self.px, 0
        st = self.app.local_model_status()
        stt_mb = st["stt_disk"] / (1024 * 1024)
        tts_mb = st["tts_disk"] / (1024 * 1024)
        stt_state = ("In RAM · " if st["stt_loaded"] else "") + (f"{stt_mb:.1f} MB on disk" if st["stt_disk"] else "Not downloaded")
        tts_state = ("In RAM · " if st["tts_loaded"] else "") + (f"{tts_mb:.1f} MB on disk" if st["tts_disk"] else "Not downloaded")
        y = self._row(c, y, "lm-stt-unload", "Moonshine Tiny (Local STT)",
                      lambda: (self.app.unload_local_model("stt"), self.local_models("Unloaded Moonshine STT from RAM.")),
                      "Unload RAM" if st["stt_loaded"] else "Idle", under=stt_state,
                      info="Moonshine Tiny (Offline Speech-to-Text):\nSize: About 28 MB on disk; runs 100% on your PC with no API key.\nMemory: Automatically unloads from RAM when you switch Transcription to a cloud API.")
        if st["stt_disk"]:
            y = self._row(c, y, "lm-stt-del", "Delete Moonshine files from disk",
                          lambda: self.local_models(f"Deleted {self.app.delete_local_model('stt') / (1024*1024):.1f} MB (Moonshine STT)."),
                          under="Re-downloads automatically if you pick This PC again")
        y = self._row(c, y, "lm-tts-unload", "Kokoro (Local TTS voice)",
                      lambda: (self.app.unload_local_model("tts"), self.local_models("Unloaded Kokoro TTS from RAM.")),
                      "Unload RAM" if st["tts_loaded"] else "Idle", under=tts_state,
                      info="Kokoro (Offline Neural Voices):\nSize: About 110 MB on disk; natural voices running 100% on your PC.\nMemory: Automatically unloads from RAM when you switch Voice to Built-in or a cloud voice.")
        if st["tts_disk"]:
            y = self._row(c, y, "lm-tts-del", "Delete Kokoro files from disk",
                          lambda: self.local_models(f"Deleted {self.app.delete_local_model('tts') / (1024*1024):.1f} MB (Kokoro TTS)."),
                          under="Switches Voice to Built-in if Kokoro was active")
        y = self._row(c, y, "lm-trim", "Trim app RAM now",
                      lambda: (self.app.unload_local_model("all"), self.local_models("Unloaded local models and trimmed RAM.")),
                      under="Releases unused ONNX & Python working-set memory")
        msg = note or "Switching Transcription or Voice to an API / Built-in automatically unloads local ONNX models from RAM."
        item = c.create_text(px(14), y + px(6), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=FAINT, text=msg)
        self._end(head, c.bbox(item)[3] + px(8), 480)

    def custom_url(self, problem: str = "") -> None:
        """Edit or clear SIGHTLINE_BASE_URL for custom OpenAI-compatible endpoints."""
        self.wants = "SIGHTLINE_BASE_URL"
        self._begin("custom_url")
        y = self._title("Custom endpoint URL")
        now = CONFIG.get("SIGHTLINE_BASE_URL", "")
        self.about = words = problem or (f"Current: {now}" if now else "Enter the base URL of any OpenAI-compatible API (must start with https:// or http://).")
        self.heading += ". Type the address, then press Enter"
        y = self._input(y, "https://example.com/v1")
        if now and not problem:
            self.field.insert(0, now)
            self._hint()
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if problem else FAINT)
        y2 = self.body.bbox(item)[3] + self.px(10)
        w, h = self.wide - self.px(8), self.px(34)
        usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
        plate = self.body.create_image(self.px(4), y2, anchor="nw", image=usual, tags="save")
        self.body.create_text(self.wide / 2, y2 + h / 2, text="Save", fill=DARK, font=self.fonts["bold"], tags="save")
        self._press(self.body, "save", self._entered, (plate, usual, bright), "Save")
        y3 = y2 + h + self.px(6)
        if now:
            y3 = self._row(self.body, y3, "clear-custom-url", "Clear saved URL", lambda: (models.unset_env("SIGHTLINE_BASE_URL"), self.advanced()))
        self._end(y, y3 + self.px(4))

    def custom_key(self, problem: str = "") -> None:
        """Set or clear SIGHTLINE_API_KEY for a custom OpenAI-compatible address."""
        self.wants = "SIGHTLINE_API_KEY"
        self._begin("custom_key")
        y = self._title("Custom endpoint API key")
        self.field.configure(show="\u2022")
        self.about = words = problem or "Optional Bearer token sent to your custom address. Leave empty and click Clear to remove it."
        self.heading += ". Paste your custom API key, then press Enter"
        y = self._input(y, "Paste custom API key")
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if problem else FAINT)
        y2 = self.body.bbox(item)[3] + self.px(10)
        w, h = self.wide - self.px(8), self.px(34)
        usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
        plate = self.body.create_image(self.px(4), y2, anchor="nw", image=usual, tags="save")
        self.body.create_text(self.wide / 2, y2 + h / 2, text="Save", fill=DARK, font=self.fonts["bold"], tags="save")
        self._press(self.body, "save", self._entered, (plate, usual, bright), "Save")
        y3 = y2 + h + self.px(6)
        if CONFIG.get("SIGHTLINE_API_KEY"):
            y3 = self._row(self.body, y3, "clear-custom-key", "Clear saved key", lambda: (models.unset_env("SIGHTLINE_API_KEY"), self.advanced()))
        self._end(y, y3 + self.px(4))

    def updates(self, refresh: bool = False) -> None:
        """Check skyzea1/sightline for a newer Sightline.exe and update in place."""
        self._begin("updates")
        self.ears = False
        head, c, px, y = self._title("Updates"), self.body, self.px, 0
        info = self.app.update_info
        has_new = bool(info and updater.is_newer(info.tag))
        if refresh or (info is None and not self.update_note and not self.updating):
            self.update_note, self.update_bad = "Checking GitHub releases\u2026", False
            self._check_updates_now()
        status = self.update_note or (
            f"Version {info.tag} is available ({max(1, info.size // 1_000_000)} MB)." if has_new
            else f"You are up to date ({updater.VERSION})."
        )
        msg = c.create_text(px(14), px(6), anchor="nw", width=self.wide - px(28),
                            text=f"Current: {updater.VERSION}  \u00b7  {updater.REPO}\n{status}",
                            font=self.fonts["small"], fill=BAD if self.update_bad else FAINT)
        y = c.bbox(msg)[3] + px(10)
        if self.updating:
            bar_w, bar_h = self.wide - px(28), px(6)
            track = self._on(bar_w, bar_h, bar_h // 2, "#3a3a3d", BG)
            c.create_image(px(14), y, anchor="nw", image=track)
            fill_w = max(bar_h, round(bar_w * max(0.04, min(1.0, self.update_pct))))
            fill_img = self._on(fill_w, bar_h, bar_h // 2, BLUE, "#3a3a3d")
            c.create_image(px(14), y, anchor="nw", image=fill_img)
            y += bar_h + px(10)
        else:
            y += px(2)
        if has_new and not self.updating:
            w, h = self.wide - px(8), px(34)
            usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
            plate = c.create_image(px(4), y, anchor="nw", image=usual, tags="do-update")
            label = f"Update to {info.tag} & Restart" if models.FROZEN else f"Open {info.tag} on GitHub"
            c.create_text(self.wide / 2, y + h / 2, text=label, fill=DARK, font=self.fonts["bold"], tags="do-update")
            action = self._install_update if models.FROZEN else (lambda u=info.page_url: desktop.open_path(u))
            self._press(c, "do-update", action, (plate, usual, bright), label)
            y += h + px(8)
        if not self.updating:
            y = self._row(c, y, "recheck", "Check again", lambda: self.updates(refresh=True))
            if info:
                y = self._row(c, y, "open-rel", "View release on GitHub", lambda u=info.page_url: desktop.open_path(u))
        self._end(head, y + px(4), 420)

    def _check_updates_now(self) -> None:
        turn = self.turn
        def work():
            try:
                info = updater.check()
                err = ""
            except Exception as e:
                info, err = None, f"Check failed: {str(e)[:120]}"
            def show():
                if info:
                    self.app.update_info = info
                    if updater.is_newer(info.tag):
                        self.app.button_settings.hint = f"Update {info.tag} available"
                self.update_note, self.update_bad = err, bool(err)
                if self.shown and self.page == "updates" and self.turn == turn:
                    self.updates()
            self.app.ui.put(show)
        threading.Thread(target=work, daemon=True).start()

    def _install_update(self) -> None:
        info = self.app.update_info
        if not info or self.updating:
            return
        self.updating = True
        self.update_pct = 0.02
        self.update_note, self.update_bad = f"Starting download of {info.tag}\u2026", False
        self.updates()

        def set_state(text: str | None = None, pct: float | None = None, bad: bool = False):
            def ui():
                if text is not None:
                    self.update_note = text
                if pct is not None:
                    self.update_pct = pct
                self.update_bad = bad
                if self.shown and self.page == "updates":
                    self.updates()
            self.app.ui.put(ui)

        def work():
            try:
                exe = Path(sys.executable).resolve()
                staged = updater.download_and_verify(
                    info,
                    exe,
                    progress=lambda t: set_state(text=t, bad=False),
                    on_pct=lambda p: set_state(pct=p, bad=False),
                )
                is_setup = staged.name.lower().endswith("-setup.exe")
                msg_apply = f"Installing {info.tag}\u2026 Sightline will reopen automatically." if is_setup else f"Applying {info.tag} and restarting\u2026"
                set_state(text=msg_apply, pct=1.0, bad=False)
                updater.apply_and_restart(staged, exe)
                self.app.ui.put(self.app.quit)
            except Exception as e:
                def fail():
                    self.updating = False
                    self.update_pct = 0.0
                    self.update_note, self.update_bad = f"Update failed: {str(e)[:160]}", True
                    if self.shown and self.page == "updates":
                        self.updates()
                self.app.ui.put(fail)
        threading.Thread(target=work, daemon=True).start()

    def chat_history(self, note: str = "") -> None:
        r"""Browse, reopen, or clear saved chats stored locally in %LOCALAPPDATA%\Sightline\chats."""
        self._begin("chat_history")
        self.ears = False
        head, c, px, y = self._title("Chat history"), self.body, self.px, 0
        self.app._save_current_chat()
        items = models.list_chat_history()
        for idx, item in enumerate(items):
            cid = item["id"]
            sub = f"{item['updated']} · {item['count']} msg" if item["updated"] else f"{item['count']} msg"
            is_cur = cid == self.app.chat_id
            y = self._row(
                c, y, f"ch-{idx}", item["title"],
                lambda i=cid: (self.close(), self.app.load_saved_chat(i)),
                under=sub, mark=TICK if is_cur else "", tip=item["title"],
            )
        if not items:
            empty = c.create_text(px(14), y + px(8), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=FAINT,
                                  text="No saved chats yet. Chats save automatically after each reply and when you click New chat.")
            y = c.bbox(empty)[3] + px(10)
        y = self._row(c, y, "ch-folder", "Open chats folder",
                      lambda: (models.CHATS_DIR.mkdir(parents=True, exist_ok=True), desktop.open_path(str(models.CHATS_DIR))),
                      under=str(models.CHATS_DIR))
        if items:
            y = self._row(c, y, "ch-clear", "Clear all chat history",
                          lambda: (models.delete_chat_history(), self.chat_history("Cleared saved chat history.")),
                          under="Deletes saved JSON chat files from this PC")
        msg = note or "Click any saved chat to reopen it and continue the conversation."
        foot = c.create_text(px(14), y + px(6), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=FAINT, text=msg)
        self._end(head, c.bbox(foot)[3] + px(8), 480)

    def mic(self) -> None:
        """After how many quiet minutes the microphone turns itself off."""
        self._begin("mic")
        self.ears = False
        head, c, px, y = self._title("Turn the mic off when quiet"), self.body, self.px, 0
        for n in self.app.MIC_MINUTES:
            y = self._row(c, y, f"mic-{n}", f"After {n} minutes" if n else "Never", lambda n=n: (self.app.set_mic_minutes(n), self.main()),
                          mark=TICK if n == self.app.mic_minutes else "")
        item = c.create_text(px(14), y + px(6), anchor="nw", width=self.wide - px(28), font=self.fonts["small"], fill=FAINT,
                             text="With Never it listens until you turn it off, and everything it hears is written down by the transcription you chose.")
        self._end(head, c.bbox(item)[3] + px(8), 420)

    def voices(self) -> None:
        """Who speaks the answers: Built-in, Cloud API (AssemblyAI / Speechmatics / Deepgram), or Local Kokoro."""
        self._begin("voices")
        self.ears = False
        self.return_to_voices = False
        head, c, px, y = self._title("Voice"), self.body, self.px, 0
        # Status / error banner pinned at top inside self.head so feedback is always visible immediately
        status_txt = self.voice_note or "Switching to Built-in or Cloud TTS automatically unloads local Kokoro from RAM."
        banner = self.head.create_text(px(14), head, anchor="nw", width=self.wide - px(28), font=self.fonts["small"],
                                       fill=BAD if self.voice_bad else FAINT, text=status_txt)
        head = self.head.bbox(banner)[3] + px(6)
        # Built-in (zero RAM)
        y = self._row(c, y, f"v-{natural.BUILT_IN}", "Built-in", lambda: self._try_voice(natural.BUILT_IN),
                      ("macOS" if MAC else "Windows") + " · 0 RAM", mark=TICK if self.app.voice == natural.BUILT_IN else "")
        # Cloud API voices (AssemblyAI, Speechmatics, Deepgram)
        for name, (title, kind) in voice.CLOUD_VOICES.items():
            prov = voice.cloud_tts_provider(name)
            has = self._has_key(prov)
            def pick_cloud(n=name, p=prov, h=has):
                if h:
                    self._try_voice(n)
                else:
                    self.return_to_voices = True
                    self.key(p)
            y = self._row(c, y, f"v-{name}", title, pick_cloud, kind if has else f"{kind} (Add key)",
                          mark=TICK if name == self.app.voice else ("" if has else NEXT))
        # Local Kokoro neural voices
        for name, (title, kind) in natural.VOICES.items():
            y = self._row(c, y, f"v-{name}", title, lambda n=name: self._try_voice(n), f"{kind} · Local",
                          mark=TICK if name == self.app.voice else "")
        self._end(head, y + px(6), 480)

    def _try_voice(self, name: str) -> None:
        if self.trying:
            return
        self.trying = name

        def say(words: str, bad: bool = False):
            self.voice_note, self.voice_bad = words, bad
            if self.page == "voices":
                self.voices()

        def done(words: str, bad: bool):
            self.trying = ""
            say(words, bad)
            if self.page == "voices":
                self.app._announce(words)
            if bad and self.page != "voices":
                self.app._add("bad", words)
            self.voice_note, self.voice_bad = "", False
        say("One moment\u2026")
        self.app.try_voice(name, say, done)

    def _has_key(self, name: str) -> bool:
        return name not in LOCAL and bool(CONFIG.get(provider_of(name).key))

    def _spec(self) -> str:
        """What is in use now, as provider:model."""
        return self.app.hearing() if self.ears else self.app.model.spec if self.app.model else ""

    def providers(self, ears: bool = False) -> None:
        self._begin("providers")
        self.ears = ears
        head, y = self._title("Transcription provider" if ears else "Provider"), 0
        current, ready = self._spec().partition(":")[0], self._has_key
        for name in sorted(SPEECH if ears else PROVIDERS, key=lambda n: (n != current, not ready(n), n in LOCAL, n == "custom")):
            state = "No key needed" if name == "pc" else f"On this {PC}" if name in LOCAL else "Key saved" if ready(name) else "Add an address" if name == "custom" else "Add a key"
            if name == "custom" and CONFIG.get("SIGHTLINE_BASE_URL"):
                state = "Address saved"
            if name == "codex":
                state = "Subscription"
            has = name in LOCAL or name == "codex" or state.endswith("saved")
            y = self._row(self.body, y, f"p-{name}", TITLES[name], lambda n=name, h=has: self._try_ears(PC_EARS, models.speech_title(PC_EARS)) if n == "pc" else self.models(n) if h else self.key(n), state,
                          mark=TICK if name == current else NEXT)
        self._end(head, y)

    def key(self, provider: str, problem: str = "") -> None:
        """The user pastes a key here. It is hidden, kept in .env on this PC, and sent to that provider only."""
        self.provider = provider
        custom = provider == "custom"
        self.wants = "SIGHTLINE_BASE_URL" if custom else provider_of(provider).key
        self._begin("key")
        y = self._title(TITLES[provider])
        self.field.configure(show="" if custom else "\u2022")
        self.about = words = problem or ("The address of any service that speaks the OpenAI format. If it also needs a key, set it under Advanced \u2192 Custom endpoint API key."
                                         if custom else f"Make one on your {TITLES[provider]} account page. It is saved locally on this {PC} and sent only to {TITLES[provider]}.")
        self.heading += ". Type the address, then press Enter" if custom else ". Paste your API key, then press Enter"
        y = self._input(y, "https://\u2026/v1" if custom else "Paste your API key")
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if problem else FAINT)
        y2 = self.body.bbox(item)[3] + self.px(10)
        w, h = self.wide - self.px(8), self.px(34)
        usual, bright = self._on(w, h, h // 2, BLUE, BG), self._on(w, h, h // 2, "#b4d9fb", BG)
        plate = self.body.create_image(self.px(4), y2, anchor="nw", image=usual, tags="save")
        self.body.create_text(self.wide / 2, y2 + h / 2, text="Save", fill=DARK, font=self.fonts["bold"], tags="save")
        self._press(self.body, "save", self._entered, (plate, usual, bright), "Save")
        self._end(y, y2 + h + self.px(4))

    def models(self, provider: str, ears: bool | None = None) -> None:
        self.provider = provider
        self.ears = self.ears if ears is None else ears
        self._begin("models")
        head = self._title(TITLES[provider], key=provider not in LOCAL and provider != "codex")
        self.head_high = self._input(head, "Search models") + self.px(6)
        if len(self.offers.get((self.ears, provider), [])) > 1:      # a single one may be a limit of the key, lifted meanwhile
            self._list()
            return
        self._say("Getting the list of models\u2026")
        self._load(provider, lambda _offers: (self._list(), self.app._announce(self.about)))

    def _say(self, words: str, bad: bool = False) -> None:
        self.body.delete("all")
        self.items = [i for i in self.items if i[0] is not self.body]
        self.about = words
        if not self.fresh:
            self.app._announce(words)
        item = self.body.create_text(self.px(14), self.px(8), anchor="nw", width=self.wide - self.px(28), text=words, font=self.fonts["small"], fill=BAD if bad else FAINT)
        self._end(self.head_high, self.body.bbox(item)[3] + self.px(8))

    def _load(self, provider: str, then) -> None:
        turn, ears = self.turn, self.ears

        def work():
            try:
                found, problem = (models.list_transcribers if ears else models.list_models)(provider), None
            except ModelError as e:
                found, problem = [], e

            def show():
                if found:
                    self.offers[ears, provider] = found
                if turn != self.turn or not self.shown:
                    return
                if not problem:
                    then(found)
                elif self.page == "models" and provider == "codex":
                    self._say(str(problem), True)
                elif self.page == "models":
                    self.key(provider, f"{problem}.") if problem.status == 401 else self._say(f"{problem}. You can still type a model\u2019s exact name above and press Enter.", True)
                elif self.page == "main":
                    self.note, self.bad = f"{problem}.", True
                    self.main()
                    self.note, self.bad = "", False
            self.app.ui.put(show)
        threading.Thread(target=work, daemon=True).start()

    def _list(self) -> None:
        words = self.field.get().lower().split()
        found = [o for o in self.offers.get((self.ears, self.provider), []) if all(x in f"{o.id} {o.title}".lower() for x in words)]
        c, y = self.body, 0
        c.delete("all")
        self.items = [i for i in self.items if i[0] is not c]
        self.about = f"{len(found) or 'No'} model{'' if len(found) == 1 else 's'}. Type to search, down arrow for the list"
        c.configure(cursor="")
        now = self._spec()
        found.sort(key=lambda o: f"{self.provider}:{o.id}" != now)
        for n, o in enumerate(found):
            under = o.price if self.ears else " \u00b7 ".join(x for x in (o.price and (o.price if o.price == "Free" else o.price + " per million tokens"), "" if o.vision else "no pictures") if x)
            sub = under
            if not sub and o.id != o.title:
                sub = "" if o.id.startswith("accounts/") else o.id
            y = self._row(c, y, f"m-{n}", o.title, lambda o=o: self.choose(o), under=sub,
                          mark=TICK if f"{self.provider}:{o.id}" == now else "", tip=o.title)
        if self.provider == "openrouter" and len(self.offers.get((self.ears, self.provider), [])) == 1:
            item = c.create_text(self.px(14), y + self.px(6), anchor="nw", width=self.wide - self.px(28), font=self.fonts["small"], fill=FAINT,
                                 text="Your OpenRouter key allows only this one. To see more, change what the key may use on openrouter.ai, or add another key at the top right.")
            y = c.bbox(item)[3] + self.px(8)
        exact = self.field.get().strip()
        if exact and not found:
            y = self._row(c, y, "typed", f"Use \u201c{exact}\u201d", lambda: self.choose(Offer(exact, exact.rpartition("/")[2])), under="Not in the list. It must be the exact name.")
        self._end(self.head_high, y, 420)

    # --- what the user does -------------------------------------------------------------------
    def _typed(self, event) -> None:
        self._hint()
        if self.field.get() == self.sought:        # an arrow key, Tab or Shift
            return
        self.sought = self.field.get()
        self.at.pop(self.page, None)
        if self.page == "models" and event.keysym not in ("Return", "Escape") and ((self.ears, self.provider) in self.offers or self.field.get().strip()):
            self._list()
            if self.counting:
                self.app.root.after_cancel(self.counting)
            self.counting = self.app.root.after(700, lambda: self.page == "models" and self.app._announce(self.about.partition(".")[0]))

    def _entered(self, _event=None) -> None:
        words = self.field.get().strip()
        if self.page == "models":
            known = self.offers.get((self.ears, self.provider), [])
            first = next((o for o in known if words.lower() in (o.id.lower(), o.title.lower())), None)
            if words and (first or not known):
                self.choose(first or Offer(words, words.rpartition("/")[2]))
        elif self.page == "custom_memory":
            digits = "".join(ch for ch in words if ch.isdigit())
            if not digits or not (8000 <= int(digits) <= 2_000_000):
                return self.custom_memory("Enter a number between 8000 and 2000000.")
            models.save_env("SIGHTLINE_MEMORY", digits)
            if hasattr(self.app, "_refresh_ctx_max"):
                self.app._refresh_ctx_max()
            self.advanced()
        elif self.page == "custom_url":
            if not words.startswith(("http://", "https://")):
                return self.custom_url("Address must start with https:// or http://.")
            try:
                models.save_env("SIGHTLINE_BASE_URL", words)
            except (ValueError, OSError) as e:
                return self.custom_url(f"That could not be saved: {e}.")
            self.offers.pop((False, "custom"), None)
            self.advanced()
        elif self.page == "custom_key":
            if not words:
                return self.custom_key("Paste a key first, or use Clear saved key.")
            try:
                models.save_env("SIGHTLINE_API_KEY", words)
            except (ValueError, OSError) as e:
                return self.custom_key(f"That could not be saved: {e}.")
            self.offers.pop((False, "custom"), None)
            self.advanced()
        elif self.page == "key" and words:
            if self.wants == "SIGHTLINE_BASE_URL" and not words.startswith(("http://", "https://")):
                return self.key(self.provider, f"The address has to start with https:// (or http:// on this {PC}).")
            try:
                models.save_env(self.wants, words)
            except (ValueError, OSError) as e:
                return self.key(self.provider, f"That could not be saved: {e}.")
            self.offers.pop((False, self.provider), None)
            self.offers.pop((True, self.provider), None)
            if getattr(self, "return_to_voices", False):
                self.return_to_voices = False
                self.voices()
            else:
                self.models(self.provider)

    def choose(self, offer: Offer) -> None:
        old = self.app.model
        spec = f"{self.provider}:{offer.id}"
        if self.ears:
            return self._try_ears(spec, offer.title)
        levels = offer.levels if offer.levels is not None else models.levels_of(self.provider, offer.id)
        self._try(spec, models.nearest(old.effort if old else "none", levels),
                  {"title": offer.title, "levels": levels, "vision": offer.vision, "most": offer.most, "context": offer.context})

    def effort(self, level: str) -> None:
        m = self.app.model
        if m and not self.trying and (level != models.nearest(m.effort or "none", m.levels or []) or m.refused):
            self._try(m.spec, level, {"title": m.title, "levels": m.levels, "vision": m.vision, "most": m.most, "context": m.context})

    def _try(self, spec: str, effort: str, known: dict) -> None:
        if self.trying:
            return
        self.trying = spec
        self.note, self.bad = f"Trying {known['title']}\u2026", False
        self.main()
        self.app._announce(self.note)
        self.app.try_model(spec, effort, known, self._tried)

    def _try_ears(self, spec: str, title: str) -> None:
        if self.trying:
            return
        self.trying = spec
        self.ears_note, self.ears_bad = f"Trying {title}\u2026", False
        self.main()
        self.app._announce(self.ears_note)
        self.app.try_ears(spec, title, self._tried_ears)

    def _tried_ears(self, words: str, bad: bool) -> None:
        self.trying, self.ears_note, self.ears_bad = "", words, bad
        if self.page == "main":
            self.main()
            self.app._announce(words)
        elif bad:
            self.app._add("bad", words)
        self.ears_note, self.ears_bad = "", False

    def progress(self, words: str) -> None:
        self.note = words
        if self.page == "main":
            self.main()
            self.app._announce(words)

    def _tried(self, words: str, bad: bool) -> None:
        self.trying, self.note, self.bad = "", words, bad
        if self.page == "main":
            self.main()
            self.app._announce(words)
        elif bad:
            self.app._add("bad", words)
        self.note, self.bad = "", False
