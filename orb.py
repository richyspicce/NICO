"""The whole interface: one clean glowing orb.

It breathes while she waits, turns green when you speak, amber while she
thinks and blue while she talks. A ring of bars around it is the 'voice
array': it dances to your voice and to hers.
"""

import io
import math
import threading
import time

import numpy as np
import tkinter as tk
from PIL import Image, ImageTk

import voice
from config import BG_HEX

BG = (2, 5, 10)
BG_HEX = "#02050a"
BANDS = voice._Visualizer.BANDS

# colour, how strongly it reacts to sound, swirl speed, brightness
STYLES = {
    "idle":      ((0, 217, 255), 0.6, 0.6, 0.95),
    "listening": ((0, 230, 168), 1.0, 1.4, 1.10),
    "thinking":  ((255, 200, 87), 0.5, 3.4, 1.00),
    "speaking":  ((100, 150, 255), 1.0, 1.6, 1.15),
    "standby":   ((40, 90, 140), 0.3, 0.3, 0.50),
    "error":     ((255, 77, 77), 0.7, 1.2, 1.05),
    "offline":   ((120, 55, 70), 0.2, 0.2, 0.55),
}


class OrbRenderer:
    """Draws one frame of the orb with numpy."""

    def __init__(self):
        self.size = 0

    def setup(self, size):
        self.size = size
        lin = np.linspace(-1.0, 1.0, size, dtype=np.float32)
        x, y = np.meshgrid(lin, lin)
        self.r = np.sqrt(x * x + y * y)
        self.theta = np.arctan2(y, x)

        position = (self.theta + np.pi) / (2 * np.pi) * BANDS
        floor = np.floor(position)
        self.idx = floor.astype(np.int32) % BANDS
        self.frac = (position - floor).astype(np.float32)
        self.edge_fade = (
            np.clip((1.0 - self.r) / 0.3, 0.0, 1.0) ** 1.5
        )[..., None]
        self.bar = (
            np.clip((self.frac - 0.15) / 0.05, 0.0, 1.0)
            * np.clip((0.85 - self.frac) / 0.05, 0.0, 1.0)
        )

    def render(self, t, color, level, bands, swirl, bright):
        r, th = self.r, self.theta

        radius = 0.30 * (1.0 + 0.03 * math.sin(t * 1.3) + 0.28 * level)
        wobble = (
            1.0
            + (0.010 + 0.032 * level) * np.sin(3 * th + t * 1.7)
            + (0.006 + 0.024 * level) * np.sin(2 * th - t * 2.3)
            + 0.012 * level * np.sin(7 * th + t * 3.1)
        )
        d = r / (radius * wobble)

        body = np.clip(1.0 - d * d, 0.0, 1.0)
        shade = 0.50 + 0.50 * body
        texture = 0.5 + 0.5 * (
            np.sin(6 * th + 8 * r - swirl) * np.sin(3 * th - 5 * r + swirl * 0.7)
        )
        # The swirl is pinned at the centre, so fade it out there.
        texture = 0.5 + (texture - 0.5) * np.clip(r / 0.12, 0.0, 1.0)
        rim = np.exp(-(((d - 1.0) / 0.085) ** 2))
        halo = np.where(
            d > 1.0,
            np.exp(-np.maximum(d - 1.0, 0.0) * 2.4) * 0.5,
            0.0,
        )
        hot = np.exp(-((r / (radius * 0.45)) ** 2))

        glow = body * shade * (0.80 + 0.20 * texture) * 1.05 + rim * 0.95 + halo

        # The voice array: bars around the orb that follow the sound.
        height = 0.012 + bands[self.idx] * 0.20
        ring_pos = r - radius * 1.28
        radial = np.clip(ring_pos / 0.005, 0.0, 1.0) * np.clip(
            (height - ring_pos) / 0.008, 0.0, 1.0
        )
        fade = 0.55 + 0.45 * np.clip(
            1.0 - ring_pos / np.maximum(height, 1e-3), 0.0, 1.0
        )
        glow = glow + self.bar * radial * fade * 0.9

        rgb = glow[..., None] * (np.asarray(color, dtype=np.float32) / 255.0) * bright
        rgb = rgb + (hot * 0.35)[..., None] * np.array(
            [1.0, 1.0, 1.0], dtype=np.float32
        )
        rgb = rgb * self.edge_fade

        background = np.array(BG, dtype=np.float32) / 255.0
        out = background + (1.0 - np.exp(-1.7 * rgb)) * (1.0 - background)
        frame = (np.clip(out, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

        return Image.fromarray(frame, "RGB")


class OrbEngine(threading.Thread):
    """Smooths the assistant's state into animation and renders frames."""

    FPS = 30

    def __init__(self, assistant):
        super().__init__(daemon=True, name="NICOOrb")
        self.assistant = assistant
        self.running = True
        self.size = 440      # what we draw
        self.display = 440   # what is shown (scaled up when larger)
        self._lock = threading.Lock()
        self._latest = None

        first = STYLES["idle"]
        self.color = np.array(first[0], dtype=np.float32)
        self.bright = first[3]
        self.level = 0.0
        self.bands = np.zeros(BANDS, dtype=np.float32)
        self.swirl = 0.0

    def take_frame(self):
        with self._lock:
            frame, self._latest = self._latest, None
        return frame

    def run(self):
        renderer = OrbRenderer()
        start = last = time.monotonic()

        while self.running:
            now = time.monotonic()
            dt = min(now - last, 0.1)
            last = now
            t = now - start

            if renderer.size != self.size:
                renderer.setup(self.size)

            try:
                state = self.assistant.orb_state()
            except Exception:
                state = "error"

            color, energy, swirl_speed, bright = STYLES.get(
                state, STYLES["idle"]
            )

            k = 1.0 - math.exp(-dt * 6.0)
            self.color += (
                np.array(color, dtype=np.float32) - self.color
            ) * k
            self.bright += (bright - self.bright) * k
            self.swirl += dt * swirl_speed

            target_level, target_bands = self._audio_targets(state, energy, t)

            attack = 1.0 - math.exp(-dt * 18.0)
            decay = 1.0 - math.exp(-dt * 7.0)
            self.level += (target_level - self.level) * (
                attack if target_level > self.level else decay
            )
            rate = np.where(target_bands > self.bands, attack, decay)
            self.bands += (target_bands - self.bands) * rate

            frame = renderer.render(
                t, self.color, self.level, self.bands, self.swirl, self.bright
            )
            if self.display != frame.width:
                frame = frame.resize((self.display, self.display), Image.BILINEAR)

            with self._lock:
                self._latest = frame

            spare = 1.0 / self.FPS - (time.monotonic() - now)
            if spare > 0:
                time.sleep(spare)

    def _audio_targets(self, state, energy, t):
        zero = np.zeros(BANDS, dtype=np.float32)
        viz = voice.VIZ
        fresh = viz.bands is not None and time.monotonic() - viz.updated < 0.25

        if state == "thinking":
            wave = 0.18 + 0.12 * np.sin(t * 4.0 - np.arange(BANDS) * 0.5)
            return 0.15 + 0.08 * math.sin(t * 3.0), wave.astype(np.float32)

        if state == "speaking":
            if fresh and viz.source == "speaker":
                return viz.level * energy, viz.bands * energy
            # Her voice isn't coming through our own player: imitate it.
            index = np.arange(BANDS)
            fake = 0.35 + 0.30 * np.sin(t * 9.0 + index * 0.7) * np.sin(
                t * 2.3 + index * 0.2
            )
            level = 0.35 + 0.25 * math.sin(t * 7.0) * math.sin(t * 3.1)
            return max(level, 0.0), np.clip(fake, 0.0, 1.0).astype(np.float32)

        if fresh and viz.source == "mic" and state in ("idle", "listening", "standby"):
            return viz.level * energy, viz.bands * energy

        return 0.0, zero


class OrbWindow(tk.Tk):
    def __init__(self, assistant):
        super().__init__()
        self.assistant = assistant

        self.title("NICO")
        self.configure(bg=BG_HEX)
        self.geometry("560x560")
        self.minsize(260, 260)

        self.label = tk.Label(self, bg=BG_HEX, bd=0, highlightthickness=0)
        self.label.place(relx=0.5, rely=0.5, anchor="center")
        self.photo = None
        self.fullscreen = False
        self.overlay = None
        self._image_refs = []

        self._build_model_menu()

        self.bind("<Configure>", self._on_resize)
        self.bind("<F11>", lambda _e: self.set_fullscreen(not self.fullscreen))
        self.bind("<Escape>", lambda _e: (self.hide_images(), self.set_fullscreen(False)))
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.engine = OrbEngine(assistant)
        self.engine.start()

        self._dark_title_bar()
        self.after(33, self._tick)
        self.after(100, self._poll_events)

    def _build_model_menu(self):
        """A small model picker in the corner. The only control on screen."""
        colors = dict(
            bg="#071522",
            fg="#DDF7FF",
            activebackground="#0B2030",
            activeforeground="#FFFFFF",
        )

        self.model_var = tk.StringVar(value=self.assistant.model)
        self.model_menu = tk.OptionMenu(
            self, self.model_var, self.assistant.model
        )
        self.model_menu.config(
            highlightthickness=0,
            bd=0,
            relief="flat",
            font=("Segoe UI", 9),
            **colors,
        )
        self.model_menu["menu"].config(bd=0, font=("Segoe UI", 9), **colors)
        self.model_menu.place(x=10, y=10)

        self._models = None
        threading.Thread(
            target=self._load_models, daemon=True, name="NICOModels"
        ).start()
        self.after(400, self._check_models)

    def _load_models(self):
        try:
            from groq_client import fetch_models

            self._models = fetch_models()
        except Exception:
            self._models = []

    def _check_models(self):
        if self._models is None:
            self.after(400, self._check_models)
            return

        names = list(self._models)
        if self.assistant.model not in names:
            names.insert(0, self.assistant.model)

        menu = self.model_menu["menu"]
        menu.delete(0, "end")
        for name in names:
            menu.add_command(
                label=name, command=lambda n=name: self._choose_model(n)
            )

    def _choose_model(self, name):
        self.model_var.set(name)
        self.assistant.set_model(name)

    def _dark_title_bar(self):
        try:
            import ctypes

            self.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            value = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
            )
        except Exception:
            pass

    def _on_resize(self, event):
        if event.widget is self:
            side = max(240, min(event.width, event.height, 1000) // 2 * 2)
            self.engine.display = side
            self.engine.size = min(side, 480)

    def set_fullscreen(self, on):
        self.fullscreen = bool(on)
        self.attributes("-fullscreen", self.fullscreen)

    def _tick(self):
        frame = self.engine.take_frame()
        if frame is not None:
            if self.photo is not None and self.photo.width() == frame.width:
                self.photo.paste(frame)
            else:
                self.photo = ImageTk.PhotoImage(frame)
                self.label.configure(image=self.photo)
        self.after(33, self._tick)

    def _poll_events(self):
        try:
            while True:
                event = self.assistant.ui_events.get_nowait()
                if event[0] == "exit":
                    self.close()
                    return
                if event[0] == "fullscreen":
                    self.set_fullscreen(event[1])
                if event[0] == "images":
                    self.show_images(event[1])
                if event[0] == "hide_images":
                    self.hide_images()
        except Exception:
            pass
        self.after(100, self._poll_events)

    def show_images(self, blobs):
        """Cover the orb with pictures until dismissed (click, Esc or by voice)."""
        self.hide_images()

        count = len(blobs)
        cols = 1 if count == 1 else 2
        rows = -(-count // cols)
        width, height = max(self.winfo_width(), 300), max(self.winfo_height(), 300)
        cell_w, cell_h = (width - 40) // cols, (height - 60) // rows

        frame = tk.Frame(self, bg=BG_HEX)
        frame.place(relx=0, rely=0, relwidth=1, relheight=1)

        shown = 0
        for blob in blobs:
            try:
                picture = Image.open(io.BytesIO(blob)).convert("RGB")
                picture.thumbnail((max(cell_w, 80), max(cell_h, 80)))
                photo = ImageTk.PhotoImage(picture)
            except Exception:
                continue
            self._image_refs.append(photo)
            label = tk.Label(frame, image=photo, bg=BG_HEX, bd=0, cursor="hand2")
            label.grid(row=shown // cols, column=shown % cols, padx=8, pady=8, sticky="nsew")
            label.bind("<Button-1>", lambda _e: self.hide_images())
            shown += 1

        if not shown:
            frame.destroy()
            return

        for c in range(cols):
            frame.grid_columnconfigure(c, weight=1)
        for r in range(rows):
            frame.grid_rowconfigure(r, weight=1)

        close = tk.Button(
            frame, text="\u2715", command=self.hide_images, bd=0, relief="flat",
            bg="#071522", fg="#DDF7FF", activebackground="#0B2030",
            font=("Segoe UI", 10),
        )
        close.place(relx=1.0, x=-10, y=10, anchor="ne")
        self.overlay = frame

    def hide_images(self):
        if self.overlay is not None:
            try:
                self.overlay.destroy()
            except Exception:
                pass
        self.overlay = None
        self._image_refs.clear()

    def close(self):
        self.engine.running = False
        self.assistant.stop()
        self.destroy()