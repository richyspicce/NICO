"""The 3D window NICO opens for a design (started by design.py).

Drag with the mouse to turn the model, scroll to zoom, Space pauses the
slow spin, R resets the view, S saves a picture, Esc closes.
"""

import datetime
import json
import sys
import tkinter as tk
from pathlib import Path

from PIL import ImageTk

import modeler

BG, PANEL, CYAN, WHITE, MUTED = "#02050a", "#071522", "#00D9FF", "#DDF7FF", "#63899D"
SIZE = (760, 560)


def main():
    if len(sys.argv) < 2:
        return
    path = Path(sys.argv[1])
    design = modeler.clean_design(json.loads(path.read_text(encoding="utf-8")))
    mesh = modeler.build(design)

    root = tk.Tk()
    root.title(f"NICO - {design['name']}")
    root.configure(bg=BG)

    view = {"yaw": 35.0, "pitch": 18.0, "zoom": 1.2, "spin": True, "dirty": True, "drag": None}

    picture = tk.Label(root, bg=BG, bd=0, cursor="fleur")
    picture.grid(row=0, column=0, padx=(10, 0), pady=10)

    side = tk.Frame(root, bg=PANEL, width=300, padx=14, pady=12)
    side.grid(row=0, column=1, sticky="ns", padx=10, pady=10)
    side.grid_propagate(False)
    tk.Label(side, text=design["name"], bg=PANEL, fg=CYAN, wraplength=270,
             justify="left", font=("Segoe UI", 15, "bold")).pack(anchor="w")
    if design["tagline"]:
        tk.Label(side, text=design["tagline"], bg=PANEL, fg=MUTED, wraplength=270,
                 justify="left", font=("Segoe UI", 10, "italic")).pack(anchor="w", pady=(2, 8))
    if design["description"]:
        tk.Label(side, text=design["description"], bg=PANEL, fg=WHITE, wraplength=270,
                 justify="left", font=("Segoe UI", 10)).pack(anchor="w", pady=(0, 8))
    if design["dimensions"]:
        tk.Label(side, text="Size: " + design["dimensions"], bg=PANEL, fg=WHITE,
                 wraplength=270, justify="left", font=("Segoe UI", 10)).pack(anchor="w", pady=(0, 8))
    if design["features"]:
        tk.Label(side, text="Features", bg=PANEL, fg=CYAN, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        for feature in design["features"]:
            tk.Label(side, text="\u2022 " + feature, bg=PANEL, fg=WHITE, wraplength=270,
                     justify="left", font=("Segoe UI", 10)).pack(anchor="w")

    tk.Label(
        root,
        text="Drag to turn  |  Scroll to zoom  |  Space: pause spin  |  R: reset  |  S: save picture  |  Esc: close",
        bg=BG, fg=MUTED, font=("Segoe UI", 9),
    ).grid(row=1, column=0, columnspan=2, padx=10, pady=(0, 8))

    photo = ImageTk.PhotoImage(modeler.render(mesh, view["yaw"], view["pitch"], view["zoom"], SIZE))
    picture.configure(image=photo)

    def redraw():
        if view["spin"] and view["drag"] is None:
            view["yaw"] = (view["yaw"] + 0.9) % 360
            view["dirty"] = True
        if view["dirty"]:
            photo.paste(modeler.render(mesh, view["yaw"], view["pitch"], view["zoom"], SIZE))
            view["dirty"] = False
        root.after(33, redraw)

    def press(event):
        view["drag"] = (event.x, event.y)

    def move(event):
        if view["drag"] is None:
            return
        dx, dy = event.x - view["drag"][0], event.y - view["drag"][1]
        view["drag"] = (event.x, event.y)
        view["yaw"] = (view["yaw"] + dx * 0.6) % 360
        view["pitch"] = max(-85.0, min(85.0, view["pitch"] + dy * 0.5))
        view["dirty"] = True

    def release(_event):
        view["drag"] = None

    def wheel(event):
        step = 1.1 if (getattr(event, "delta", 0) > 0 or event.num == 4) else 0.9
        view["zoom"] = max(0.4, min(2.2, view["zoom"] * step))
        view["dirty"] = True

    def reset(_event=None):
        view.update(yaw=35.0, pitch=18.0, zoom=1.2, dirty=True)

    def toggle(_event=None):
        view["spin"] = not view["spin"]

    def save(_event=None):
        name = f"screenshot_{datetime.datetime.now():%H%M%S}.png"
        modeler.save_png(mesh, path.parent / name, yaw=view["yaw"], pitch=view["pitch"])

    picture.bind("<ButtonPress-1>", press)
    picture.bind("<B1-Motion>", move)
    picture.bind("<ButtonRelease-1>", release)
    for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        picture.bind(sequence, wheel)
    root.bind("<space>", toggle)
    root.bind("<r>", reset)
    root.bind("<s>", save)
    root.bind("<Escape>", lambda _e: root.destroy())

    root.attributes("-topmost", True)
    root.after(600, lambda: root.attributes("-topmost", False))
    root.after(33, redraw)
    root.mainloop()


if __name__ == "__main__":
    main()
