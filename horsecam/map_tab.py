"""Map tab: camera locations over satellite imagery, dots sized by horse activity."""
import tkinter as tk
from tkinter import messagebox, ttk

import pandas as pd

from . import analysis
from . import settings as S
from .tooltip import tip

MAP_HELP = ("Each camera is a dot in its usual color; the dot's area grows with its count. "
            "A hollow ring means no horses in the selection. Grey squares are placemarks "
            "from the KMZ that have no camera. Cameras close together get a zoomed-in panel.\n\n"
            "Double-click a camera's dot to open it on the Cameras tab.\n\n"
            "Use the toolbar under the map to zoom (magnifier) and pan (arrows); the house "
            "button resets the view.")


class MapTab:
    def __init__(self, app, frame):
        self.app = app
        self.f = frame
        self._build()

    def _build(self):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
        from matplotlib.figure import Figure
        app, f = self.app, self.f

        ctl = ttk.Frame(f)
        ctl.pack(fill="x", padx=8, pady=(8, 2))
        unit_help = ("What sets the dot size.\n• visits — bursts of horse photos count as one "
                     "visit.\n• photos — every horse photo counted.")
        tip(ttk.Label(ctl, text="Count:"), unit_help).pack(side="left")
        tip(ttk.Combobox(ctl, textvariable=app.unit_var, values=["visits", "photos"],
                         state="readonly", width=8), unit_help).pack(side="left", padx=(4, 12))
        self.sat_var = tk.BooleanVar(value=bool(app.s.get("map_satellite", True)))
        tip(ttk.Checkbutton(ctl, text="Satellite image", variable=self.sat_var,
                            command=self._sat_toggled),
            "Show Esri World Imagery behind the map. Needs internet the first time an area "
            "is shown; after that it is saved on this PC and works offline.").pack(side="left")
        tip(ttk.Button(ctl, text="Update map", command=self.refresh, style="Accent.TButton"),
            "Redraw the map with the current selection.").pack(side="left", padx=(16, 6))
        tip(ttk.Button(ctl, text="Save map (PNG)", command=self.save_png),
            "Save the map as it looks now (including any zoom) to the study folder's reports "
            "folder.").pack(side="left", padx=6)
        self.note = tk.StringVar()
        tip(ttk.Label(ctl, textvariable=self.note, style="Hint.TLabel"),
            "The map uses the dates, horse threshold, visit gap and cameras chosen on the "
            "Histograms tab.").pack(side="left", padx=12)

        self.fig = Figure(figsize=(10, 5.5), dpi=app.fig.dpi)     # same scale as Histograms
        self.canvas = FigureCanvasTkAgg(self.fig, master=f)
        bar = ttk.Frame(f)
        bar.pack(fill="x", side="bottom", padx=8)
        NavigationToolbar2Tk(self.canvas, bar, pack_toolbar=False).pack(side="left")
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=8, pady=4)
        tip(self.canvas.get_tk_widget(), MAP_HELP)
        self.canvas.mpl_connect("button_press_event", self._on_click)

    def _on_click(self, event):
        if not event.dblclick:
            return
        cams = analysis.camera_at(self.fig, event.x, event.y)
        if cams:
            self.app.show_camera(cams[-1])      # shared dot: the camera now in the field

    def _sat_toggled(self):
        self.app.s["map_satellite"] = self.sat_var.get()
        S.save(self.app.s)
        self.refresh()

    def refresh(self):
        app = self.app
        if not app.lib:
            self.note.set("No study folder yet — choose one on the Import tab.")
            return
        try:
            df, horse, visits, all_cams = app._selection()
        except ValueError as e:
            messagebox.showerror("Map", f"Check the inputs on the Histograms tab: {e}")
            return
        unit = app.unit_var.get()
        if self.sat_var.get():
            app.status.set("Loading satellite imagery…")
            app.update_idletasks()
        analysis.draw(self.fig, "Camera map", analysis.events(horse, visits, unit), all_cams,
                      unit, locs=app.locs, satellite=self.sat_var.get())
        self.canvas.draw_idle()
        placed = len((app.locs or {}).get("cameras", {}))
        self.note.set(f"{placed} cameras on the map · {len(horse):,} horse photos · "
                      f"{len(visits):,} visits")
        app.status.set("Ready.")

    def save_png(self):
        app = self.app
        if not app.need_lib():
            return
        import os
        from .cameras_tab import open_file
        out = app.lib.path("reports", "map_" + pd.Timestamp.now().strftime("%Y%m%d_%H%M%S") + ".png")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        self.fig.savefig(out, dpi=150, facecolor=analysis.SURFACE)
        app.log(f"Map saved: {out}")
        open_file(out)
