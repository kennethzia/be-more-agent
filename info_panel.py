"""Full-screen info panel: Claudette's face shrinks into the top-right corner and the rest of
the screen shows web search results, the photo she's looking at, or a menu of games.

All public methods are safe to call from any thread (they hop onto the Tk thread).
Layout is for the 800x480 screen:

    +------------------------------------+----------+
    | Header                             |  (face)  |
    +------------------------------------+----------+
    |                                    | Claudette|
    |   results / photo / game tiles     |  says... |
    |                                    |          |
    +------------------------------------+----------+
"""
import math
import os
import time
import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageTk

BG = "#101a30"
CARD = "#1d2b4a"
TEXT = "#ffffff"
MUTED = "#a9b8d6"
ACCENT = "#ffc93c"
TILE_COLOURS = ["#ef6f6c", "#4fb0c6", "#7ac74f", "#f2a541", "#a77dc2", "#ef8fb8", "#5c9ded", "#45b69c"]
FONT = "Arial"
# Font sizes are in PIXELS (negative numbers in Tk) so the panel looks the same on any screen DPI.
F_HEADER, F_TITLE, F_BODY, F_SMALL, F_ANSWER, F_BIG = -26, -19, -16, -13, -18, -24


class InfoPanel:
    W, H = 800, 480
    MINI_W, MINI_H = 200, 120
    PAD = 12
    SIDE_X = 800 - 200 - 8            # left edge of the face / answer column
    CONTENT_W = 800 - 200 - 8 - 12 - 12

    @classmethod
    def fit_screen(cls, w, h):
        """Lays the panel out for a w x h screen (designed at 800x480; e.g. 1024x600 is 1.25x).
        Call before creating the panel."""
        global F_HEADER, F_TITLE, F_BODY, F_SMALL, F_ANSWER, F_BIG
        s = min(w / 800.0, h / 480.0)
        cls.W, cls.H = int(w), int(h)
        cls.MINI_W, cls.MINI_H = int(200 * s), int(120 * s)
        cls.PAD = int(round(12 * s))
        cls.SIDE_X = cls.W - cls.MINI_W - 8
        cls.CONTENT_W = cls.SIDE_X - 2 * cls.PAD
        F_HEADER, F_TITLE, F_BODY, F_SMALL, F_ANSWER, F_BIG = (int(round(f * s)) for f in (-26, -19, -16, -13, -18, -24))

    def __init__(self, master, on_tap=None, on_close=None, is_idle=None, timeout=30, on_say=None, on_menu=None):
        self.master = master
        self.on_tap = on_tap               # on_tap(text): a game tile was tapped
        self.on_say = on_say               # on_say(text): a quick spoken reaction from a touch game ("Match!")
        self.on_menu = on_menu             # on_menu() -> the corner menu's items [{'name','tagline','say'}]
        self.on_close = on_close
        self.is_idle = is_idle or (lambda: True)
        self.timeout = float(timeout or 30)
        self.mode = None                   # None | "search" | "photo" | "images" | "games" | "game" | "stations"
        self._shown = None                 # what the widgets currently show
        self._last_activity = 0.0
        self._photo_ref = None

        self.frame = tk.Frame(master, bg=BG)
        # the corner menu button (top-left), then the header beside it
        mb = 46
        if on_menu:
            menu_button(self.frame, self.PAD, 10, mb, self.show_menu)
        hx = self.PAD + (mb + 10 if on_menu else 0)
        self._header_w = self.CONTENT_W - (hx - self.PAD)
        self.header = tk.Label(self.frame, bg=BG, fg=ACCENT, font=(FONT, F_HEADER, "bold"), anchor="w")
        self.header.place(x=hx, y=10, width=self._header_w, height=46)
        self.content = tk.Frame(self.frame, bg=BG)
        self.content.place(x=self.PAD, y=62, width=self.CONTENT_W, height=self.H - 62 - self.PAD)

        # the little face; tapping it goes back to the big face
        self.face = tk.Label(self.frame, bg="black", bd=0, highlightthickness=3, highlightbackground=ACCENT)
        self.face.place(x=self.SIDE_X, y=8, width=self.MINI_W, height=self.MINI_H)
        self.face.bind("<Button-1>", lambda e: self.hide(user=True))
        self.frame.bind("<Button-1>", lambda e: self.hide(user=True))   # tap empty space: big face back

        side = tk.Frame(self.frame, bg=CARD)
        side.place(x=self.SIDE_X, y=self.MINI_H + 18, width=self.MINI_W, height=self.H - self.MINI_H - 26)
        tk.Label(side, text="Claudette says:", bg=CARD, fg=ACCENT, font=(FONT, F_SMALL + -3, "bold"),
                 anchor="w").pack(fill="x", padx=8, pady=(8, 2))
        self.answer = tk.Text(side, bg=CARD, fg=TEXT, font=(FONT, F_ANSWER), wrap=tk.WORD, bd=0,
                              highlightthickness=0, state=tk.DISABLED, cursor="arrow")
        self.answer.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.master.after(1000, self._tick)

    # ------------------------------------------------------------------ public
    @property
    def active(self):
        return self.mode is not None

    # `mode` changes right away (so callers on other threads see it); the widgets follow on the Tk thread.
    def show_search(self, query, results):
        self.mode = "search"
        self._call(self._show_search, query, results)

    def show_photo(self, path, title="Here's what I see!"):
        self.mode = "photo"
        self._call(self._show_photo, path, title)

    def show_images(self, query, images, title=None):
        """images: PIL images from a web image search or saved pictures (1-4 fit nicely)."""
        self.mode = "images"
        self._call(self._show_images, query, images, title)

    def show_game(self, d):
        """The game being played: d = {'title', 'progress', 'prompt', 'lines', 'colour_index', 'big_lines'}."""
        self.mode = "game"
        self._call(self._show_game, d)

    def show_games(self, games, hint="Say a game's name or number, or tap one!"):
        self.mode = "games"
        self._call(self._show_tiles, "games", "Let's play! Pick a game", games, hint, "let's play {name}")

    def show_stations(self, stations, hint="Say a station's name or number, or tap one!", playing=None):
        """The radio menu: same tiles as the games menu. Tapping one sends 'radio station <n>'."""
        self.mode = "stations"
        title = f"Playing: {playing}" if playing else "Radio! Pick a station"
        self._call(self._show_tiles, "stations", title, stations, hint, "radio station {n}")

    def show_menu(self, items=None):
        """The corner menu: big tiles for each screen (games, radio, photos...). Tapping one sends its 'say'."""
        if items is None and self._shown == "menu":
            self.hide(user=True)             # the menu button again: close the menu
            return
        items = items if items is not None else (self.on_menu() if self.on_menu else [])
        if not items:
            return
        self.mode = "menu"
        self._call(self._show_tiles, "menu", "What shall we do?", items,
                   "Tap something, or just ask me!", "{name}", False)

    def show_gallery(self, photos, title="Photo Gallery"):
        """Claudette's photos, newest first: [{'file', 'fun' (with her face, or None), 'thumb', 'fun_thumb',
        'label'}]. Paging, viewing and switching to the original all happen right here on the screen."""
        self.mode = "gallery"
        self._call(self._show_gallery, photos, title)

    def show_calendar(self, title, days):
        """The family calendar for a day or a week.
        days = [{'label': 'Saturday, Dec 5', 'events': [{'time': '2:50 PM' or 'All day', 'title': '...'}]}]"""
        self.mode = "calendar"
        self._call(self._show_calendar, title, days)

    def show_weather(self, title, view, data):
        """view "week": data = {'days': [{'label', 'date', 'code', 'hi', 'lo', 'rain', 'today'}]}
        view "day":  data = {'big': {'temp', 'code', 'is_day', 'words', 'hi', 'lo', 'rain'},
                             'hours': [{'label', 'code', 'is_day', 'temp', 'rain'}]}"""
        self.mode = "weather"
        self._call(self._show_weather, title, view, data)

    def show_reading(self, title, sentence, step, total, hint=""):
        """A sentence to read out loud (learning someone's voice): big text, 'Sentence 2 of 3'."""
        self.mode = "reading"
        self._call(self._show_reading, title, sentence, step, total, hint)

    def show_card(self, title, big="", sub="", body=""):
        """A big word or short text: spelling ('giraffe' / 'G I R A F F E'), a word's meaning, a report."""
        self.mode = "card"
        self._call(self._show_card, title, big, sub, body)

    def show_recipe(self, meal, image=None):
        """A recipe: picture on the left, ingredients then numbered steps on the right (drag to scroll).
        meal = {'name', 'category', 'area', 'ingredients': [...], 'steps': [...]}"""
        self.mode = "recipe"
        self._call(self._show_recipe, meal, image)

    def set_answer(self, text):
        self._call(self._set_answer, text, False)

    def append_answer(self, text):
        self._call(self._set_answer, text, True)

    def hide(self, user=False):
        self.mode = None
        self._call(self._hide, user)

    def set_face(self, photo):
        """Called from the animation loop (Tk thread) with an already-small PhotoImage."""
        if self.mode is not None and photo is not None:
            self.face.config(image=photo)

    # ------------------------------------------------------------------ internals
    def _call(self, fn, *args):
        try:
            self.master.after(0, lambda: fn(*args))
        except Exception:
            pass

    def _open(self, mode, title):
        self._shown = mode
        self._last_activity = time.time()
        self.header.config(text=title)
        for w in self.content.winfo_children():
            w.destroy()
        self.frame.place(x=0, y=0, width=self.W, height=self.H)
        self.frame.lift()

    def _show_search(self, query, results):
        q = (query or "").strip()
        title = f"I looked up: {q}" if q else "Here's what I found"
        self._open("search", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("Let me read these...", False)
        n = max(1, len(results))
        card_h = (self.H - 62 - self.PAD - (n - 1) * 8) // n
        text_w = self.CONTENT_W - 44 - 12
        f_title, f_src, f_body = (FONT, F_TITLE, "bold"), (FONT, F_SMALL), (FONT, F_BODY)
        for i, r in enumerate(results):
            card = tk.Frame(self.content, bg=CARD)
            card.place(x=0, y=i * (card_h + 8), width=self.CONTENT_W, height=card_h)
            tk.Label(card, text=f"{i + 1}", bg=ACCENT, fg=BG, font=(FONT, F_BIG, "bold")).place(x=0, y=0, width=34, relheight=1)
            y = 6
            title = fit(self.master, r.get("title", ""), f_title, text_w, 1)
            tk.Label(card, text=title, bg=CARD, fg=TEXT, font=f_title, anchor="w").place(x=44, y=y, width=text_w)
            y += line_h(self.master, f_title) + 2
            if r.get("source"):
                src = fit(self.master, r["source"], f_src, text_w, 1)
                tk.Label(card, text=src, bg=CARD, fg=MUTED, font=f_src, anchor="w").place(x=44, y=y, width=text_w)
                y += line_h(self.master, f_src) + 4
            lines = max(1, (card_h - y - 6) // line_h(self.master, f_body))
            snippet = fit(self.master, r.get("body", ""), f_body, text_w, lines)
            tk.Label(card, text=snippet, bg=CARD, fg=TEXT, font=f_body, anchor="nw",
                     justify="left").place(x=44, y=y, width=text_w)

    def _show_reading(self, title, sentence, step, total, hint):
        self._open("reading", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        box_h = self.H - 62 - self.PAD
        small_h = line_h(self.master, (FONT, F_TITLE, "bold")) + 8
        dots = "  ".join("●" if i < step else "○" for i in range(total))
        tk.Label(self.content, text=f"Sentence {step} of {total}   {dots}", bg=BG, fg=MUTED,
                 font=(FONT, F_TITLE, "bold"), anchor="w").place(x=0, y=0, width=self.CONTENT_W, height=small_h)
        card = tk.Frame(self.content, bg=CARD)
        hint_h = small_h if hint else 0
        card.place(x=0, y=small_h + 6, width=self.CONTENT_W, height=box_h - small_h - 6 - hint_h)
        big = int(round(F_BIG * 1.5))          # large print, easy for kids to read from a step back
        tk.Label(card, text=sentence, bg=CARD, fg="#ffffff", font=(FONT, big, "bold"), justify="center",
                 wraplength=self.CONTENT_W - 40).place(relx=0.5, rely=0.5, anchor="center")
        if hint:
            tk.Label(self.content, text=hint, bg=BG, fg=ACCENT, font=(FONT, F_TITLE), anchor="w").place(
                x=0, y=box_h - hint_h + 4, width=self.CONTENT_W, height=hint_h - 4)

    def _show_card(self, title, big, sub, body):
        self._open("card", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("", False)
        card = tk.Frame(self.content, bg=CARD)
        box_h = self.H - 62 - self.PAD
        card.place(x=0, y=0, width=self.CONTENT_W, height=box_h)
        y = 14
        if big:
            size = int(round(F_BIG * (2.4 if len(big) <= 12 else 1.6)))
            lbl = tk.Label(card, text=big, bg=CARD, fg=ACCENT, font=(FONT, size, "bold"),
                           wraplength=self.CONTENT_W - 30, justify="center")
            lbl.place(relx=0.5, y=y, anchor="n")
            y += line_h(self.master, (FONT, size, "bold")) * (1 if len(big) <= 22 else 2) + 10
        if sub:
            size = int(round(F_BIG * 1.3))
            tk.Label(card, text=sub, bg=CARD, fg=TEXT, font=(FONT, size, "bold"), wraplength=self.CONTENT_W - 30,
                     justify="center").place(relx=0.5, y=y, anchor="n")
            y += line_h(self.master, (FONT, size, "bold")) * 2 + 10
        if body:
            small = not big and not sub              # a long report: smaller print, top-left
            txt = tk.Text(card, bg=CARD, fg=TEXT, font=(FONT, F_BODY if small else F_TITLE), wrap=tk.WORD, bd=0,
                          highlightthickness=0, cursor="arrow")
            txt.insert("1.0", body)
            txt.config(state=tk.DISABLED)
            txt.place(x=16, y=y, width=self.CONTENT_W - 32, height=box_h - y - 10)

    def _show_recipe(self, meal, image):
        self._open("recipe", fit(self.master, meal["name"], (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("", False)
        box_h = self.H - 62 - self.PAD
        pic_w = int(self.CONTENT_W * 0.38) if image is not None else 0
        if image is not None:
            side = min(pic_w, box_h - 40)
            pic = image.resize((side, int(side * image.height / image.width)), Image.LANCZOS)
            self._photo_ref = ImageTk.PhotoImage(pic)
            tk.Label(self.content, image=self._photo_ref, bg=BG, bd=0).place(x=0, y=0)
            kind = " · ".join(x for x in (meal.get("area"), meal.get("category")) if x and x != "Unknown")
            tk.Label(self.content, text=kind, bg=BG, fg=MUTED, font=(FONT, F_SMALL), anchor="w",
                     wraplength=pic_w).place(x=0, y=pic.height + 6, width=pic_w)
            tk.Label(self.content, text="Cook with a grown-up!", bg=BG, fg=ACCENT, font=(FONT, F_BODY, "bold"),
                     anchor="w", wraplength=pic_w, justify="left").place(x=0, y=pic.height + 30, width=pic_w)
        x = pic_w + (12 if pic_w else 0)
        txt = tk.Text(self.content, bg=CARD, fg=TEXT, font=(FONT, F_BODY), wrap=tk.WORD, bd=0, padx=12, pady=10,
                      highlightthickness=0, cursor="arrow", spacing1=2, spacing3=2)
        txt.tag_configure("head", foreground=ACCENT, font=(FONT, F_TITLE, "bold"), spacing1=6, spacing3=4)
        txt.tag_configure("num", foreground=ACCENT, font=(FONT, F_BODY, "bold"))
        txt.insert("end", f"You need ({len(meal['ingredients'])} things)\n", "head")
        for item in meal["ingredients"]:
            txt.insert("end", "•  " + item + "\n")
        txt.insert("end", "\nHow to make it\n", "head")
        for i, step in enumerate(meal["steps"], 1):
            txt.insert("end", f"{i}.  ", "num")
            txt.insert("end", step.rstrip(".") + ".\n")
        txt.config(state=tk.DISABLED)
        txt.place(x=x, y=0, width=self.CONTENT_W - x, height=box_h)
        drag_scroll(txt, self)

    def _show_photo(self, path, title):
        try:
            img = Image.open(path).convert("RGB")
        except Exception as e:
            print(f"[PANEL] Could not open photo {path}: {e}", flush=True)
            if self.mode == "photo" and self._shown is None:
                self.mode = None
            return
        self._open("photo", title)
        self._set_answer("Hmm, let me look...", False)
        box_w, box_h = self.CONTENT_W, self.H - 62 - self.PAD
        scale = min(box_w / img.width, box_h / img.height)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
        self._photo_ref = ImageTk.PhotoImage(img)
        tk.Label(self.content, image=self._photo_ref, bg=BG, bd=0).place(
            relx=0.5, rely=0.5, anchor="center")

    def _show_images(self, query, images, title=None):
        title = title or f"Pictures of {query}".strip()
        self._open("images", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("", False)
        images = images[:4]
        n = len(images)
        cols = 1 if n == 1 else 2
        rows = 1 if n <= 2 else 2
        gap = 8
        box_w = self.CONTENT_W
        box_h = self.H - 62 - self.PAD
        cell_w = (box_w - (cols - 1) * gap) // cols
        cell_h = (box_h - (rows - 1) * gap) // rows
        self._photo_ref = []
        for i, img in enumerate(images):
            scale = min(cell_w / img.width, cell_h / img.height)
            pic = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
            photo = ImageTk.PhotoImage(pic)
            self._photo_ref.append(photo)
            cell = tk.Frame(self.content, bg=CARD)
            cell.place(x=(i % cols) * (cell_w + gap), y=(i // cols) * (cell_h + gap), width=cell_w, height=cell_h)
            tk.Label(cell, image=photo, bg=CARD, bd=0).place(relx=0.5, rely=0.5, anchor="center")

    def _show_game(self, d):
        if self._shown == "game" and d == getattr(self, "_game_shown", None):
            self._last_activity = time.time()
            return
        if d.get("touch") and self._shown == "game" and getattr(self, "_board_id", None) == d.get("board_id"):
            self._last_activity = time.time()      # the board is being played: don't redraw it
            return
        self._game_shown = d
        self._board_id = d.get("board_id")
        self._buttons_locked = 0.0
        self._open("game", fit(self.master, d.get("title", "Game"), (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        colour = TILE_COLOURS[d.get("colour_index", 0) % len(TILE_COLOURS)]
        w = self.CONTENT_W
        y = 0
        if d.get("progress"):
            bar = tk.Label(self.content, text="  " + d["progress"], bg=colour, fg="#ffffff",
                           font=(FONT, F_TITLE - 1, "bold"), anchor="w")
            bar.place(x=0, y=0, width=w, height=36)
            y = 48
        if d.get("touch"):
            area = (0, y, w, self.H - 62 - self.PAD - y)
            if d["touch"] == "memory":
                MemoryBoard(self, area, d.get("level", 8), colour)
            elif d["touch"] == "tictactoe":
                TicTacToeBoard(self, area, d.get("level", 1), colour)
            return
        # tap buttons / number keypad along the bottom; the question and reminders above them
        bottom = self.H - 62 - self.PAD
        if d.get("keypad"):
            bottom -= self._keypad(bottom, colour) + 10
        elif d.get("buttons"):
            bottom -= self._buttons(d["buttons"], bottom, colour) + 10
        f_prompt = (FONT, -34, "bold")
        prompt = fit(self.master, d.get("prompt", ""), f_prompt, w - 8, 3)
        if prompt:
            tk.Label(self.content, text=prompt, bg=BG, fg=ACCENT, font=f_prompt, anchor="nw",
                     justify="left").place(x=4, y=y, width=w - 4)
            y += line_h(self.master, f_prompt) * (prompt.count("\n") + 1) + 14
        big = d.get("big_lines")
        f_line = (FONT, -26 if big else -20, "bold" if big else "normal")
        lh = line_h(self.master, f_line)
        room = bottom - y
        for line in d.get("lines", []):
            if room < lh:
                break
            max_lines = max(1, min(2, room // lh))
            text = fit(self.master, line, f_line, w - 24, max_lines)
            n = text.count("\n") + 1
            card = tk.Frame(self.content, bg=CARD if line not in ("or",) else BG)
            card.place(x=0, y=y, width=w, height=lh * n + 10)
            tk.Label(card, text=text, bg=card["bg"], fg=TEXT if line != "or" else MUTED, font=f_line,
                     anchor="w", justify="left").place(x=12, y=5, width=w - 20)
            y += lh * n + 10 + 6
            room = bottom - y

    # ---- game buttons ----
    def _press(self, widget, say):
        """A game button was tapped: flash it, then send it as if it was said.
        One answer per question - extra taps are ignored until the screen updates (or 6 s pass)."""
        if time.time() < getattr(self, "_buttons_locked", 0.0):
            return
        self._buttons_locked = time.time() + 6
        try:
            widget.config(bg=ACCENT, fg=BG)
        except tk.TclError:
            pass
        self._tapped(say)

    def _buttons(self, btns, bottom, colour):
        """Draws the answer buttons above `bottom`; returns the height used."""
        s = self.H / 480.0
        w, gap = self.CONTENT_W, int(8 * s)
        n = len(btns)
        longest = max(len(b["label"]) for b in btns)
        per_row = 1 if longest > 26 else (2 if longest > 12 else (n if n <= 4 else (5 if n > 8 else 4)))
        rows = (n + per_row - 1) // per_row
        bh = int((64 if rows <= 2 else 48) * s)
        height = rows * bh + (rows - 1) * gap
        top = bottom - height
        bw = (w - (per_row - 1) * gap) // per_row
        f = (FONT, int((-24 if rows <= 2 else -21) * s / 1.25), "bold")
        for i, b in enumerate(btns):
            c = TILE_COLOURS[(i + 1) % len(TILE_COLOURS)] if n <= 4 or per_row < 4 else colour
            lbl = tk.Label(self.content, text=fit(self.master, b["label"], f, bw - 12, 2), bg=c, fg="#ffffff",
                           font=f, cursor="hand2", justify="center", wraplength=bw - 12)
            lbl.place(x=(i % per_row) * (bw + gap), y=top + (i // per_row) * (bh + gap), width=bw, height=bh)
            lbl.bind("<Button-1>", lambda e, l=lbl, said=b["say"]: self._press(l, said))
        return height

    def _keypad(self, bottom, colour):
        """Digits to type a bigger number (Guess My Number up to 100): 1-9, 0, delete, Go."""
        s = self.H / 480.0
        w, gap = self.CONTENT_W, int(8 * s)
        bh = int(56 * s)
        keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "Del", "Go!"]
        per_row = 6
        height = 2 * bh + gap + bh + gap               # the typed number on its own row
        top = bottom - height
        self._typed = ""
        shown = tk.Label(self.content, text="Tap a number", bg=CARD, fg=MUTED,
                         font=(FONT, int(-28 * s / 1.25), "bold"))
        shown.place(x=0, y=top, width=w, height=bh)
        bw = (w - (per_row - 1) * gap) // per_row
        f = (FONT, int(-28 * s / 1.25), "bold")

        def key(k, lbl):
            if k == "Del":
                self._typed = self._typed[:-1]
            elif k == "Go!":
                if self._typed:
                    self._press(lbl, self._typed)
                return
            elif len(self._typed) < 3:
                self._typed = (self._typed + k).lstrip("0") or ("0" if k == "0" else "")
            shown.config(text=self._typed or "Tap a number", fg=TEXT if self._typed else MUTED)
            self._last_activity = time.time()

        for i, k in enumerate(keys):
            c = ACCENT if k == "Go!" else (CARD if k == "Del" else colour)
            lbl = tk.Label(self.content, text=k, bg=c, fg=BG if k == "Go!" else "#ffffff", font=f, cursor="hand2")
            lbl.place(x=(i % per_row) * (bw + gap), y=top + bh + gap + (i // per_row) * (bh + gap),
                      width=bw, height=bh)
            lbl.bind("<Button-1>", lambda e, k=k, l=lbl: key(k, l))
        return height

    def _show_tiles(self, mode, title, games, hint, tap_text, numbered=True):
        if self._shown == mode and self.header.cget("text") == title:
            self._last_activity = time.time()   # already showing this menu - just refresh the timer
            return
        self._open(mode, title)
        self._set_answer(hint, False)
        cols, gap = 2, 8
        rows = (len(games) + cols - 1) // cols
        tile_w = (self.CONTENT_W - gap) // cols
        tile_h = (self.H - 62 - self.PAD - (rows - 1) * gap) // rows
        for i, g in enumerate(games):
            colour = g.get("colour") or TILE_COLOURS[i % len(TILE_COLOURS)]
            tile = tk.Frame(self.content, bg=colour, cursor="hand2")
            tile.place(x=(i % cols) * (tile_w + gap), y=(i // cols) * (tile_h + gap), width=tile_w, height=tile_h)
            widgets = [tile]
            if numbered:
                num = tk.Label(tile, text=str(i + 1), bg="#ffffff", fg=colour, font=(FONT, F_BIG, "bold"))
                num.place(x=8, rely=0.5, anchor="w", width=36, height=36)
                widgets.append(num)
            left = 52 if numbered else 18
            text_w = tile_w - left - 6
            f_name, f_tag = (FONT, F_TITLE, "bold"), (FONT, F_SMALL)
            name = tk.Label(tile, text=fit(self.master, g["name"], f_name, text_w, 1), bg=colour, fg="#ffffff",
                            font=f_name, anchor="w")
            tag = tk.Label(tile, text=fit(self.master, g.get("tagline", ""), f_tag, text_w, 2), bg=colour,
                           fg="#ffffff", font=f_tag, anchor="w", justify="left")
            if g.get("tagline"):
                name.place(x=left, rely=0.33, anchor="w", width=text_w)
                tag.place(x=left, rely=0.70, anchor="w", width=text_w)
            else:
                name.place(x=left, rely=0.5, anchor="w", width=text_w)
            widgets += [name, tag]
            said = g.get("say") or tap_text.format(name=g["name"], n=i + 1)
            for w in widgets:
                w.bind("<Button-1>", lambda e, s=said, t=tile: self._menu_pick(t, s) if mode == "menu"
                       else self._tapped(s))

    def _menu_pick(self, tile, said):
        """A corner-menu tile: flash it and send what it says (one pick per menu)."""
        if self._shown != "menu" or time.time() < getattr(self, "_menu_locked", 0.0):
            return
        self._menu_locked = time.time() + 3
        try:
            tile.config(bg=ACCENT)
            for w in tile.winfo_children():
                w.config(bg=ACCENT, fg=BG)
        except tk.TclError:
            pass
        self._tapped(said)

    # ---- photo gallery ----
    G_COLS, G_ROWS = 3, 2

    def _show_gallery(self, photos, title):
        self._gallery = list(photos or [])
        self._g_title = title
        self._g_page = 0
        self._g_view = None                # index of the photo shown big, or None for the grid
        self._g_original = False           # show the photo without Claudette's face
        self._gallery_grid()

    def _g_touch(self):
        self._last_activity = time.time()

    def _bar(self, buttons):
        """A row of buttons along the bottom of the content area: [(label, callback or None)]."""
        s = self.H / 480.0
        bh, gap = int(52 * s), int(8 * s)
        box_h = self.H - 62 - self.PAD
        bw = (self.CONTENT_W - (len(buttons) - 1) * gap) // len(buttons)
        f = (FONT, int(-20 * s / 1.25), "bold")
        for i, (label, cb) in enumerate(buttons):
            on = cb is not None
            lbl = tk.Label(self.content, text=label, font=f, bg=TILE_COLOURS[(i + 1) % len(TILE_COLOURS)] if on else CARD,
                           fg="#ffffff" if on else MUTED, cursor="hand2" if on else "")
            lbl.place(x=i * (bw + gap), y=box_h - bh, width=bw, height=bh)
            if on:
                lbl.bind("<Button-1>", lambda e, cb=cb: (self._g_touch(), cb()))
        return bh + gap

    def _g_image(self, item, big, size):
        """The picture for a grid cell (thumbnail) or the big view, with or without Claudette."""
        fun = not self._g_original and item.get("fun") and os.path.exists(item["fun"])
        path = (item.get("fun") if fun else item.get("file"))
        if not big:
            thumb = item.get("fun_thumb") if fun else item.get("thumb")
            if thumb and os.path.exists(thumb):
                path = thumb
        img = Image.open(path)
        img.draft("RGB", (size[0] * 2, size[1] * 2))
        img = img.convert("RGB")
        scale = min(size[0] / img.width, size[1] / img.height)
        return img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)

    def _gallery_grid(self):
        n = len(self._gallery)
        per = self.G_COLS * self.G_ROWS
        pages = max(1, (n + per - 1) // per)
        self._g_page = min(self._g_page, pages - 1)
        self._g_view = None
        head = self._g_title + (f"  ({self._g_page + 1} of {pages})" if pages > 1 else "")
        self._open("gallery", fit(self.master, head, (FONT, F_HEADER, "bold"), self._header_w, 1))
        if not n:
            self._set_answer("No photos yet! Say \"Hey Claudette, take a picture\" and I'll snap one.", False)
            tk.Label(self.content, text="No photos yet!\n\nAsk me to take a picture.", bg=BG, fg=MUTED,
                     font=(FONT, F_BIG, "bold"), justify="center").place(relx=0.5, rely=0.45, anchor="center")
            return
        self._set_answer("Tap a photo to see it big!" + (
            " I sneak into the photos at night." if any(p.get("fun") for p in self._gallery) else ""), False)
        bar = self._bar([("< Back", (lambda: self._g_flip(-1)) if self._g_page > 0 else None),
                         ("More >", (lambda: self._g_flip(1)) if self._g_page < pages - 1 else None)])
        gap = 8
        box_h = self.H - 62 - self.PAD - bar
        cw = (self.CONTENT_W - (self.G_COLS - 1) * gap) // self.G_COLS
        ch = (box_h - (self.G_ROWS - 1) * gap) // self.G_ROWS
        cap_f = (FONT, F_SMALL)
        cap_h = line_h(self.master, cap_f) + 4
        self._photo_ref = []
        for k, item in enumerate(self._gallery[self._g_page * per:(self._g_page + 1) * per]):
            i = self._g_page * per + k
            cell = tk.Frame(self.content, bg=CARD, cursor="hand2")
            cell.place(x=(k % self.G_COLS) * (cw + gap), y=(k // self.G_COLS) * (ch + gap), width=cw, height=ch)
            widgets = [cell]
            try:
                photo = ImageTk.PhotoImage(self._g_image(item, False, (cw - 8, ch - cap_h - 8)))
                self._photo_ref.append(photo)
                pic = tk.Label(cell, image=photo, bg=CARD, bd=0)
                pic.place(relx=0.5, y=4 + (ch - cap_h - 8) // 2, anchor="center")
                widgets.append(pic)
            except Exception as e:
                print(f"[PANEL] Gallery thumb failed for {item.get('file')}: {e}", flush=True)
            cap = tk.Label(cell, text=fit(self.master, item.get("label", ""), cap_f, cw - 8, 1), bg=CARD, fg=MUTED,
                           font=cap_f)
            cap.place(x=0, y=ch - cap_h, width=cw, height=cap_h)
            widgets.append(cap)
            for w in widgets:
                w.bind("<Button-1>", lambda e, i=i: (self._g_touch(), self._gallery_view(i)))

    def _g_flip(self, d):
        self._g_page += d
        self._gallery_grid()

    def _gallery_view(self, i):
        n = len(self._gallery)
        if not n:
            return
        i %= n
        self._g_view = i
        self._g_page = i // (self.G_COLS * self.G_ROWS)
        item = self._gallery[i]
        self._open("gallery", fit(self.master, f"{self._g_title}  ({i + 1} of {n})", (FONT, F_HEADER, "bold"),
                                  self._header_w, 1))
        has_fun = bool(item.get("fun") and os.path.exists(item["fun"]))
        self._set_answer(item.get("label", "") + ("\n\nI'm hiding in this one!" if has_fun and not self._g_original
                                                  else ""), False)
        buttons = [("< Back", (lambda: self._gallery_view(i - 1)) if n > 1 else None),
                   ("All photos", self._gallery_grid)]
        if has_fun:
            buttons.append(("Original" if not self._g_original else "With me!", self._g_toggle))
        buttons.append(("Next >", (lambda: self._gallery_view(i + 1)) if n > 1 else None))
        bar = self._bar(buttons)
        box = (self.CONTENT_W, self.H - 62 - self.PAD - bar - 4)
        try:
            self._photo_ref = ImageTk.PhotoImage(self._g_image(item, True, box))
            pic = tk.Label(self.content, image=self._photo_ref, bg=BG, bd=0)
            pic.place(x=self.CONTENT_W // 2, y=box[1] // 2, anchor="center")
            pic.bind("<Button-1>", lambda e: (self._g_touch(), self._gallery_view(i + 1)))
        except Exception as e:
            print(f"[PANEL] Could not open {item.get('file')}: {e}", flush=True)

    def _g_toggle(self):
        self._g_original = not self._g_original
        self._gallery_view(self._g_view or 0)

    def _show_calendar(self, title, days):
        self._open("calendar", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("", False)
        single = len(days) == 1                    # one day: the title says which, so no day bar
        f_day = (FONT, F_TITLE, "bold")
        f_time, f_ev = ((FONT, F_TITLE, "bold"), (FONT, F_TITLE)) if single else ((FONT, F_BODY, "bold"), (FONT, F_BODY))
        day_h = line_h(self.master, f_day) + 12
        ev_h = line_h(self.master, f_ev) + (18 if single else 10)
        avail = self.H - 62 - self.PAD
        if not any(d["events"] for d in days):
            card = tk.Frame(self.content, bg=CARD)
            card.place(x=0, y=0, width=self.CONTENT_W, height=day_h * 2)
            tk.Label(card, text="Nothing on the calendar - a free day!", bg=CARD, fg=ACCENT,
                     font=f_day).place(relx=0.5, rely=0.5, anchor="center")
            return
        # one list of rows: a coloured bar per day, then its events
        rows = []
        for i, d in enumerate(days):
            colour = TILE_COLOURS[i % len(TILE_COLOURS)]
            if not single:
                rows.append(("day", d["label"], colour))
            for ev in d["events"]:
                rows.append(("ev", ev, colour))
        total = sum(day_h if r[0] == "day" else ev_h for r in rows)
        cols, gap = (1, 0) if total <= avail else (2, 10)
        if total > 2 * avail - 2 * day_h:          # won't all fit: keep room for "+ N more"
            avail -= line_h(self.master, (FONT, F_SMALL)) + 4
        col_w = (self.CONTENT_W - gap * (cols - 1)) // cols
        time_w = int(max(tkfont.Font(root=self.master, font=f_time).measure("12:30 PM"),
                         tkfont.Font(root=self.master, font=f_time).measure("All day")) + 14)
        col, y, shown = 0, 0, 0
        for n, r in enumerate(rows):
            h = day_h if r[0] == "day" else ev_h
            # don't leave a day's bar alone at the bottom of a column
            need = h + (ev_h if r[0] == "day" and n + 1 < len(rows) else 0)
            if y + need > avail:
                col += 1
                y = 0
                if col >= cols:
                    break
            x = col * (col_w + gap)
            if r[0] == "day":
                bar = tk.Label(self.content, text="  " + r[1], bg=r[2], fg="#ffffff", font=f_day, anchor="w")
                bar.place(x=x, y=y + 4, width=col_w, height=day_h - 6)
            else:
                ev = r[1]
                row = tk.Frame(self.content, bg=CARD)
                row.place(x=x, y=y, width=col_w, height=ev_h - 3)
                tk.Frame(row, bg=r[2]).place(x=0, y=0, width=5, relheight=1)
                tk.Label(row, text=ev["time"], bg=CARD, fg=ACCENT if ev["time"] != "All day" else MUTED,
                         font=f_time, anchor="w").place(x=12, rely=0.5, anchor="w", width=time_w)
                name_w = col_w - 12 - time_w - 6
                tk.Label(row, text=fit(self.master, ev["title"], f_ev, name_w, 1), bg=CARD, fg=TEXT,
                         font=f_ev, anchor="w").place(x=12 + time_w, rely=0.5, anchor="w", width=name_w)
                shown += 1
            y += h
        hidden = sum(1 for r in rows if r[0] == "ev") - shown
        if hidden > 0:
            more = tk.Label(self.content, text=f"+ {hidden} more", bg=BG, fg=MUTED, font=(FONT, F_SMALL, "bold"),
                            anchor="e")
            more.place(x=self.CONTENT_W - 120, y=avail + 2, width=120)

    def _show_weather(self, title, view, data):
        self._open("weather", fit(self.master, title, (FONT, F_HEADER, "bold"), self.CONTENT_W, 1))
        self._set_answer("", False)
        W, H = self.CONTENT_W, self.H - 62 - self.PAD
        rain_col = "#7cc4ff"
        if view == "week":
            days = data.get("days", [])
            n = max(1, len(days))
            gap = 8
            cw = (W - gap * (n - 1)) // n
            for i, d in enumerate(days):
                card = tk.Frame(self.content, bg=CARD, highlightthickness=3 if d.get("today") else 0,
                                highlightbackground=ACCENT)
                card.place(x=i * (cw + gap), y=0, width=cw, height=H)
                tk.Label(card, text=d["label"], bg=CARD, fg=ACCENT if d.get("today") else TEXT,
                         font=(FONT, F_TITLE, "bold")).pack(pady=(12, 0))
                tk.Label(card, text=d.get("date", ""), bg=CARD, fg=MUTED, font=(FONT, F_SMALL)).pack()
                size = min(cw - 8, int(H * 0.30))
                cv = tk.Canvas(card, width=size, height=size, bg=CARD, highlightthickness=0)
                cv.pack(pady=(int(H * 0.05), 0))
                draw_weather_icon(cv, size / 2, size / 2, size, d["code"], True, CARD)
                tk.Label(card, text=f"{d['hi']}°", bg=CARD, fg=TEXT,
                         font=(FONT, int(F_BIG * 1.6), "bold")).pack(pady=(int(H * 0.04), 0))
                tk.Label(card, text=f"{d['lo']}°", bg=CARD, fg=MUTED, font=(FONT, F_TITLE, "bold")).pack()
                if d.get("rain", 0) >= 20:
                    tk.Label(card, text=f"Rain\n{d['rain']}%", bg=CARD, fg=rain_col,
                             font=(FONT, F_SMALL, "bold")).pack(pady=(int(H * 0.04), 0))
            return
        # one day: a big picture and temperature on top, then the day hour by hour
        big = data.get("big", {})
        top_h = int(H * 0.50)
        top = tk.Frame(self.content, bg=CARD)
        top.place(x=0, y=0, width=W, height=top_h)
        size = top_h - 20
        cv = tk.Canvas(top, width=size, height=size, bg=CARD, highlightthickness=0)
        cv.place(x=14, y=10)
        draw_weather_icon(cv, size / 2, size / 2, size, big.get("code", 3), big.get("is_day", True), CARD)
        x = 14 + size + 20
        tk.Label(top, text=f"{big.get('temp', '')}°", bg=CARD, fg=TEXT,
                 font=(FONT, int(F_BIG * 3), "bold"), anchor="w").place(x=x, y=4)
        info_y = 10 + line_h(self.master, (FONT, int(F_BIG * 3), "bold"))
        words = (big.get("words") or "").capitalize()
        tk.Label(top, text=fit(self.master, words, (FONT, F_TITLE, "bold"), W - x - 10, 1), bg=CARD, fg=ACCENT,
                 font=(FONT, F_TITLE, "bold"), anchor="w").place(x=x, y=info_y)
        line = f"High {big.get('hi')}°   Low {big.get('lo')}°"
        tk.Label(top, text=line, bg=CARD, fg=TEXT, font=(FONT, F_TITLE), anchor="w").place(
            x=x, y=info_y + line_h(self.master, (FONT, F_TITLE)) + 6)
        if big.get("rain", 0) >= 20:
            tk.Label(top, text=f"Rain {big['rain']}%", bg=CARD, fg=rain_col, font=(FONT, F_TITLE, "bold"),
                     anchor="w").place(x=x, y=info_y + 2 * (line_h(self.master, (FONT, F_TITLE)) + 6))
        hours = data.get("hours", [])
        if not hours:
            return
        n = len(hours)
        gap = 6
        cw = (W - gap * (n - 1)) // n
        hy = top_h + 10
        hh = H - hy
        for i, h in enumerate(hours):
            card = tk.Frame(self.content, bg=CARD)
            card.place(x=i * (cw + gap), y=hy, width=cw, height=hh)
            tk.Label(card, text=h["label"], bg=CARD, fg=ACCENT if h["label"] == "Now" else MUTED,
                     font=(FONT, F_SMALL, "bold")).pack(pady=(8, 0))
            s = min(cw - 8, int(hh * 0.42))
            c2 = tk.Canvas(card, width=s, height=s, bg=CARD, highlightthickness=0)
            c2.pack(pady=(2, 0))
            draw_weather_icon(c2, s / 2, s / 2, s, h["code"], h.get("is_day", True), CARD)
            tk.Label(card, text=f"{h['temp']}°", bg=CARD, fg=TEXT, font=(FONT, F_TITLE, "bold")).pack()
            if h.get("rain", 0) >= 20:
                tk.Label(card, text=f"{h['rain']}%", bg=CARD, fg=rain_col, font=(FONT, F_SMALL, "bold")).pack()

    def _tapped(self, text):
        self._last_activity = time.time()
        if self.on_tap:
            self.on_tap(text)

    def _set_answer(self, text, append):
        if self.mode is None:
            return
        self._last_activity = time.time()
        self.answer.config(state=tk.NORMAL)
        if not append:
            self.answer.delete("1.0", tk.END)
        self.answer.insert(tk.END, text)
        self.answer.see(tk.END)
        self.answer.config(state=tk.DISABLED)

    def _hide(self, user=False):
        if self.mode is not None:          # something new was shown since hide() was asked for
            return
        if self._shown is None:
            return
        self._shown = None
        self.frame.place_forget()
        self._photo_ref = None
        if self.on_close:
            self.on_close(user)

    def _tick(self):
        """Back to the big face once Claudette has been idle for `timeout` seconds."""
        try:
            if self.mode is not None:
                if not self.is_idle():
                    self._last_activity = time.time()
                elif time.time() - self._last_activity > (300 if getattr(self, "_board_id", None)
                                                          and self._shown == "game" else
                                                          max(self.timeout, 120) if self._shown == "gallery"
                                                          else max(self.timeout, 600) if self._shown == "recipe"
                                                          else self.timeout):
                    self.mode = None
                    self._hide()
        finally:
            self.master.after(1000, self._tick)


_fonts = {}


class Ticker:
    """A strip along the bottom of the screen showing what the microphone heard, scrolling when it's
    long. Full width over the face; over the info panel it sits at the foot of the right-hand column
    so it never covers game buttons. All methods are safe from any thread."""
    SPEED = 3                 # pixels per frame
    FRAME_MS = 30

    def __init__(self, master, w, h, panel=None):
        self.master, self.W, self.H, self.panel = master, w, h, panel
        s = h / 480.0
        self.h = int(36 * s)
        self.font = (FONT, int(-17 * s), "bold")
        self.cv = tk.Canvas(master, bg="#0b1222", highlightthickness=0, bd=0)
        self.msg, self.colour, self.until, self.pulse = "", TEXT, 0.0, False
        self._items = []
        self._x = 0.0
        self._shown_msg = None
        self._geom = None
        master.after(self.FRAME_MS, self._tick)

    # public
    def listening(self, text="Listening..."):
        self._call(text, MUTED, None, True)

    def heard(self, text, ignored=False):
        if ignored:
            self._call(f"(ignored) {text}", "#7d8aa6", 5, False)
        else:
            self._call(f"“{text}”", TEXT, 8, False)

    def note(self, text, seconds=4):
        self._call(text, ACCENT, seconds, False)

    def hide(self):
        self._call("", TEXT, 0, False)

    def done_listening(self):
        """Hide 'Listening...' (but leave what was heard on screen for its few seconds)."""
        def apply():
            if self.pulse:
                self.msg, self.until, self.pulse = "", 0.0, False
        try:
            self.master.after(0, apply)
        except Exception:
            pass

    # internals
    def _call(self, msg, colour, hold, pulse):
        def apply():
            self.msg, self.colour, self.pulse = msg, colour, pulse
            self.until = float("inf") if hold is None else time.time() + hold
        try:
            self.master.after(0, apply)
        except Exception:
            pass

    def _place(self):
        if self.panel is not None and self.panel._shown is not None:
            P = self.panel
            geom = (P.SIDE_X + 4, self.H - self.h - 14, P.MINI_W - 8)
        else:
            geom = (0, self.H - self.h, self.W)
        if geom != self._geom:
            self._geom = geom
            self.cv.place(x=geom[0], y=geom[1], width=geom[2], height=self.h)
            self._shown_msg = None            # redraw for the new width
        return geom[2]

    def _tick(self):
        try:
            visible = bool(self.msg) and time.time() < self.until
            if not visible:
                if self._geom is not None:
                    self.cv.place_forget()
                    self._geom = None
            else:
                width = self._place()
                tk.Misc.lift(self.cv)             # (Canvas.lift() raises drawing items, not the widget)
                left = int(self.h * 1.1)          # room for the microphone
                if self._shown_msg != (self.msg, self.colour):
                    self._shown_msg = (self.msg, self.colour)
                    self.cv.delete("all")
                    self._draw_mic(left)
                    self._items = [self.cv.create_text(left, self.h // 2, text=self.msg, fill=self.colour,
                                                       font=self.font, anchor="w")]
                    self._tw = self.cv.bbox(self._items[0])[2] - left
                    self._x = 0.0
                    if self._tw > width - left - 8:   # too long to fit: scroll it, with a copy following
                        self._items.append(self.cv.create_text(left + self._tw + 60, self.h // 2, text=self.msg,
                                                               fill=self.colour, font=self.font, anchor="w"))
                    self.cv.tag_raise("mic")
                if len(self._items) > 1:
                    self._x -= self.SPEED
                    if -self._x >= self._tw + 60:
                        self._x = 0.0
                    for k, it in enumerate(self._items):
                        self.cv.coords(it, left + self._x + k * (self._tw + 60), self.h // 2)
                if self.pulse:                        # the mic glows while listening
                    on = int(time.time() * 2) % 2 == 0
                    self.cv.itemconfig("micbody", fill="#e05555" if on else "#8a3a3a")
        except tk.TclError:
            pass
        finally:
            self.master.after(self.FRAME_MS, self._tick)

    def _draw_mic(self, left):
        h = self.h
        self.cv.create_rectangle(0, 0, left - 4, h, fill="#0b1222", outline="", tags="mic")
        cx, r = left // 2, h * 0.16
        self.cv.create_oval(cx - r, h * 0.16, cx + r, h * 0.58, fill="#e05555" if self.pulse else MUTED,
                            outline="", tags=("mic", "micbody"))
        self.cv.create_arc(cx - r * 1.7, h * 0.22, cx + r * 1.7, h * 0.70, start=180, extent=180, style="arc",
                           outline=MUTED, width=max(2, h // 18), tags="mic")
        self.cv.create_line(cx, h * 0.70, cx, h * 0.84, fill=MUTED, width=max(2, h // 18), tags="mic")


class StopButton:
    """A red X in the top-right corner while Claudette is in a conversation: tap it to make her stop
    listening (and talking) and go back to waiting for "Hey Claudette"."""

    def __init__(self, master, w, h, command):
        s = h / 480.0
        self.size = max(44, int(48 * s))
        self.master, self.W = master, w
        size = self.size
        self.cv = tk.Canvas(master, width=size, height=size, highlightthickness=0, bd=0, bg="#bcffc8",
                            cursor="hand2")
        pad = 3
        self.cv.create_oval(pad, pad, size - pad, size - pad, fill="#d93636", outline="#ffffff", width=3)
        a, b = size * 0.32, size * 0.68
        lw = max(4, size // 9)
        self.cv.create_line(a, a, b, b, fill="#ffffff", width=lw, capstyle="round")
        self.cv.create_line(a, b, b, a, fill="#ffffff", width=lw, capstyle="round")
        self.cv.bind("<Button-1>", lambda e: command())
        self.visible = False
        master.after(200, self._tick)

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def _tick(self):
        try:
            if self.visible:
                self.cv.place(x=self.W - self.size - 10, y=10)
                tk.Misc.lift(self.cv)
            else:
                self.cv.place_forget()
        except tk.TclError:
            pass
        finally:
            self.master.after(200, self._tick)


class TimerBadge:
    """A small countdown at the top middle of the screen while a timer runs ("Timer 4:32").
    get_text() is polled twice a second; an empty string hides the badge."""

    def __init__(self, master, w, h, get_text, panel=None):
        s = h / 480.0
        self.master, self.W, self.get_text, self.panel = master, w, get_text, panel
        self.h = int(40 * s)
        self.lbl = tk.Label(master, bg="#ffc93c", fg="#101a30", font=(FONT, int(-22 * s), "bold"), bd=0, padx=14)
        self._shown = None
        master.after(500, self._tick)

    def _tick(self):
        try:
            text = self.get_text() or ""
            if text != self._shown:
                self._shown = text
                if text:
                    self.lbl.config(text=text)
                else:
                    self.lbl.place_forget()
            if text:
                P = self.panel
                if P is not None and P._shown is not None:
                    # over a panel: the bottom corner of the little face, clear of titles and text
                    self.lbl.place(x=P.SIDE_X + P.MINI_W - 4, y=P.MINI_H + 4, anchor="se", height=self.h)
                else:
                    self.lbl.place(x=self.W // 2, y=10, anchor="n", height=self.h)
                tk.Misc.lift(self.lbl)
        except Exception:
            pass
        finally:
            self.master.after(500, self._tick)


class SleepScreen:
    """Claudette asleep: a dark night sky over the whole screen (it dims the room). Tapping anywhere
    calls on_tap (wake her up). show()/hide() are safe from any thread."""

    def __init__(self, master, w, h, on_tap):
        self.master, self.W, self.H = master, w, h
        self.cv = tk.Canvas(master, bg="#02030a", highlightthickness=0, bd=0, cursor="hand2")
        self.cv.bind("<Button-1>", lambda e: on_tap())
        self.visible = False
        self._phase = 0
        s = h / 480.0
        self._s = s
        master.after(1000, self._tick)

    def show(self, until_text=""):
        self.until_text = until_text
        self.visible = True

    def hide(self):
        self.visible = False

    def _draw(self):
        cv, s, W, H = self.cv, self._s, self.W, self.H
        cv.delete("all")
        rnd = __import__("random").Random(7)
        for _ in range(40):                     # a few dim stars
            x, y, r = rnd.randint(0, W), rnd.randint(0, int(H * 0.8)), rnd.choice((1, 1, 2))
            cv.create_oval(x - r, y - r, x + r, y + r, fill="#2a3150", outline="")
        mx, my, mr = W * 0.78, H * 0.24, 46 * s     # a crescent moon
        cv.create_oval(mx - mr, my - mr, mx + mr, my + mr, fill="#3d3a22", outline="")
        cv.create_oval(mx - mr + 22 * s, my - mr - 10 * s, mx + mr + 22 * s, my + mr - 10 * s, fill="#02030a", outline="")
        # sleepy closed eyes
        ey, ew = H * 0.50, 70 * s
        for ex in (W * 0.36, W * 0.64):
            cv.create_arc(ex - ew / 2, ey - 26 * s, ex + ew / 2, ey + 26 * s, start=200, extent=140, style="arc",
                          outline="#2f4d38", width=max(4, int(7 * s)))
        z = ("z", "z Z", "z Z Z")[self._phase % 3]
        cv.create_text(W * 0.60, H * 0.32, text=z, fill="#33405f", font=(FONT, int(-34 * s), "bold"), anchor="w")
        cv.create_text(W / 2, H - 34 * s, text="Shh... I'm sleeping. Tap to wake me up." +
                       (f"  ({self.until_text})" if getattr(self, "until_text", "") else ""),
                       fill="#2c3550", font=(FONT, int(-17 * s), "bold"))

    def _tick(self):
        try:
            if self.visible:
                self._phase += 1
                self._draw()
                self.cv.place(x=0, y=0, width=self.W, height=self.H)
                tk.Misc.lift(self.cv)
            else:
                self.cv.place_forget()
        except tk.TclError:
            pass
        finally:
            self.master.after(1500 if self.visible else 500, self._tick)


class CountdownOverlay:
    """Full-screen camera countdown: a big number in a ring that empties each second, a smiley,
    then 'Cheese!' while the photo is taken and a white flash. Safe to call from any thread."""
    COLOURS = ["#ef6f6c", "#f2a541", "#ffc93c", "#7ac74f", "#4fb0c6", "#a77dc2"]

    def __init__(self, master, w, h):
        self.master, self.W, self.H = master, w, h
        self.cv = tk.Canvas(master, width=w, height=h, bg=BG, highlightthickness=0, bd=0)
        self.visible = False

    def _call(self, fn, *a):
        try:
            self.master.after(0, lambda: fn(*a))
        except Exception:
            pass

    def number(self, n, total):
        self._call(self._number, n, total)

    def cheese(self):
        self._call(self._cheese)

    def flash(self):
        self._call(self._flash)

    def hide(self):
        self._call(self._hide)

    def _show(self):
        self.cv.delete("all")
        self.cv.config(bg=BG)
        self.cv.place(x=0, y=0, width=self.W, height=self.H)
        tk.Misc.lift(self.cv)
        self.visible = True

    def _number(self, n, total):
        self._show()
        s = min(self.W / 800.0, self.H / 480.0)
        cx, cy, r = self.W / 2, self.H / 2 + 10 * s, 150 * s
        colour = self.COLOURS[(total - n) % len(self.COLOURS)]
        self.cv.create_text(cx, 44 * s, text="Get ready... smile!", fill=ACCENT, font=(FONT, int(-34 * s), "bold"))
        self.cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=CARD, width=int(22 * s))
        self.cv.create_arc(cx - r, cy - r, cx + r, cy + r, start=90, extent=-359.9 * n / total, style="arc",
                           outline=colour, width=int(22 * s))
        self.cv.create_text(cx, cy, text=str(n), fill="#ffffff", font=(FONT, int(-190 * s), "bold"))
        # little dots for the seconds still to go
        for i in range(total):
            x = cx + (i - (total - 1) / 2) * 30 * s
            on = i < n
            self.cv.create_oval(x - 8 * s, self.H - 34 * s, x + 8 * s, self.H - 18 * s,
                                fill=colour if on else CARD, outline="")

    def _cheese(self):
        self._show()
        s = min(self.W / 800.0, self.H / 480.0)
        cx, cy = self.W / 2, self.H / 2
        # a big happy face saying cheese
        r = 120 * s
        self.cv.create_oval(cx - r, cy - r - 30 * s, cx + r, cy + r - 30 * s, fill=ACCENT, outline="")
        for ex in (-45, 45):
            self.cv.create_arc(cx + (ex - 22) * s, cy - 85 * s, cx + (ex + 22) * s, cy - 45 * s, start=20,
                               extent=140, style="arc", outline=BG, width=int(9 * s))
        self.cv.create_arc(cx - 70 * s, cy - 70 * s, cx + 70 * s, cy + 50 * s, start=200, extent=140,
                           style="chord", fill=BG, outline="")
        self.cv.create_text(cx, cy + 150 * s, text="Cheese!", fill="#ffffff", font=(FONT, int(-70 * s), "bold"))

    def _flash(self):
        self.cv.delete("all")
        self.cv.config(bg="#ffffff")
        self.master.after(180, self._hide)

    def _hide(self):
        self.visible = False
        self.cv.place_forget()


def drag_scroll(text, panel=None):
    """Finger-drag scrolling for a Text widget on the touchscreen (no scrollbar to aim at).
    Each drag also keeps the panel open (it closes itself after a while with no activity)."""
    state = {"y": 0}

    def press(e):
        state["y"] = e.y
        return "break"

    def drag(e):
        lines = (state["y"] - e.y) // 18
        if lines:
            text.yview_scroll(int(lines), "units")
            state["y"] = e.y
            if panel is not None:
                panel._last_activity = time.time()
        return "break"

    text.bind("<Button-1>", press)
    text.bind("<B1-Motion>", drag)
    text.bind("<MouseWheel>", lambda e: text.yview_scroll(-1 if e.delta > 0 else 1, "units"))
    text.bind("<Button-4>", lambda e: text.yview_scroll(-1, "units"))
    text.bind("<Button-5>", lambda e: text.yview_scroll(1, "units"))


def menu_button(parent, x, y, size, command, bg=BG):
    """The corner menu button: a rounded dark square with three lines. Returns the canvas.
    bg = the colour behind it (the face screen is green)."""
    cv = tk.Canvas(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
    r = size // 5
    fill = "#2a3a5e"
    for (x0, y0, x1, y1) in ((0, r, size, size - r), (r, 0, size - r, size)):
        cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline=fill)
    for cx, cy in ((r, r), (size - r, r), (r, size - r), (size - r, size - r)):
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill, outline=fill)
    lw = max(3, size // 12)
    for k in (-1, 0, 1):
        yy = size // 2 + k * size // 5
        cv.create_line(size * 0.27, yy, size * 0.73, yy, fill=ACCENT, width=lw, capstyle="round")
    cv.place(x=x, y=y, width=size, height=size)
    cv.bind("<Button-1>", lambda e: command())
    return cv

def draw_weather_icon(cv, cx, cy, size, code, is_day=True, bg=CARD):
    """Draws a simple weather picture on a Tk canvas from an Open-Meteo weather code
    (shapes only, so it looks the same on every computer - no emoji fonts needed)."""
    s = float(size)
    code = int(code if code is not None else 3)
    sun_c, cloud_c, dark_c = "#ffd23f", "#eef3fb", "#9aa7bd"

    def sun(x, y, r):
        for k in range(8):
            a = k * math.pi / 4
            cv.create_line(x + math.cos(a) * r * 1.35, y + math.sin(a) * r * 1.35,
                           x + math.cos(a) * r * 1.75, y + math.sin(a) * r * 1.75,
                           fill=sun_c, width=max(2, s * 0.035), capstyle="round")
        cv.create_oval(x - r, y - r, x + r, y + r, fill=sun_c, outline="")

    def moon(x, y, r):
        cv.create_oval(x - r, y - r, x + r, y + r, fill="#f4e7a1", outline="")
        cv.create_oval(x - r * 0.45, y - r * 1.15, x + r * 1.45, y + r * 0.75, fill=bg, outline="")

    def cloud(x, y, w, colour):
        h = w * 0.5
        for ox, oy, r in ((-0.27, 0.08, 0.22), (0.02, -0.10, 0.30), (0.28, 0.06, 0.21)):
            cv.create_oval(x + (ox - r) * w, y + (oy - r) * w, x + (ox + r) * w, y + (oy + r) * w,
                           fill=colour, outline="")
        cv.create_rectangle(x - 0.42 * w, y + 0.02 * w, x + 0.44 * w, y + h * 0.52, fill=colour, outline="")
        cv.create_oval(x - 0.50 * w, y - 0.02 * w, x - 0.30 * w, y + h * 0.52, fill=colour, outline="")
        cv.create_oval(x + 0.32 * w, y - 0.02 * w, x + 0.52 * w, y + h * 0.52, fill=colour, outline="")

    clear = code in (0, 1)
    partly = code == 2
    fog = code in (45, 48)
    rain = code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82)
    snow = code in (71, 73, 75, 77, 85, 86)
    storm = code in (95, 96, 99)
    if clear:
        (sun if is_day else moon)(cx, cy, s * 0.22)
        return
    if partly:
        (sun if is_day else moon)(cx - s * 0.14, cy - s * 0.12, s * 0.17)
        cloud(cx + s * 0.06, cy + s * 0.08, s * 0.62, cloud_c)
        return
    ccy = cy - s * 0.10 if (rain or snow or storm or fog) else cy
    cloud(cx, ccy, s * 0.80, dark_c if storm else cloud_c)
    base = ccy + s * 0.25
    if rain:
        for k in (-0.22, 0.0, 0.22):
            x = cx + k * s
            cv.create_line(x, base + s * 0.04, x - s * 0.06, base + s * 0.22, fill="#5ab0ff",
                           width=max(2, s * 0.05), capstyle="round")
    elif snow:
        for k, dy in ((-0.22, 0.10), (0.0, 0.18), (0.22, 0.10)):
            x, y, r = cx + k * s, base + dy * s, s * 0.045
            cv.create_oval(x - r, y - r, x + r, y + r, fill="#ffffff", outline="#cfe3ff")
    elif storm:
        x, y = cx + s * 0.02, base + s * 0.02
        cv.create_polygon(x, y, x - s * 0.10, y + s * 0.15, x - s * 0.01, y + s * 0.15, x - s * 0.08, y + s * 0.30,
                          x + s * 0.10, y + s * 0.09, x + s * 0.01, y + s * 0.09, x + s * 0.06, y,
                          fill=sun_c, outline="")
    elif fog:
        for k in (0.08, 0.17):
            cv.create_line(cx - s * 0.32, base + k * s, cx + s * 0.32, base + k * s, fill=dark_c,
                           width=max(2, s * 0.04), capstyle="round")


def _font(master, spec):
    if spec not in _fonts:
        _fonts[spec] = tkfont.Font(master, family=spec[0], size=spec[1],
                                   weight=spec[2] if len(spec) > 2 else "normal")
    return _fonts[spec]

def line_h(master, spec):
    return _font(master, spec).metrics("linespace")

def fit(master, text, spec, width, max_lines):
    """Word-wraps text to `width` pixels in at most `max_lines` lines, ending with '...' if cut."""
    f = _font(master, spec)
    words = " ".join((text or "").split()).split(" ")
    lines, cur = [], ""
    for i, w in enumerate(words):
        trial = f"{cur} {w}".strip()
        if f.measure(trial) <= width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = w
        if len(lines) == max_lines:
            break
    else:
        if cur:
            lines.append(cur)
        return "\n".join(lines[:max_lines]) if len(lines) <= max_lines else _cut(f, lines, max_lines, width)
    return _cut(f, lines, max_lines, width)

def _cut(f, lines, max_lines, width):
    lines = lines[:max_lines]
    last = lines[-1]
    while last and f.measure(last.rstrip(",;:-. ") + "...") > width:
        last = last[:-1]
    lines[-1] = last.rstrip(",;:-. ") + "..."
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Touch games (kid_games.MemoryMatch / TicTacToe). The board runs here on the Tk thread and
# reports once at the end through panel._tapped("touch result <game> <outcome> <n>").
# ---------------------------------------------------------------------------
import random as _random

SHAPES = ["circle", "square", "triangle", "star", "heart", "diamond", "plus", "hexagon", "moon", "ring"]
SHAPE_COLOURS = ["#ef6f6c", "#4fb0c6", "#7ac74f", "#f2a541", "#ef8fb8", "#a77dc2", "#5c9ded", "#45b69c",
                 "#e0b100", "#ff8c42"]


def draw_shape(cv, kind, cx, cy, r, colour, tag):
    """A simple picture for a memory card (no emoji: Tk can't draw colour emoji fonts)."""
    def poly(pts):
        cv.create_polygon(*[c for p in pts for c in p], fill=colour, outline="", tags=tag)
    if kind == "circle":
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=colour, outline="", tags=tag)
    elif kind == "square":
        cv.create_rectangle(cx - r * .85, cy - r * .85, cx + r * .85, cy + r * .85, fill=colour, outline="", tags=tag)
    elif kind == "triangle":
        poly([(cx, cy - r), (cx + r, cy + r * .8), (cx - r, cy + r * .8)])
    elif kind == "star":
        poly([(cx + (r if i % 2 == 0 else r * .45) * math.sin(i * math.pi / 5),
               cy - (r if i % 2 == 0 else r * .45) * math.cos(i * math.pi / 5)) for i in range(10)])
    elif kind == "heart":
        pts = []
        for i in range(40):
            t = i / 40 * 2 * math.pi
            pts.append((cx + r * .062 * 16 * math.sin(t) ** 3,
                        cy - r * .062 * (13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))))
        poly(pts)
    elif kind == "diamond":
        poly([(cx, cy - r), (cx + r * .7, cy), (cx, cy + r), (cx - r * .7, cy)])
    elif kind == "plus":
        a = r * .32
        poly([(cx - a, cy - r), (cx + a, cy - r), (cx + a, cy - a), (cx + r, cy - a), (cx + r, cy + a), (cx + a, cy + a),
              (cx + a, cy + r), (cx - a, cy + r), (cx - a, cy + a), (cx - r, cy + a), (cx - r, cy - a), (cx - a, cy - a)])
    elif kind == "hexagon":
        poly([(cx + r * math.cos(i * math.pi / 3), cy + r * math.sin(i * math.pi / 3)) for i in range(6)])
    elif kind == "moon":
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, fill=colour, outline="", tags=tag)
        cv.create_oval(cx - r * .35, cy - r * 1.05, cx + r * 1.25, cy + r * .75, fill="#ffffff", outline="", tags=tag)
    else:  # ring
        cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=colour, width=max(4, r * .35), tags=tag)


class MemoryBoard:
    """Cards face down; tap two to flip. A pair stays up; otherwise they turn back over."""
    REACTIONS = ["A match!", "Yes, a pair!", "Nice one!", "Great memory!", "You found one!"]

    def __init__(self, panel, area, pairs, colour):
        self.p, self.colour = panel, colour
        x, y, w, h = area
        self.pairs = max(2, min(len(SHAPES), int(pairs)))
        n = self.pairs * 2
        self.cols = 5 if n >= 20 else 4
        rows = (n + self.cols - 1) // self.cols
        self.gap = int(8 * panel.H / 480)
        self.cw = (w - (self.cols - 1) * self.gap) / self.cols
        self.ch = (h - (rows - 1) * self.gap) / rows
        self.cv = tk.Canvas(panel.content, bg=BG, highlightthickness=0)
        self.cv.place(x=x, y=y, width=w, height=h)
        self.faces = list(range(self.pairs)) * 2
        _random.shuffle(self.faces)
        self.state = ["down"] * n
        self.open, self.moves, self.busy = [], 0, False
        for i in range(n):
            self.draw(i)
        self.cv.bind("<Button-1>", self.click)

    def box(self, i):
        c, r = i % self.cols, i // self.cols
        x0, y0 = c * (self.cw + self.gap), r * (self.ch + self.gap)
        return x0, y0, x0 + self.cw, y0 + self.ch

    def draw(self, i):
        tag = f"c{i}"
        self.cv.delete(tag)
        x0, y0, x1, y1 = self.box(i)
        st = self.state[i]
        if st == "down":
            self.cv.create_rectangle(x0, y0, x1, y1, fill=self.colour, outline="", tags=tag)
            self.cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text="?", fill="#ffffff",
                                font=(FONT, int(-min(self.cw, self.ch) * .45), "bold"), tags=tag)
            return
        edge = "#7ac74f" if st == "matched" else ACCENT
        self.cv.create_rectangle(x0, y0, x1, y1, fill="#ffffff", outline=edge, width=6, tags=tag)
        k = self.faces[i]
        draw_shape(self.cv, SHAPES[k], (x0 + x1) / 2, (y0 + y1) / 2, min(self.cw, self.ch) * .32,
                   SHAPE_COLOURS[k], tag)

    def click(self, e):
        self.p._last_activity = time.time()
        if self.busy:
            return
        i = next((j for j in range(len(self.state))
                  if self.box(j)[0] <= e.x <= self.box(j)[2] and self.box(j)[1] <= e.y <= self.box(j)[3]), None)
        if i is None or self.state[i] != "down":
            return
        self.state[i] = "up"
        self.draw(i)
        self.open.append(i)
        if len(self.open) < 2:
            return
        a, b = self.open
        self.open = []
        self.moves += 1
        if self.faces[a] == self.faces[b]:
            self.state[a] = self.state[b] = "matched"
            self.draw(a)
            self.draw(b)
            if all(s == "matched" for s in self.state):
                self.busy = True
                self.p.master.after(700, lambda: self.p._tapped(f"touch result memory done {self.moves}"))
            elif self.p.on_say and _random.random() < 0.5:
                self.p.on_say(_random.choice(self.REACTIONS))
        else:
            self.busy = True
            def back():
                if not self.cv.winfo_exists():      # the board was closed meanwhile
                    return
                for j in (a, b):
                    self.state[j] = "down"
                    self.draw(j)
                self.busy = False
            self.p.master.after(900, back)


class TicTacToeBoard:
    """You're X, Claudette is O. level 0 = easy (mostly random), 1 = blocks sometimes, 2 = plays well."""
    LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
    X_COL, O_COL = "#4fb0c6", "#ef6f6c"

    def __init__(self, panel, area, level, colour):
        self.p, self.level = panel, int(level)
        x, y, w, h = area
        self.size = min(w, h)
        self.cv = tk.Canvas(panel.content, bg=BG, highlightthickness=0)
        self.cv.place(x=x + (w - self.size) / 2, y=y + (h - self.size) / 2, width=self.size, height=self.size)
        self.cell = self.size / 3
        lw = max(4, int(self.size / 60))
        for k in (1, 2):
            self.cv.create_line(k * self.cell, 6, k * self.cell, self.size - 6, fill=MUTED, width=lw, capstyle="round")
            self.cv.create_line(6, k * self.cell, self.size - 6, k * self.cell, fill=MUTED, width=lw, capstyle="round")
        self.b = [""] * 9
        self.busy = self.over = False
        self.cv.bind("<Button-1>", self.click)

    def mark(self, i, who):
        self.b[i] = who
        c, r = i % 3, i // 3
        m = self.cell * .22
        x0, y0, x1, y1 = c * self.cell + m, r * self.cell + m, (c + 1) * self.cell - m, (r + 1) * self.cell - m
        lw = max(6, int(self.size / 28))
        if who == "X":
            self.cv.create_line(x0, y0, x1, y1, fill=self.X_COL, width=lw, capstyle="round")
            self.cv.create_line(x0, y1, x1, y0, fill=self.X_COL, width=lw, capstyle="round")
        else:
            self.cv.create_oval(x0, y0, x1, y1, outline=self.O_COL, width=lw)

    def result(self):
        for line in self.LINES:
            a, b, c = (self.b[i] for i in line)
            if a and a == b == c:
                return a, line
        return ("draw", None) if all(self.b) else (None, None)

    def click(self, e):
        self.p._last_activity = time.time()
        if self.busy or self.over:
            return
        i = int(e.y // self.cell) * 3 + int(e.x // self.cell)
        if not 0 <= i < 9 or self.b[i]:
            return
        self.mark(i, "X")
        if self.check():
            return
        self.busy = True
        self.p.master.after(550, self.my_move)

    def winning_move(self, who):
        for line in self.LINES:
            vals = [self.b[i] for i in line]
            if vals.count(who) == 2 and vals.count("") == 1:
                return line[vals.index("")]
        return None

    def my_move(self):
        if not self.cv.winfo_exists():              # the board was closed meanwhile
            return
        free = [i for i in range(9) if not self.b[i]]
        win, block = self.winning_move("O"), self.winning_move("X")
        if self.level == 0:
            pick = win if win is not None and _random.random() < 0.5 else _random.choice(free)
        elif self.level == 1:
            pick = win if win is not None else (block if block is not None and _random.random() < 0.6
                                                else _random.choice(free))
        else:
            corners = [i for i in (0, 2, 6, 8) if not self.b[i]]
            pick = next((m for m in (win, block, 4 if not self.b[4] else None) if m is not None), None)
            if pick is None:
                pick = _random.choice(corners or free)
        self.mark(pick, "O")
        self.busy = False
        self.check()

    def check(self):
        who, line = self.result()
        if not who:
            return False
        self.over = True
        if line:
            (a, c) = line[0], line[2]
            pos = lambda i: ((i % 3 + .5) * self.cell, (i // 3 + .5) * self.cell)
            self.cv.create_line(*pos(a), *pos(c), fill=ACCENT, width=max(8, int(self.size / 22)), capstyle="round")
        outcome = {"X": "win", "O": "lose"}.get(who, "draw")
        self.p.master.after(1300, lambda: self.p._tapped(f"touch result tictactoe {outcome}"))
        return True
