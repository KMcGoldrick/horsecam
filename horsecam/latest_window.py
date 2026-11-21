"""'Latest horses': the most recent horse photo from every camera, side by side."""
import datetime as dt
import math
import os
import tkinter as tk
from tkinter import ttk

from . import analysis, camera_history
from .cameras_tab import horse_preview, open_file, show_in_folder
from .tooltip import tip


class LatestHorsesWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Latest horse photo from each camera")
        self.transient(app)
        self._imgs = []                       # keep PhotoImage references alive
        self.configure(cursor="watch")
        self.update_idletasks()
        lib = app.lib
        # whole study, whatever the From/To dates: the very latest horse
        stats = analysis.camera_stats(lib, float(app.hc_var.get()), float(app.gap_var.get()),
                                      app.s["cameras"], history=app.history)
        k = app._text_scale()
        n = max(1, len(stats))
        cols = min(4, math.ceil(math.sqrt(n * 1.6)))
        rows = math.ceil(n / cols)
        tw = int(min(420 * k, (self.winfo_screenwidth() - 60) / cols - 24))
        th = int(min(tw * 3 // 4, (self.winfo_screenheight() - 160 * k) / rows - 90 * k))
        tw = min(tw, th * 4 // 3)

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="The newest photo from each camera that counts as a horse (model "
                  "or your review), over the whole study. Click a photo to see it full size.",
                  style="Hint.TLabel").grid(row=0, column=0, columnspan=cols, sticky="w",
                                            pady=(0, 8))
        today = dt.date.today()
        for i, r in enumerate(stats):
            cell = ttk.Frame(body, padding=6)
            cell.grid(row=1 + i // cols, column=i % cols, sticky="nw")
            cam, p = r["camera"], r["last"]
            status = camera_history.status(app.history, cam)
            ttk.Label(cell, text=cam + ("" if status == "in-use" else f"  ({status})"),
                      style="CardTitle.TLabel").pack(anchor="w")
            if not p:
                ttk.Label(cell, text="No horse photos yet.", style="Hint.TLabel").pack(
                    anchor="w", pady=4)
                continue
            t = p["taken"]
            days = (today - t.date()).days
            ago = "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"
            ttk.Label(cell, text=f"{t:%a %d %b %Y  %H:%M}   ({ago})",
                      style="CardWhen.TLabel").pack(anchor="w")
            path = next((x for x in (lib.abs(p["rel_path"]),
                                     os.path.join(lib.horses_dir(cam), p["fname"]))
                         if os.path.isfile(x)), None)
            img = ttk.Label(cell, cursor="hand2" if path else "")
            img.pack(anchor="w", pady=4)
            if not path:
                img.configure(text="(file not found on disk)")
                continue
            try:
                from PIL import ImageTk
                ph = ImageTk.PhotoImage(horse_preview(lib, path, p["id"], tw, th))
                self._imgs.append(ph)
                img.configure(image=ph)
            except Exception as e:
                img.configure(text=f"(can't show preview: {e})")
            img.bind("<Button-1>", lambda e, x=path: open_file(x))
            how = ("your review" if p["manual"] == 1 else
                   f"model {p['conf']:.0%} sure" if p["conf"] is not None else "")
            tip(img, f"{p['fname']}\n{how}\nClick to open full size.")
            row = ttk.Frame(cell)
            row.pack(anchor="w")
            ttk.Button(row, text="Show in folder",
                       command=lambda x=path: show_in_folder(x)).pack(side="left")
            ttk.Button(row, text="Camera details",
                       command=lambda c=cam: self._details(c)).pack(side="left", padx=6)
        self.configure(cursor="")
        self.bind("<Escape>", lambda e: self.destroy())
        self.focus_set()

    def _details(self, cam):
        self.destroy()
        self.app.show_camera(cam)
