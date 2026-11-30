"""Screen region picker (run as its own process): dims the screen, you drag a box, the crop is saved.

Usage: python -m core.snip <output.png>     exit code 0 = saved, 1 = cancelled
"""
import ctypes
import sys

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # real pixel coordinates on scaled displays
except Exception:
    pass

import tkinter as tk
from PIL import ImageGrab, ImageTk, ImageEnhance


def main(out_path: str) -> int:
    shot = ImageGrab.grab()
    root = tk.Tk()
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    root.configure(cursor="crosshair")
    w, h = shot.size
    dim = ImageTk.PhotoImage(ImageEnhance.Brightness(shot).enhance(0.45))
    canvas = tk.Canvas(root, width=w, height=h, highlightthickness=0)
    canvas.pack()
    canvas.create_image(0, 0, image=dim, anchor="nw")
    canvas.create_text(w // 2, 40, text="Drag to select an area  ·  Esc to cancel", fill="#3fd8ff",
                       font=("Segoe UI", 18, "bold"))
    state = {"x": 0, "y": 0, "rect": None, "ok": False}

    def press(e):
        state["x"], state["y"] = e.x, e.y
        state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="#3fd8ff", width=3)

    def drag(e):
        canvas.coords(state["rect"], state["x"], state["y"], e.x, e.y)

    def release(e):
        x1, x2 = sorted((state["x"], e.x))
        y1, y2 = sorted((state["y"], e.y))
        if x2 - x1 > 8 and y2 - y1 > 8:
            shot.crop((x1, y1, x2, y2)).save(out_path)
            state["ok"] = True
        root.destroy()

    canvas.bind("<ButtonPress-1>", press)
    canvas.bind("<B1-Motion>", drag)
    canvas.bind("<ButtonRelease-1>", release)
    root.bind("<Escape>", lambda e: root.destroy())
    root.focus_force()
    root.mainloop()
    return 0 if state["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
