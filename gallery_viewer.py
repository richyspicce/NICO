"""The picture window NICO opens when you ask her to show you pictures.

Started by gallery.py (you don't run this yourself). Click a picture to open
its web page; press Esc or close the window when you're done.
"""

import json
import shutil
import sys
import tkinter as tk
import webbrowser

from PIL import Image, ImageTk

BG, PANEL, CYAN, WHITE, MUTED = "#02050a", "#071522", "#00D9FF", "#DDF7FF", "#63899D"
THUMB = (270, 200)
COLUMNS = 3


def main():
    if len(sys.argv) < 2:
        return
    with open(sys.argv[1], encoding="utf-8") as file:
        manifest = json.load(file)

    root = tk.Tk()
    root.title(f"NICO - pictures: {manifest.get('query', '')}")
    root.configure(bg=BG)
    root.bind("<Escape>", lambda _e: root.destroy())

    tk.Label(
        root, text=f"Pictures: {manifest.get('query', '')}", bg=BG, fg=CYAN,
        font=("Segoe UI", 14, "bold"),
    ).grid(row=0, column=0, columnspan=COLUMNS, padx=16, pady=(14, 2), sticky="w")
    tk.Label(
        root, text="Click a picture to open its page.  Esc closes this window.",
        bg=BG, fg=MUTED, font=("Segoe UI", 9),
    ).grid(row=1, column=0, columnspan=COLUMNS, padx=16, pady=(0, 8), sticky="w")

    photos = []  # keep references so the pictures stay visible
    shown = 0
    for item in manifest.get("items", []):
        try:
            image = Image.open(item["file"]).convert("RGB")
            image.thumbnail(THUMB)
        except Exception:
            continue

        photo = ImageTk.PhotoImage(image)
        photos.append(photo)

        cell = tk.Frame(root, bg=PANEL, padx=6, pady=6)
        cell.grid(row=2 + shown // COLUMNS, column=shown % COLUMNS, padx=8, pady=8, sticky="n")

        picture = tk.Label(cell, image=photo, bg=PANEL, cursor="hand2", bd=0)
        picture.pack()
        caption = tk.Label(
            cell, text=(item.get("title") or "")[:60], bg=PANEL, fg=WHITE,
            wraplength=THUMB[0], font=("Segoe UI", 9), justify="center",
        )
        caption.pack(pady=(4, 0))

        url = item.get("url") or ""
        if url.startswith(("http://", "https://")):
            for widget in (picture, caption):
                widget.bind("<Button-1>", lambda _e, link=url: webbrowser.open(link))
        shown += 1

    if not shown:
        tk.Label(root, text="No pictures could be loaded.", bg=BG, fg=WHITE).grid(
            row=2, column=0, padx=16, pady=16
        )

    root.attributes("-topmost", True)  # come to the front, then behave normally
    root.after(600, lambda: root.attributes("-topmost", False))

    def cleanup():
        try:
            root.destroy()
        finally:
            shutil.rmtree(manifest.get("dir", ""), ignore_errors=True)

    root.protocol("WM_DELETE_WINDOW", cleanup)
    try:
        root.mainloop()
    finally:
        shutil.rmtree(manifest.get("dir", ""), ignore_errors=True)


if __name__ == "__main__":
    main()
